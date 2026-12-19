import contextlib
import email.message
import io
import json
import os
import tempfile
import unittest

from booknar import atomic, export, jobs, narration, runner, web
from tests.unit.test_jobs import write_book


class FakeRunner:
    def __init__(self, q):
        self.queue = q
        self.calls = []
        self.active = None
        self.job = self.progress = None

    def start(self):
        self.calls.append("start")

    def pause(self):
        self.calls.append("pause")

    def add_voices(self, *args):
        return self.queue.add_voices(*args)

    def add_design(self, *args):
        return self.queue.add_design(*args)

    def stop(self):
        self.calls.append("stop")

    def remove(self, job_id):
        if job_id == self.active:
            raise runner.Busy("the job is running")
        self.queue.remove(job_id)

    def remove_book(self, book, discard):
        if any(j["id"] == self.active and j["book"] == book for j in self.queue.jobs()):
            raise runner.Busy("a job for the book is running")
        result = discard()
        self.queue.remove_book(book)
        return result

    @contextlib.contextmanager
    def copying(self, book):
        if any(j["id"] == self.active and j["book"] == book for j in self.queue.jobs()):
            raise runner.Busy("a job for the book is running")
        yield lambda: False

    @contextlib.contextmanager
    def changing(self, book):
        yield

    def status(self):
        figures = {} if self.job is None else {"job": self.job, "progress": self.progress}
        return {"state": "idle", **figures}

    def queue_view(self):
        return {"running": False, "active": self.active, "jobs": self.queue.jobs()}


def headers(**fields):
    h = email.message.Message()
    for name, value in fields.items():
        h[name.replace("_", "-")] = value
    return h


class Api(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.join(self.tmp.name, "books")
        write_book(os.path.join(self.root, "moby-dick"))
        self.runner = FakeRunner(jobs.Queue(self.root))
        self.api = web.Api(self.runner)

    def call(self, method, target, body=None, host="127.0.0.1:8470", origin="http://127.0.0.1:8470", api=None):
        fields = {"Host": host}
        data = b""
        if method != "GET":
            fields["Content-Type"] = "application/json"
            if origin:
                fields["Origin"] = origin
            data = json.dumps(body or {}).encode()
        status, content_type, reply, _ = (api or self.api).handle(method, target, headers(**fields), data)
        return status, json.loads(reply) if content_type == "application/json" else reply.decode()

    def test_a_job_is_added_moved_and_removed_through_the_api(self):
        status, job = self.call("POST", "/api/queue", {"book": "moby-dick", "chapters": "1-2", "batch": 4})
        self.assertEqual((status, job["id"], job["chapters"], job["batch"]), (201, 1, "1-2", 4))
        self.call("POST", "/api/queue", {"book": "moby-dick"})
        status, view = self.call("POST", "/api/queue/2/move", {"index": 0})
        self.assertEqual((status, [j["id"] for j in view["jobs"]]), (200, [2, 1]))
        status, view = self.call("DELETE", "/api/queue/2")
        self.assertEqual((status, [j["id"] for j in view["jobs"]]), (200, [1]))
        self.assertEqual([j["id"] for j in jobs.Queue(self.root).jobs()], [1])
        status, view = self.call("GET", "/api/queue")
        self.assertEqual([j["book"] for j in view["jobs"]], ["moby-dick"])

    def recording(self):
        status, view = self.call("GET", "/api/listen/moby-dick")
        self.assertEqual(status, 200)
        return view["recording"]

    def test_listen_names_the_chapter_the_active_job_is_recording(self):
        job = self.runner.queue.add("moby-dick")
        self.runner.active, self.runner.job = job["id"], job
        self.assertIsNone(self.recording())  # before its first batch
        self.runner.progress = {"chapter": "c002"}
        self.assertEqual(self.recording(), "c002")
        self.runner.active = None  # the runner keeps a finished job's figures
        self.assertIsNone(self.recording())

    def test_listen_names_no_chapter_for_another_book_or_a_design_job(self):
        write_book(os.path.join(self.root, "typee"), title="Typee")
        self.runner.progress = {"chapter": "c001"}
        other = self.runner.queue.add("typee")
        self.runner.active, self.runner.job = other["id"], other
        self.assertIsNone(self.recording())
        design = self.runner.queue.add_design("moby-dick", "A calm voice", "One two three four five.", "English", 1)
        self.runner.active, self.runner.job = design["id"], design
        self.assertIsNone(self.recording())

    def test_a_book_without_a_manifest_lists_its_chapters_as_not_complete(self):
        status, view = self.call("GET", "/api/listen/moby-dick")
        self.assertEqual((status, view["title"], view["author"]), (200, "Moby-Dick", "Herman Melville"))
        self.assertEqual([(c["id"], c["complete"], c["front_matter"]) for c in view["chapters"]],
                         [("c000", False, True), ("c001", False, False), ("c002", False, False)])

    def test_start_pause_and_stop_reach_the_runner(self):
        for action in ("start", "pause", "stop"):
            self.assertEqual(self.call("POST", f"/api/{action}")[0], 200)
        self.assertEqual(self.runner.calls, ["start", "pause", "stop"])

    def test_refusals_answer_with_their_status(self):
        self.call("POST", "/api/queue", {"book": "moby-dick"})
        self.runner.active = 1
        self.assertEqual(self.call("DELETE", "/api/queue/1")[0], 409)
        self.assertEqual(self.call("DELETE", "/api/queue/9")[0], 404)
        self.assertEqual(self.call("POST", "/api/queue", {"book": "moby-dick", "batch": 20})[0], 400)
        self.assertEqual(self.call("POST", "/api/queue", {"book": "../../x"})[0], 400)
        self.assertEqual(self.call("POST", "/api/nothing")[0], 404)
        self.assertEqual(self.call("GET", "/api/nothing")[0], 404)

    def test_status_and_books_are_served_as_json(self):
        self.assertEqual(self.call("GET", "/api/status"), (200, {"state": "idle"}))
        status, books = self.call("GET", "/api/books")
        self.assertEqual([b["title"] for b in books["books"]], ["Moby-Dick"])

    def test_a_change_from_another_origin_is_refused(self):
        for origin in ("http://evil.example", "http://127.0.0.1:9999", "null"):
            with self.subTest(origin=origin):
                self.assertEqual(self.call("POST", "/api/start", origin=origin)[0], 403)
        self.assertEqual(self.runner.calls, [])
        self.assertEqual(self.call("POST", "/api/start", origin=None)[0], 200)

    def test_a_change_without_a_json_body_is_refused(self):
        h = headers(Host="127.0.0.1:8470", Content_Type="text/plain")
        self.assertEqual(self.api.handle("POST", "/api/start", h, b"{}")[0], 415)
        h = headers(Host="127.0.0.1:8470", Content_Type="application/json")
        self.assertEqual(self.api.handle("POST", "/api/start", h, b"[1]")[0], 400)
        self.assertEqual(self.runner.calls, [])

    def test_on_loopback_a_request_naming_another_host_is_refused(self):
        self.assertEqual(self.call("GET", "/api/status", host="rebound.example:8470")[0], 403)
        self.assertEqual(self.call("GET", "/", host="localhost:8470")[0], 200)
        wide = web.Api(self.runner, loopback=False)
        self.assertEqual(self.call("GET", "/api/status", host="desk.tail1234.ts.net:8470", api=wide)[0], 200)


class Requests(unittest.TestCase):
    """Whole HTTP requests through the handler, without a socket."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.join(self.tmp.name, "books")
        os.makedirs(self.root)
        self.handler = web.handler(web.Api(FakeRunner(jobs.Queue(self.root))))

    def request(self, raw):
        handler_class = self.handler

        class Once(handler_class):
            def setup(self):
                self.rfile = io.BytesIO(raw)
                self.wfile = io.BytesIO()

            def finish(self):
                Once.reply_bytes = self.wfile.getvalue()

        Once(None, ("127.0.0.1", 50000), None)
        head, _, body = Once.reply_bytes.partition(b"\r\n\r\n")
        self.head = head.decode("latin-1").split("\r\n")
        return int(head.split(b" ", 2)[1]), body

    def get(self, path):
        return self.request(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:8470\r\n\r\n".encode())

    def test_the_page_and_its_files_are_served(self):
        for path in ("/", "/index.html", "/app.js", "/style.css"):
            with self.subTest(path=path):
                self.assertEqual(self.get(path)[0], 200)
        self.assertIn(b"book-nar", self.get("/")[1])

    def test_a_path_outside_the_served_files_is_not_found(self):
        for path in ("/../AGENTS.md", "/%2e%2e/AGENTS.md", "/..%2fAGENTS.md", "/%5c..%5cAGENTS.md",
                     "/..\\AGENTS.md", "/web.py", "/../web.py", "/%2e%2e/%2e%2e/AGENTS.md", "/index.html/",
                     "/INDEX.HTML", "/app.js%00", "/books/queue.json", "/api/../AGENTS.md"):
            with self.subTest(path=path):
                status, body = self.get(path)
                self.assertEqual(status, 404)
                self.assertNotIn(b"AGENTS", body)

    def test_a_post_through_the_handler_reaches_the_api(self):
        body = b'{"book": "x"}'
        status, reply = self.request(b"POST /api/queue HTTP/1.1\r\nHost: 127.0.0.1:8470\r\n"
                                     b"Content-Type: application/json\r\n"
                                     b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)
        self.assertEqual(status, 400)
        self.assertIn(b"not a book folder", reply)

    def test_an_oversized_body_is_refused_unread(self):
        status, _ = self.request(b"POST /api/queue HTTP/1.1\r\nHost: 127.0.0.1:8470\r\n"
                                 b"Content-Type: application/json\r\nContent-Length: 10000000\r\n\r\n")
        self.assertEqual(status, 413)


class Audio(unittest.TestCase):
    """Chapter files served with Range support."""

    DATA = bytes(range(256)) * 4

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.join(self.tmp.name, "books")
        write_book(os.path.join(self.root, "moby-dick"))
        atomic.write_bytes(os.path.join(self.root, "moby-dick", "audio", "019.opus"), self.DATA)
        self.api = web.Api(FakeRunner(jobs.Queue(self.root)))

    def get(self, path="/api/listen/moby-dick/audio/019.opus", range_header=None):
        fields = {"Host": "127.0.0.1:8470"}
        if range_header is not None:
            fields["Range"] = range_header
        return self.api.handle("GET", path, headers(**fields))

    def test_a_range_request_returns_206_with_its_bytes_and_content_range(self):
        status, content_type, data, extra = self.get(range_header="bytes=100-199")
        self.assertEqual((status, content_type, data), (206, "audio/ogg", self.DATA[100:200]))
        self.assertEqual(extra, {"Accept-Ranges": "bytes", "Content-Range": "bytes 100-199/1024"})

    def test_open_suffix_and_overlong_ranges_end_at_the_last_byte(self):
        for value in ("bytes=1000-", "bytes=-24", "bytes=1000-5000"):
            with self.subTest(value=value):
                status, _, data, extra = self.get(range_header=value)
                self.assertEqual((status, data, extra["Content-Range"]), (206, self.DATA[1000:], "bytes 1000-1023/1024"))

    def test_without_a_usable_range_the_whole_file_is_sent(self):
        for value in (None, "bytes=0-1,5-6", "bytes=9-3", "items=0-1", "bytes=-"):
            with self.subTest(value=value):
                status, _, data, extra = self.get(range_header=value)
                self.assertEqual((status, data, extra), (200, self.DATA, {"Accept-Ranges": "bytes"}))

    def test_a_range_past_the_end_is_not_satisfiable(self):
        for value in ("bytes=1024-", "bytes=-0"):
            with self.subTest(value=value):
                status, _, _, extra = self.get(range_header=value)
                self.assertEqual((status, extra["Content-Range"]), (416, "bytes */1024"))

    def test_a_request_for_an_earlier_encoding_of_the_file_is_refused(self):
        work = narration.work_dir(os.path.join(self.root, "moby-dick"))
        atomic.write_json(os.path.join(work, "c019", "encoded.json"), {"input_sha": "new"})
        path = "/api/listen/moby-dick/audio/019.opus"
        self.assertEqual(self.get(path + "?v=old", range_header="bytes=0-9")[0], 412)
        self.assertEqual(self.get(path + "?v=new", range_header="bytes=0-9")[0], 206)

    def test_only_a_books_chapter_files_are_served(self):
        with open(os.path.join(self.root, "moby-dick", "audio", "notes.txt"), "w") as f:
            f.write("x")
        for path in ("/api/listen/moby-dick/audio/notes.txt", "/api/listen/moby-dick/audio/../book.json",
                     "/api/listen/../moby-dick/audio/019.opus", "/api/listen/queue.json/audio/019.opus",
                     "/api/listen/moby-dick/audio/018.opus", "/api/listen/typee/audio/019.opus",
                     "/api/listen/moby-dick/audio/19.opus", "/api/listen/.moby/audio/019.opus"):
            with self.subTest(path=path):
                self.assertEqual(self.get(path)[0], 404)

    def test_a_range_request_through_the_handler_sends_its_headers(self):
        requests = Requests()
        requests.handler = web.handler(self.api)
        status, body = requests.request(b"GET /api/listen/moby-dick/audio/019.opus HTTP/1.1\r\n"
                                        b"Host: 127.0.0.1:8470\r\nRange: bytes=10-19\r\n\r\n")
        self.assertEqual((status, body), (206, self.DATA[10:20]))
        self.assertIn("Content-Range: bytes 10-19/1024", requests.head)
        self.assertIn("Accept-Ranges: bytes", requests.head)
        self.assertIn("Content-Length: 10", requests.head)
        status, body = requests.request(b"HEAD /api/listen/moby-dick/audio/019.opus HTTP/1.1\r\n"
                                        b"Host: 127.0.0.1:8470\r\n\r\n")
        self.assertEqual((status, body), (200, b""))
        self.assertIn("Content-Length: 1024", requests.head)


class Mp3(unittest.TestCase):
    """A complete chapter downloaded as MP3, made by a fake encoder."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.join(self.tmp.name, "books")
        self.folder = os.path.join(self.root, "moby-dick")
        write_book(self.folder)
        atomic.write_bytes(os.path.join(self.folder, "audio", "001.opus"), b"opus")
        atomic.write_json(os.path.join(self.folder, "manifest.json"), {
            "format": "book-nar/manifest", "version": 2, "book": {"title": "Moby-Dick", "author": "Herman Melville"},
            "chapters": [{"id": "c000", "title": "Front", "front_matter": True, "complete": False},
                         {"id": "c001", "title": "Loomings", "front_matter": False, "complete": True,
                          "file": "audio/001.opus", "duration_s": 12.5},
                         {"id": "c002", "title": "The Carpet-Bag", "front_matter": False, "complete": False}]})
        self.calls = []
        self.failure = None
        self.api = web.Api(FakeRunner(jobs.Queue(self.root)), encoder=self.encode)

    def encode(self, source, output, tags, duration_s):
        self.calls.append((source, tags, duration_s))
        if self.failure:
            raise export.ExportError(self.failure)
        with open(source, "rb") as f, open(output, "wb") as out:
            out.write(f.read() + b" as mp3")
        self.outputs = output

    def get(self, path):
        return self.api.handle("GET", path, headers(Host="127.0.0.1:8470"))

    def test_a_complete_chapter_is_sent_as_a_named_mp3_attachment(self):
        status, content_type, data, extra = self.get("/api/listen/moby-dick/mp3/001.mp3")
        self.assertEqual((status, content_type, data), (200, "audio/mpeg", b"opus as mp3"))
        self.assertEqual(extra, {"Content-Disposition": 'attachment; filename="moby-dick-001-loomings.mp3"'})
        source, tags, duration = self.calls[0]
        self.assertEqual(os.path.normpath(source), os.path.join(self.folder, "audio", "001.opus"))
        self.assertEqual((tags, duration), ({"title": "Loomings", "album": "Moby-Dick", "artist": "Herman Melville",
                                             "track": "2/3"}, 12.5))

    def test_the_temporary_file_is_removed_after_the_reply(self):
        self.get("/api/listen/moby-dick/mp3/001.mp3")
        self.assertFalse(os.path.exists(os.path.dirname(self.outputs)))

    def test_a_chapter_that_is_not_complete_or_missing_is_404(self):
        for path in ("/api/listen/moby-dick/mp3/002.mp3", "/api/listen/moby-dick/mp3/007.mp3",
                     "/api/listen/typee/mp3/001.mp3", "/api/listen/../moby-dick/mp3/001.mp3"):
            with self.subTest(path=path):
                self.assertEqual(self.get(path)[0], 404)
        self.assertEqual(self.calls, [])

    def test_a_failed_encode_is_500_with_the_message(self):
        self.failure = "001.opus: ffmpeg exited 1 encoding: boom"
        status, _, data, _ = self.get("/api/listen/moby-dick/mp3/001.mp3")
        self.assertEqual((status, data), (500, b"001.opus: ffmpeg exited 1 encoding: boom\n"))


class Mp3Names(unittest.TestCase):
    def test_a_downloaded_chapter_is_named_by_book_number_and_title(self):
        for book, number, title, name in (
                ("nttfhg-6-15", 0, "Chapter 6. Dismantling Lives (Sarah)",
                 "nttfhg-6-15-000-chapter-6-dismantling-lives-sarah.mp3"),
                ("a-tale-of-two-cities", 2, "CHAPTER II.", "a-tale-of-two-cities-002-chapter-ii.mp3"),
                ("a-tale-of-two-cities", 1, "Book the First\u2014Recalled to Life. CHAPTER I.",
                 "a-tale-of-two-cities-001-book-the-first-recalled-to-life-chapter-i.mp3"),
                ("moby-dick", 4, "Part One\u2013The Start", "moby-dick-004-part-one-the-start.mp3")):
            with self.subTest(title=title):
                self.assertEqual(web.mp3_name(book, number, title), name)

    def test_a_title_with_no_ascii_letter_or_digit_adds_nothing_to_the_name(self):
        self.assertEqual(web.mp3_name("war-and-peace", 3, "\u0413\u043b\u0430\u0432\u0430 \u2014 * * *"),
                         "war-and-peace-003.mp3")


class Hosts(unittest.TestCase):
    def test_loopback_addresses_are_told_apart_from_others(self):
        self.assertEqual([web.is_loopback(h) for h in ("127.0.0.1", "localhost", "::1", "0.0.0.0", "100.64.1.2",
                                                      "desk")],
                         [True, True, True, False, False, False])

    def test_host_names_lose_their_port(self):
        self.assertEqual([web.host_name(h) for h in ("LocalHost:8470", "[::1]:8470", "127.0.0.1", None)],
                         ["localhost", "[::1]", "127.0.0.1", ""])


if __name__ == "__main__":
    unittest.main()
