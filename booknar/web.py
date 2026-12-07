"""`serve`: the progress and queue page and its JSON API, on the standard library's HTTP server.

Only the files directly in `booknar/web/` are served, by exact path; anything else outside `/api/`
is 404. A request that changes something must carry a JSON body, and an `Origin` header, when sent,
must name the same host and port as `Host`. When listening on a loopback address, `Host` must be a loopback
name, which blocks DNS rebinding.

A book's chapter files are served under `/api/listen/<book>/audio/`, answering a single-range `Range`
request with `206 Partial Content`. `<book>` is a folder directly inside the books folder. A `v`
query that is not the chapter's current version is refused with 412, so a page never gets bytes of
two encodings of one file.
"""

import http.server
import ipaddress
import json
import os
import re
import sys
import urllib.parse

from booknar import jobs, listen, narration, runner

BOOKS = "books"
WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml"}
MAX_BODY = 64 * 1024
LOOPBACK_NAMES = {"localhost", "127.0.0.1", "[::1]"}
JOB = re.compile(r"^/api/queue/(\d+)(/move)?$")
LISTEN = re.compile(r"^/api/listen/([A-Za-z0-9][A-Za-z0-9._-]*)(?:/(c\d+)|/audio/(\d{3,}\.opus))?$")
RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")
AUDIO = "audio/ogg"
REDO_BATCH = 1


def is_loopback(host):
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def host_name(value):
    """The name in a `Host` or `Origin` netloc, without its port, in lowercase."""
    value = (value or "").strip().lower()
    if value.startswith("["):
        return value[:value.find("]") + 1]
    return value.rsplit(":", 1)[0] if value.count(":") == 1 else value


def static_files(folder=WEB):
    """URL path to file path for every servable file directly in `folder`; `/` is `index.html`."""
    files = {}
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        if os.path.isfile(path) and os.path.splitext(name)[1] in TYPES:
            files["/" + name] = path
    if "/index.html" in files:
        files["/"] = files["/index.html"]
    return files


def byte_range(value, size):
    """`(first, last)` byte, inclusive, for a `Range` header value; None to send the whole file, which
    answers a missing, malformed or multiple range; False when the range cannot be satisfied."""
    m = RANGE.match((value or "").strip())
    if not m or not (m.group(1) or m.group(2)):
        return None
    if not m.group(1):
        n = int(m.group(2))
        return (max(0, size - n), size - 1) if n and size else False
    first = int(m.group(1))
    last = int(m.group(2)) if m.group(2) else size - 1
    if m.group(2) and last < first:
        return None
    if first >= size:
        return False
    return first, min(last, size - 1)


def ranged(path, content_type, range_header):
    """The file at `path`, or the part of it that `range_header` asks for."""
    size = os.path.getsize(path)
    span = byte_range(range_header, size)
    if span is False:
        return 416, "text/plain; charset=utf-8", b"range not satisfiable\n", \
            {"Accept-Ranges": "bytes", "Content-Range": f"bytes */{size}"}
    with open(path, "rb") as f:
        if span is None:
            return 200, content_type, f.read(), {"Accept-Ranges": "bytes"}
        first, last = span
        f.seek(first)
        data = f.read(last - first + 1)
    return 206, content_type, data, {"Accept-Ranges": "bytes", "Content-Range": f"bytes {first}-{last}/{size}"}


class Api:
    """Answers requests: `handle(method, target, headers, body)` returns
    `(status, content type, bytes, extra headers)`."""

    def __init__(self, run, *, loopback=True, files=None):
        self.runner = run
        self.queue = run.queue
        self.loopback = loopback
        self.files = static_files() if files is None else files

    def handle(self, method, target, headers, body=b""):
        if self.loopback and host_name(headers.get("Host")) not in LOOPBACK_NAMES:
            return text(403, "this server answers only to localhost and 127.0.0.1")
        path = target.split("?", 1)[0]
        if not path.startswith("/api/"):
            if method != "GET":
                return text(405, "method not allowed")
            file = self.files.get(path)
            if file is None:
                return text(404, "not found")
            with open(file, "rb") as f:
                return 200, TYPES[os.path.splitext(file)[1]], f.read(), {}
        if method == "GET":
            try:
                return self.get(path, headers, urllib.parse.parse_qs(target.partition("?")[2]))
            except listen.ListenError as e:
                return text(404, str(e))
            except (narration.NarrationError, OSError) as e:
                return text(400, str(e))
        origin = headers.get("Origin")
        if origin is not None and \
                urllib.parse.urlsplit(origin).netloc.lower() != (headers.get("Host") or "").strip().lower():
            return text(403, "cross-origin request refused")
        if (headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            return text(415, "send application/json")
        try:
            data = json.loads(body or b"{}")
        except ValueError:
            return text(400, "the body is not JSON")
        if not isinstance(data, dict):
            return text(400, "the body must be a JSON object")
        try:
            return self.change(method, path, data)
        except jobs.NotFound as e:
            return text(404, str(e))
        except runner.Busy as e:
            return text(409, str(e))
        except jobs.QueueError as e:
            return text(400, str(e))

    def book_folder(self, name):
        """The folder of the book `name` directly inside the books folder, or None."""
        if not isinstance(name, str) or not LISTEN.match(f"/api/listen/{name}"):
            return None
        real = os.path.realpath(os.path.join(self.queue.root, name))
        if os.path.dirname(real) != self.queue.root or not os.path.isfile(os.path.join(real, "book.json")):
            return None
        return real

    def get(self, path, headers, query=None):
        m = LISTEN.match(path)
        if m:
            folder = self.book_folder(m.group(1))
            if folder is None:
                return text(404, f"no book {m.group(1)}")
            if m.group(3):
                file = os.path.join(folder, "audio", m.group(3))
                if not os.path.isfile(file):
                    return text(404, "not found")
                wanted = (query or {}).get("v")
                if wanted and wanted[0] != listen.version(folder, "c" + m.group(3).split(".")[0]):
                    return text(412, "the chapter has been encoded again; reload it")
                return ranged(file, AUDIO, headers.get("Range"))
            if m.group(2):
                return js(200, listen.chapter(folder, m.group(2)))
            return js(200, dict(listen.contents(folder), book=m.group(1)))
        if path == "/api/status":
            return js(200, self.runner.status())
        if path == "/api/queue":
            return js(200, self.runner.queue_view())
        if path == "/api/books":
            return js(200, {"books": self.queue.books()})
        return text(404, "not found")

    def change(self, method, path, data):
        if method == "POST" and path == "/api/start":
            self.runner.start()
            return js(200, self.runner.status())
        if method == "POST" and path == "/api/pause":
            self.runner.pause()
            return js(200, self.runner.status())
        if method == "POST" and path == "/api/stop":
            self.runner.stop()
            return js(200, self.runner.status())
        if method == "POST" and path == "/api/queue":
            job = self.queue.add(data.get("book"), data.get("chapters"), data.get("batch", 8))
            return js(201, job)
        if method == "POST" and path == "/api/flag":
            return self.flag(data.get("book"), data.get("sentence"))
        m = JOB.match(path)
        if m:
            job_id = int(m.group(1))
            if method == "DELETE" and not m.group(2):
                self.runner.remove(job_id)
                return js(200, self.runner.queue_view())
            if method == "POST" and m.group(2):
                self.queue.move(job_id, data.get("index"))
                return js(200, self.runner.queue_view())
        return text(404, "not found")

    def flag(self, name, sentence):
        """Flags the sentence for regeneration and queues its chapter, unless a job that is not running
        already narrates that chapter alone."""
        folder = self.book_folder(name)
        if folder is None:
            raise jobs.NotFound(f"no book {name}")
        try:
            number, _ = narration.flag(folder, sentence)
        except (narration.NarrationError, OSError) as e:
            raise jobs.QueueError(str(e)) from None
        view = self.runner.queue_view()
        for job in view["jobs"]:
            if job["book"] == name and job["chapters"] == str(number) and job["id"] != view["active"]:
                return js(200, {"sentence": sentence, "job": job, "queued": False})
        job = self.queue.add(name, str(number), REDO_BATCH)
        return js(201, {"sentence": sentence, "job": job, "queued": True})


def text(status, message):
    return status, "text/plain; charset=utf-8", (message + "\n").encode("utf-8"), {}


def js(status, obj):
    return status, "application/json", json.dumps(obj, ensure_ascii=False).encode("utf-8"), {}


class Handler(http.server.BaseHTTPRequestHandler):
    """Hands each request to `api`, set on a subclass by `handler`."""

    api = None
    server_version = "booknar"
    sys_version = ""

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def do_HEAD(self):
        self.dispatch("GET")

    def do_DELETE(self):
        self.dispatch("DELETE")

    def dispatch(self, method):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= MAX_BODY:
            return self.reply(*text(400 if length < 0 else 413, "bad or oversized body"))
        body = self.rfile.read(length) if length else b""
        try:
            self.reply(*self.api.handle(method, self.path, self.headers, body))
        except Exception as e:
            self.log_error("%s: %s", type(e).__name__, e)
            self.reply(*text(500, "server error"))

    def reply(self, status, content_type, data, extra=None):
        self.send_response(status)
        for name, value in (extra or {}).items():
            self.send_header(name, value)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def log_message(self, format, *args):
        pass

    def log_error(self, format, *args):
        sys.stderr.write("booknar serve: " + (format % args) + "\n")


def handler(api):
    return type("BoundHandler", (Handler,), {"api": api})


def serve(host, port, *, model=None, books=BOOKS):
    os.makedirs(books, exist_ok=True)
    run = runner.Runner(jobs.Queue(books), model=model)
    loopback = is_loopback(host)
    server = http.server.ThreadingHTTPServer((host, port), handler(Api(run, loopback=loopback)))
    server.daemon_threads = True
    shown = f"[{host}]" if ":" in host else host
    print(f"serving http://{shown}:{port}/ with the queue in {run.queue.path}", flush=True)
    if not loopback:
        print(f"the page has no login: anyone who can reach {shown}:{port} can start and stop narration",
              flush=True)
    run.run()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        run.close(timeout=30)
    return 0
