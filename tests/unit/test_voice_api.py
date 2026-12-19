import json
import os
import tempfile
import unittest
from unittest import mock

from booknar import atomic, book, design, home, jobs, narration, narrator, web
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

    def other_book(self, name="typee", title="Typee", seed=2):
        """A second book whose narrator is candidate `seed`; returns its folder."""
        folder = os.path.join(self.root, name)
        write_book(folder, title=title)
        run_design(folder, [seed], description="A bright young woman.")
        design.choose(folder, seed)
        return folder

    def reuse(self, **fields):
        return self.call("POST", "/api/voice/reuse", dict({"book": "moby-dick", "from": "typee"}, **fields))

    def record(self, folder):
        return narration.load_narrator(folder)[0]

    def test_a_reused_voice_gives_the_book_the_other_books_clip_words_and_settings(self):
        source = self.other_book()
        status, reply = self.reuse(confirm=2)
        self.assertEqual((status, reply["regenerate"]), (200, 2))
        for key in ("wav_sha256", "ref_text", "description", "seed", "model", "narrator_hash"):
            with self.subTest(key=key):
                self.assertEqual(self.record(self.book_dir)[key], self.record(source)[key])

    def test_reusing_a_voice_that_regenerates_sentences_needs_their_count_confirmed(self):
        self.other_book()
        for confirm in (None, 1, 3):
            with self.subTest(confirm=confirm):
                status, message = self.reuse(confirm=confirm)
                self.assertEqual(status, 409)
                self.assertIn("2 sentences", message)
                self.assertEqual(self.narrator_hash(), self.current)

    def test_reusing_the_voice_the_book_already_has_needs_no_confirmation(self):
        folder = os.path.join(self.root, "typee")
        write_book(folder, title="Typee")
        narrator.import_voice(folder, design.wav_path(self.book_dir, 1),
                              ref_text=self.record(self.book_dir)["ref_text"], description="d", seed=1, model="m")
        status, reply = self.reuse()
        self.assertEqual((status, reply["regenerate"], self.narrator_hash()), (200, 0, self.current))

    def test_reusing_is_refused_while_the_book_is_narrated(self):
        self.other_book()
        with narration.holding(self.book_dir):
            status, message = self.reuse(confirm=2)
        self.assertEqual(status, 409)
        self.assertIn("is being narrated", message)
        self.call("POST", "/api/queue", {"book": "moby-dick"})
        self.runner.active = 1
        self.assertEqual(self.reuse(confirm=2)[0], 409)
        self.assertEqual(self.narrator_hash(), self.current)

    def test_a_voice_that_cannot_be_reused_leaves_the_narrator_as_it_is(self):
        write_book(os.path.join(self.root, "omoo"), title="Omoo")
        source = self.other_book()
        with open(os.path.join(source, narrator.FOLDER, narrator.WAV), "ab") as f:
            f.write(b"x")
        for fields, expected in (({"from": "nobody"}, 404), ({"from": "../x"}, 404), ({"from": "moby-dick"}, 400),
                                 ({"from": "omoo"}, 400), ({"from": "typee"}, 400), ({"book": "nobody"}, 404)):
            with self.subTest(fields=fields):
                self.assertEqual(self.reuse(confirm=2, **fields)[0], expected)
                self.assertEqual(self.narrator_hash(), self.current)

    def test_the_view_names_the_book_and_offers_the_narrators_of_other_books(self):
        self.other_book()
        write_book(os.path.join(self.root, "omoo"), title="Omoo")
        view = self.call("GET", "/api/voice/moby-dick")[1]
        self.assertEqual((view["title"], view["reuse"]),
                         ("Moby-Dick", [{"book": "typee", "title": "Typee", "current": False, "regenerate": 2}]))
        self.reuse(confirm=2)
        view = self.call("GET", "/api/voice/moby-dick")[1]
        self.assertEqual([(b["current"], b["regenerate"]) for b in view["reuse"]], [(True, 0)])

    def test_narrating_a_queued_book_adds_no_second_job_and_starts_the_queue(self):
        self.call("POST", "/api/queue", {"book": "moby-dick", "chapters": "1"})
        status, reply = self.call("POST", "/api/narrate", {"book": "moby-dick"})
        self.assertEqual((status, reply["queued"], reply["job"]["id"]), (200, False, 1))
        self.assertEqual(len(self.runner.queue.jobs()), 1)
        self.assertEqual(self.runner.calls, ["start"])

    def test_narrating_a_book_with_only_a_design_job_queues_the_chosen_chapters(self):
        self.design_job()
        status, reply = self.call("POST", "/api/narrate", {"book": "moby-dick", "chapters": "2"})
        self.assertEqual((status, reply["queued"], reply["job"]["chapters"]), (201, True, "2"))
        self.assertEqual([jobs.kind(j) for j in self.runner.queue.jobs()], [jobs.DESIGN, jobs.NARRATE])
        self.assertEqual(self.runner.calls, ["start"])
        self.assertEqual(self.call("POST", "/api/narrate", {"book": "nobody"})[0], 404)

    def test_sample_lines_are_sentences_of_10_to_20_words_outside_front_matter_in_book_order(self):
        def words(n):
            return " ".join(["word"] * n) + "."

        data = book.from_chapters_json({"frontMatter": True, "chapters": [
            {"index": 0, "title": "Front", "paragraphs": [[words(12)]]},
            {"index": 1, "title": "One", "paragraphs": [[words(9), words(10)], [words(21), words(20)]]},
            {"index": 2, "title": "Two", "paragraphs": [[words(15)]]}]},
            title="T", author="A", source="S", source_sha256="0" * 64)
        atomic.write_json(os.path.join(self.book_dir, book.FILE), data)
        home.ensure(self.book_dir)
        status, reply = self.call("GET", "/api/voice/moby-dick/lines")
        self.assertEqual(status, 200)
        self.assertEqual([(x["id"], x["chapter"], x["text"]) for x in reply["lines"]],
                         [("c001.p001.s002", 1, words(10)), ("c001.p002.s002", 1, words(20)),
                          ("c002.p001.s001", 2, words(15))])

    def test_a_book_with_no_sentence_of_that_length_has_no_sample_lines(self):
        self.assertEqual(self.call("GET", "/api/voice/moby-dick/lines"), (200, {"lines": []}))
        self.assertEqual(self.call("GET", "/api/voice/nobody/lines")[0], 404)

    def test_flagging_a_sentence_ignores_design_jobs_in_the_queue(self):
        self.design_job()
        with mock.patch.object(narration, "flag", lambda folder, sentence: (1, None)):
            status, reply = self.call("POST", "/api/flag", {"book": "moby-dick", "sentence": "c001.p001.s001"})
        self.assertEqual((status, reply["queued"], reply["job"]["chapters"]), (201, True, "1"))


if __name__ == "__main__":
    unittest.main()
