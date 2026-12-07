import json
import os
import tempfile
import unittest
from unittest import mock

from booknar import design, jobs, narration, web
from tests.unit.test_design import DESCRIPTION, LINE, mark_done, run_design
from tests.unit.test_jobs import write_book
from tests.unit.test_web import FakeRunner, headers


class Voice(unittest.TestCase):
    """The Voice page's API: design jobs, candidates and choosing one."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.join(self.tmp.name, "books")
        self.book_dir = os.path.join(self.root, "moby-dick")
        write_book(self.book_dir)
        run_design(self.book_dir, [1, 2])
        self.current = design.choose(self.book_dir, 1)["narrator_hash"]
        mark_done(self.book_dir, "c001.p001.s001", self.current)
        mark_done(self.book_dir, "c001.p001.s002", self.current)
        self.runner = FakeRunner(jobs.Queue(self.root))
        self.api = web.Api(self.runner)

    def call(self, method, target, body=None):
        fields = {"Host": "127.0.0.1:8470"}
        data = b""
        if method != "GET":
            fields["Content-Type"] = "application/json"
            data = json.dumps(body or {}).encode()
        status, content_type, reply, _ = self.api.handle(method, target, headers(**fields), data)
        return status, json.loads(reply) if content_type == "application/json" else reply.decode()

    def design_job(self, **fields):
        return self.call("POST", "/api/voice/design", dict({"book": "moby-dick", "description": DESCRIPTION,
                                                            "ref_text": LINE, "language": "English"}, **fields))

    def narrator_hash(self):
        return narration.load_narrator(self.book_dir)[0]["narrator_hash"]

    def test_the_view_lists_the_narrator_the_candidates_the_count_to_regenerate_and_queued_design_jobs(self):
        self.call("POST", "/api/queue", {"book": "moby-dick"})
        status, job = self.design_job(language="French", count=2)
        self.assertEqual((status, job["seeds"], job["language"]), (201, [3, 4], "French"))
        status, view = self.call("GET", "/api/voice/moby-dick")
        self.assertEqual(status, 200)
        self.assertEqual((view["narrator"]["seed"], view["done"]), (1, 2))
        self.assertEqual([(c["seed"], c["current"], c["regenerate"]) for c in view["candidates"]],
                         [(1, True, 0), (2, False, 2)])
        self.assertEqual([j["id"] for j in view["jobs"]], [2])
        self.assertIn("Russian", view["languages"])

    def test_choosing_a_voice_that_regenerates_sentences_needs_their_count_confirmed(self):
        for confirm in (None, 1, 3):
            with self.subTest(confirm=confirm):
                status, message = self.call("POST", "/api/voice/choose",
                                            {"book": "moby-dick", "seed": 2, "confirm": confirm})
                self.assertEqual(status, 409)
                self.assertIn("2 sentences", message)
                self.assertEqual(self.narrator_hash(), self.current)
        status, reply = self.call("POST", "/api/voice/choose", {"book": "moby-dick", "seed": 2, "confirm": 2})
        self.assertEqual((status, reply["regenerate"], reply["narrator"]["seed"]), (200, 2, 2))
        self.assertNotEqual(self.narrator_hash(), self.current)
        status, view = self.call("GET", "/api/voice/moby-dick")
        self.assertEqual([(c["seed"], c["current"]) for c in view["candidates"]], [(1, False), (2, True)])
        self.assertEqual(view["done"], 0)

    def test_choosing_the_current_voice_needs_no_confirmation(self):
        status, reply = self.call("POST", "/api/voice/choose", {"book": "moby-dick", "seed": 1})
        self.assertEqual((status, reply["regenerate"]), (200, 0))

    def test_choosing_is_refused_while_the_book_is_narrated(self):
        with narration.holding(self.book_dir):
            status, message = self.call("POST", "/api/voice/choose", {"book": "moby-dick", "seed": 2, "confirm": 2})
        self.assertEqual(status, 409)
        self.assertIn("is being narrated", message)
        self.call("POST", "/api/queue", {"book": "moby-dick"})
        self.runner.active = 1
        status, _ = self.call("POST", "/api/voice/choose", {"book": "moby-dick", "seed": 2, "confirm": 2})
        self.assertEqual(status, 409)
        self.assertEqual(self.narrator_hash(), self.current)

    def test_refused_choices_and_design_jobs_answer_with_their_status(self):
        self.assertEqual(self.call("POST", "/api/voice/choose", {"book": "moby-dick", "seed": 9})[0], 404)
        self.assertEqual(self.call("POST", "/api/voice/choose", {"book": "nobody", "seed": 1})[0], 404)
        self.assertEqual(self.call("POST", "/api/voice/choose", {"book": "moby-dick", "seed": "1"})[0], 400)
        self.assertEqual(self.design_job(language="Klingon")[0], 400)
        self.assertEqual(self.design_job(count=9)[0], 400)
        self.assertEqual(self.design_job(book="../x")[0], 404)
        self.assertEqual(self.call("GET", "/api/voice/nobody")[0], 404)
        self.assertEqual(self.runner.queue.jobs(), [])

    def test_candidate_and_narrator_clips_are_served_as_wav_with_range_support(self):
        h = headers(Host="127.0.0.1:8470", Range="bytes=0-3")
        status, content_type, data, _ = self.api.handle("GET", "/api/voice/moby-dick/candidates/2.wav", h)
        self.assertEqual((status, content_type, data), (206, "audio/wav", b"RIFF"))
        status, content_type, data, _ = self.api.handle("GET", "/api/voice/moby-dick/narrator.wav",
                                                        headers(Host="127.0.0.1:8470"))
        with open(design.wav_path(self.book_dir, 1), "rb") as f:
            self.assertEqual((status, content_type, data), (200, "audio/wav", f.read()))
        for path in ("/api/voice/moby-dick/candidates/7.wav", "/api/voice/moby-dick/candidates/1.json",
                     "/api/voice/moby-dick/candidates/..%2f1.wav", "/api/voice/moby-dick/narrator.json"):
            with self.subTest(path=path):
                self.assertEqual(self.api.handle("GET", path, headers(Host="127.0.0.1:8470"))[0], 404)

    def test_flagging_a_sentence_ignores_design_jobs_in_the_queue(self):
        self.design_job()
        with mock.patch.object(narration, "flag", lambda folder, sentence: (1, None)):
            status, reply = self.call("POST", "/api/flag", {"book": "moby-dick", "sentence": "c001.p001.s001"})
        self.assertEqual((status, reply["queued"], reply["job"]["chapters"]), (201, True, "1"))


if __name__ == "__main__":
    unittest.main()
