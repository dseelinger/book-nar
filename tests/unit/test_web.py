import email.message
import io
import json
import os
import tempfile
import unittest

from booknar import jobs, runner, web
from tests.unit.test_jobs import write_book


class FakeRunner:
    def __init__(self, q):
        self.queue = q
        self.calls = []
        self.active = None

    def start(self):
        self.calls.append("start")

    def pause(self):
        self.calls.append("pause")

    def stop(self):
        self.calls.append("stop")

    def remove(self, job_id):
        if job_id == self.active:
            raise runner.Busy("the job is running")
        self.queue.remove(job_id)

    def status(self):
        return {"state": "idle"}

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
        status, content_type, reply = (api or self.api).handle(method, target, headers(**fields), data)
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
