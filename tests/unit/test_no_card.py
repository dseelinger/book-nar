"""What `serve` does on a PC whose card cannot narrate."""

import contextlib
import functools
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest

from booknar import encode, home, jobs, manifest, runner, runtime, web
from tests.unit.test_cast import LORRY_LINE
from tests.unit.test_encode import FakeFfmpeg
from tests.unit.test_jobs import write_book
from tests.unit.test_voiced_parts import VoicedBook
from tests.unit.test_web import FakeRunner, headers

REASON = "no NVIDIA card found: nvidia-smi is not installed. Narration needs an NVIDIA card"
CARD = "NVIDIA GeForce RTX 4090, 596.21, 8.9, 24564"


def answers(stdout="", returncode=0, raises=None):
    def run(command, **kwargs):
        if raises:
            raise raises
        return subprocess.CompletedProcess(command, returncode, stdout, "")
    return run


def snapshot(folder):
    """Every file under `folder` with its bytes."""
    found = {}
    for where, _, names in os.walk(folder):
        for name in names:
            path = os.path.join(where, name)
            if name != web.LOCK:
                with open(path, "rb") as f:
                    found[os.path.relpath(path, folder)] = f.read()
    return found


def call(api, method, target, body=None):
    fields = {"Host": "127.0.0.1:8470"}
    data = b""
    if method != "GET":
        fields["Content-Type"] = "application/json"
        data = json.dumps(body or {}).encode()
    status, content_type, reply, _ = api.handle(method, target, headers(**fields), data)
    return status, json.loads(reply) if content_type == "application/json" else reply.decode()


class CardCheck(unittest.TestCase):
    def test_a_card_that_can_narrate_is_not_refused(self):
        self.assertEqual(runtime.serve_refusals(answers(CARD)), (None, None))

    def test_each_refusal_of_the_card_check_is_given_with_its_reason(self):
        for run in (answers(raises=OSError()), answers(returncode=9),
                    answers("GeForce GTX 1080, 596.21, 6.1, 8192"), answers("RTX 3070, 551.00, 8.6, 8192"),
                    answers("RTX 3050, 596.21, 8.6, 4096")):
            refusal, gemma = runtime.serve_refusals(run)
            self.assertTrue(refusal)
            self.assertEqual(refusal, gemma)
            self.assertEqual(refusal, runtime.card_refusal(run))

    def test_a_timeout_and_unreadable_output_do_not_refuse(self):
        for run in (answers(raises=subprocess.TimeoutExpired("nvidia-smi", 1)), answers("what"), answers("")):
            self.assertEqual(runtime.serve_refusals(run), (None, None))
            self.assertTrue(runtime.card_refusal(run))


class Books(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.join(tmp.name, "books")
        self.book = os.path.join(self.root, "moby-dick")
        write_book(self.book)


class Refused(Books):
    def setUp(self):
        super().setUp()
        self.runner = FakeRunner(jobs.Queue(self.root, stored=False))
        self.api = web.Api(self.runner, card={"able": False, "reason": REASON})

    def test_status_gives_the_result_and_the_reason(self):
        self.assertEqual(call(self.api, "GET", "/api/status")[1]["narration"], {"able": False, "reason": REASON})

    def test_each_request_that_needs_the_card_is_409_with_the_reason_and_changes_nothing(self):
        before = snapshot(self.root)
        for path, body in (("/api/start", {}), ("/api/narrate", {"book": "moby-dick"}),
                           ("/api/queue", {"book": "moby-dick"}),
                           ("/api/flag", {"book": "moby-dick", "sentence": "c001.p001.s001"}),
                           ("/api/voice/design", {"book": "moby-dick", "description": "low", "ref_text": "a line",
                                                  "language": "English"}),
                           ("/api/setup", {}), ("/api/speakers/moby-dick/find", {"confirm": True}),
                           ("/api/speakers/moby-dick/voices", {"names": ["Ahab"]})):
            with self.subTest(path=path):
                self.assertEqual(call(self.api, "POST", path, body), (409, REASON + "\n"))
        self.assertEqual(snapshot(self.root), before)
        self.assertEqual(self.runner.calls, [])


class Narrated(VoicedBook):
    """A book narrated in the cast's voices on a PC that can narrate, served by one that cannot."""

    def setUp(self):
        super().setUp()
        self.cast_lorry_and_pross()
        self.narrate()
        encode.update(self.book_dir, ids={"c004"}, ffmpeg=FakeFfmpeg())
        manifest.write(self.book_dir, model="Base")
        self.runner = FakeRunner(jobs.Queue(os.path.join(self.root, "books"), stored=False))
        self.api = web.Api(self.runner, card={"able": False, "reason": REASON})

    def test_reassign_records_the_speaker_and_answers_with_no_job(self):
        status, reply = call(self.api, "POST", "/api/speakers/tale/reassign",
                             {"quotation": "c004.p099.q1", "character": "k2"})
        self.assertEqual((status, reply), (200, {"flagged": [LORRY_LINE], "job": None}))
        self.assertEqual(self.runner.queue.jobs(), [])
        said = call(self.api, "GET", "/api/listen/tale/c004")[1]["speakers"]["sentences"][LORRY_LINE]
        self.assertEqual(said[0]["character"], "k2")

    def test_a_book_with_only_its_text_manifest_and_audio_is_listed_and_plays(self):
        for name in os.listdir(self.book_dir):
            if name not in ("book.json", "manifest.json", "audio"):
                path = os.path.join(self.book_dir, name)
                shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)
        (book,) = call(self.api, "GET", "/api/library")[1]["books"]
        self.assertEqual((book["chapters"]["complete"], book["has_narrator"]), (1, False))
        self.assertGreater(book["chapters"]["duration_s"], 0)
        chapters = call(self.api, "GET", "/api/listen/tale")[1]["chapters"]
        self.assertEqual([c["id"] for c in chapters if c["complete"]], ["c004"])
        self.assertTrue(call(self.api, "GET", "/api/listen/tale/c004")[1]["complete"])


class QueueFile(Books):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = tmp.name

    def test_starting_deleting_a_book_and_quitting_leave_a_started_queue_as_it_was(self):
        write_book(os.path.join(self.root, "other"))
        queue = jobs.Queue(self.root, folder=self.state)
        with home.using(self.state):
            queue.add("moby-dick")
            queue.add("other")
        queue.set_running(True)
        with open(queue.path, "rb") as f:
            before = f.read()
        replies = []

        class Server:
            def __init__(self, address, handler_class):
                pass

            def serve_forever(server):
                api = server.RequestHandlerClass.api
                replies.append(call(api, "GET", "/api/queue")[1])
                replies.append(call(api, "DELETE", "/api/books/moby-dick")[0])
                replies.append(call(api, "POST", "/api/quit")[0])
                api._quit.join()

            def shutdown(self):
                pass

            def server_close(self):
                pass

        real = functools.partial(runner.Runner, elite_running=lambda: [], gpu_memory=lambda: (0, 0), echo=None)
        with contextlib.redirect_stdout(io.StringIO()):
            web.serve("127.0.0.1", 8470, books=self.root, state=self.state, server_class=Server, runner_class=real,
                      card_check=lambda: (REASON, REASON))
        self.assertEqual(replies, [{"running": False, "active": None, "jobs": [], "copying": []}, 200, 202])
        self.assertFalse(os.path.exists(os.path.join(self.root, "moby-dick")))
        with open(queue.path, "rb") as f:
            self.assertEqual(f.read(), before)

    def test_a_check_that_gives_no_answer_reads_and_runs_the_queue_as_before(self):
        jobs.Queue(self.root, folder=self.state).add("moby-dick")
        seen = []

        class Runner(FakeRunner):
            def __init__(self, queue, config=None, model=None):
                super().__init__(queue)

            def run(self):
                seen.append("run")

            def close(self, timeout=None):
                pass

        class Server:
            def __init__(self, address, handler_class):
                pass

            def serve_forever(server):
                api = server.RequestHandlerClass.api
                seen.append(call(api, "GET", "/api/status")[1]["narration"])
                seen.append(len(call(api, "GET", "/api/queue")[1]["jobs"]))

            def server_close(self):
                pass

        unread = functools.partial(runtime.serve_refusals, answers(raises=subprocess.TimeoutExpired("nvidia-smi", 1)))
        with contextlib.redirect_stdout(io.StringIO()):
            web.serve("127.0.0.1", 8470, books=self.root, state=self.state, server_class=Server, runner_class=Runner,
                      card_check=unread)
        self.assertEqual(seen, ["run", {"able": True, "reason": None}, 1])

    def test_a_queue_that_is_not_stored_reads_no_file_and_writes_none(self):
        path = os.path.join(self.root, jobs.FILE)
        with open(path, "w", encoding="utf-8") as f:
            f.write("not json")
        queue = jobs.Queue(self.root, stored=False)
        queue.set_running(False)
        queue.remove_book("moby-dick")
        with self.assertRaises(jobs.QueueError):
            queue.add("moby-dick")
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), "not json")


if __name__ == "__main__":
    unittest.main()
