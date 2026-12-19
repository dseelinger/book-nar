"""`serve`: the web page and its JSON API, on the standard library's HTTP server.

Only the files directly in `booknar/web/` are served, by exact path; anything else outside `/api/`
is 404. A request that changes something must carry a JSON body, and an `Origin` header, when sent,
must name the same host and port as `Host`. When listening on a loopback address, `Host` must be a loopback
name, which blocks DNS rebinding.

`POST /api/books?name=<file name>&title=&author=&source=&folder=` is the exception to the JSON rule:
its body is a `.txt`, `.epub` or `.docx` file sent as `application/octet-stream`, of at most `upload.most_bytes`
for its name, which `upload.add` imports into a new folder in the books folder. Only `name` is required.
`POST /api/voice/sample?book=&name=&start=&character=` is the other: its body is a sound file of at
most 200 MB, called `name`, with an extension of `recording.EXTENSIONS`. It is written to a staging
folder in the books folder and removed once ffmpeg has decoded it from `start`, in seconds. The
passage found there becomes a sample with no words (see `design.add_recording`) for the narrator, or
for the cast ID `character`; the reply is its record.

`GET /api/gutenberg?q=&language=en&sort=title|author|date` searches Project Gutenberg's catalog (see
`gutenberg`) and answers `{"total", "books", "warning"}`. `POST /api/gutenberg/add` with `{"number": n}`
adds book `n` as an upload does, unless it is still under US copyright.

`DELETE /api/books/<book>` deletes the book's folder, with its text, narrator and audio, and removes
its jobs from the queue, then the book's work files from the state folder (see `home`). It is refused
with 409 for a book of another PC, and while one of its jobs runs, another process narrates it or finds
its speakers, or its work files are being moved. Any other request that changes a book is refused with
409 while `home.refusal` gives a reason.

`POST /api/books/<book>/copy` with `{"title"}` copies the book under that title into a new folder (see
`copying`) and answers `{"book", "title"}` once the copy is whole, which can take minutes. It is refused
with 409 for a title that `copying.check_title` refuses, whenever `DELETE` would be refused, while
`home.refusal` gives a reason, and while a request changes the book or a voice is recorded for it.
During the copy, each request that changes or deletes the book is refused with 409, its jobs wait, and
the Library gives it `copying` true.

The replies for the Library, Listen, Speakers and Voice pages have `play_only`, why this PC can only play
the book, or None (see `home.play_only`).

What belongs to one PC is in its state folder (see `perpc`), so several PCs can share a books
folder. One server at a time uses a state folder: it holds the lock file `<state>/serving.lock` (see
`narration.locked`) from before it reads the queue until after its runner has closed. It binds its
port exclusively.

A book's chapter files are served under `/api/listen/<book>/audio/`, answering a single-range `Range`
request with `206 Partial Content`. `<book>` is a folder directly inside the books folder. A `v`
query that is not the chapter's current version is refused with 412, so a page never gets bytes of
two encodings of one file.

`GET /api/listen/<book>/mp3/<number>.mp3` encodes a complete chapter as MP3 (see `export.encode_mp3`) and
answers with it as an attachment named `<book>-<number>-<title>.mp3` (see `mp3_name`). A chapter that is
not complete is 404; a failed encode is 500 with ffmpeg's message.

A book's voice candidates are served as WAV under `/api/voice/<book>/candidates/`, and its narrator
clip as `/api/voice/<book>/narrator.wav`. `/api/voice/<book>/lines` gives the sentences a sample may
read. `POST /api/voice/choose` makes a candidate the narrator and `POST /api/voice/reuse` copies
another book's. Either one, when it would make done sentences be generated again, needs `confirm` set
to their number, and is refused while the book is being narrated. A sample made from a sound file by
`POST /api/voice/sample` is a candidate like the others, served and chosen the same way.

`POST /api/record` with `{"book", "character"}` records what Windows plays on the default output
device until it has a sample's passage (see `record`), and makes it a sample with no words for the
narrator or the cast ID `character`. It answers 202 at once. `GET /api/record` gives the recording's
`state`, `device`, `speech_s`, and `message` or the new sample's `seed` once it ends, with
`available` true; for a request from another device, or off Windows, it gives only `available`
false. `POST /api/record/cancel` ends it with no sample. One recording runs at a time. Only a request
from this PC, whose client address is the address it connected to, may start or cancel one.

`POST /api/narrate` queues a book unless a narration job for it is queued, and starts the queue.

`GET /api/speakers/<book>` is the Speakers page's data (see `casting.view`), `/review` its
unattributed lines, `/names/<name>` the lines proposed under a name that no character has, and
`/chapters/<chapter id>` a chapter's paragraphs. Its `making` is the characters
that a queued job makes samples for. `POST /api/speakers/<book>/` `find` turns speakers on and queues
a speakers job, running `setup --llm` first when `confirm` is true and it is pending; it queues one
also when no chapter waits but the names are not grouped (see `grouping`). `voices` queues
a voices job for every character with neither a voice nor samples, or only those of `characters`, a list of
cast IDs, which runs at once as a design job does. It first makes a character of each of `names`, a list,
that is not a label (`cast.is_label`), not a name a group asks about and not a character's name. `off` turns speakers off; `remove` takes a `character` or a `name` out of the cast; `character` and `name` add a character and another name for one;
`voice` gives a character a voice; `assign` says who speaks a `quotation`, every
unattributed line of a `chapter`, or every line listed under a `name`; `narrator` marks the narrator from a paragraph;
`group` answers the page's groups (`casting.view`): with `answer` "yes" it makes the group's `main`
a character when it is not one, then adds each of `names` to it as another name, or for a label
assigns it the lines proposed under the label; with "no" it records each refusal in `cast.json`. `off`, `voice` and `remove`
only count what they would generate again when `preview` is true, and otherwise need `confirm` set to
that number. All three are refused while the book is being narrated, and `remove` of a character
while a queued job makes samples for it. The others answer with `again`, the
number of parts to be generated again. `reassign` is Listen's `assign` of one `quotation`: it also
queues the quotation's chapter, as `/api/flag` does, when a sentence of the chapter is then shown as
flagged or the chapter's file or manifest entry is behind, and answers `{"flagged", "job"}`.
`GET /api/voice/<book>?character=<id>` is the Voice page's data for a character, and
`/api/voice/<book>/voices/<voice hash>.wav` a character voice's clip. `POST /api/voice/design` takes
the same `character` to make samples for it. Its `description` may be empty, for the narrator or a
character: the job then has Gemma describe the voice from the book before it makes the samples. That
is refused while the language model is not installed. A Voice page lists only its speaker's samples
and design jobs, and `description`, Gemma's description of its speaker's voice, or None.

`POST /api/books-folder` writes the `books` setting for the next start; the running server keeps its
folder. `/api/status` gives both, as `books_folder` and `saved_books_folder`.

`POST /api/quit` pauses the queue and stops the server once the running worker has exited.
`/api/status` has `quitting` true in between.

`serve` asks once, as it starts, whether the card can narrate and run Gemma (see
`runtime.serve_refusals`), and `/api/status` gives the answers as `narration` and `gemma`, each
`{"able", "reason"}`. When the card cannot run Gemma, `find` and `voices` under
`/api/speakers/<book>/`, and `/api/voice/design` with an empty description, are 409 with the reason
and change nothing, and the queue's jobs that need Gemma are neither listed nor run (see
`jobs.Queue`). When it cannot narrate, each request
that queues GPU work or runs setup is 409 with the reason and changes nothing: `/api/start`,
`/api/narrate`, `/api/queue`, `/api/flag`, `/api/voice/design`, `/api/setup`, and `find` and
`voices` under `/api/speakers/<book>/`. `reassign` then queues nothing, and `queue.json` is neither
read nor written.

`POST /api/setup` runs `booknar setup` on the folder holding the settings file (see `runtime`), and
`POST /api/setup/stop` kills it, or the `setup --llm` run. It is refused while the queue is started or
a job runs, and the queue cannot be started while it runs. `setup --llm` follows the same rule only
while one of narration's steps is pending. `/api/status` gives the first one's state as `setup`;
`needed` there is false while the settings name both models in folders setup did not install.
"""

import http.server
import io
import ipaddress
import json
import os
import re
import shutil
import socket
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid

from booknar import (cast, casting, copying, design, encode, export, grouping, gutenberg, home, jobs, library, listen,
                     moving, narration, narrator, perpc, record, recording, runner, runtime, speakers, upload)
from booknar.settings import Settings, SettingsError

WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml"}
MAX_BODY = 64 * 1024
STREAMED = ("/api/books", "/api/voice/sample")  # requests whose body is a file, read in pieces
LOOPBACK_NAMES = {"localhost", "127.0.0.1", "[::1]"}
NEEDS_CARD = ("/api/start", "/api/narrate", "/api/queue", "/api/flag", "/api/voice/design", "/api/setup")
JOB = re.compile(r"^/api/queue/(\d+)(/move)?$")
BOOK = re.compile(r"^/api/books/([A-Za-z0-9][A-Za-z0-9._-]*)(/copy)?$")
LISTEN = re.compile(r"^/api/listen/([A-Za-z0-9][A-Za-z0-9._-]*)(?:/(c\d+)|/audio/(\d{3,}\.opus)|/mp3/(\d{3,})\.mp3)?$")
VOICE = re.compile(r"^/api/voice/([A-Za-z0-9][A-Za-z0-9._-]*)"
                   r"(?:/(narrator)\.wav|/candidates/(\d{1,9})\.wav|/(lines)|/voices/([0-9a-f]{64})\.wav)?$")
SPEAKERS = re.compile(r"^/api/speakers/([A-Za-z0-9][A-Za-z0-9._-]*)"
                      r"(?:/(review)|/chapters/(c\d+)|/names/([^/]+)|/(find|off|remove|character|name|voices?|assign|reassign|narrator|group))?$")
RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")
AUDIO = "audio/ogg"
WAV = "audio/wav"
REDO_BATCH = 1
LOCK = perpc.LOCK
QUIT_REPLY_S = 0.5  # for the reply to `/api/quit` to be sent before the process ends
FIND_RETRY_S = 5  # between tries to turn on the speakers of a book that is being narrated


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


def fully_qualified(path):
    """Whether `path` names the same place whatever the current folder and drive are."""
    return os.path.isabs(path) and (os.name != "nt" or bool(os.path.splitdrive(path)[0]))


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


def added(folder, b):
    """The reply for the book `b` just added in `folder`."""
    chapters = [{"number": n, "id": c["id"], "title": c["title"], "front_matter": c["front_matter"],
                 "words": c["words"]} for n, c in enumerate(b["chapters"])]
    return {"book": folder, "title": b["title"], "author": b["author"],
            "words": sum(c["words"] for c in chapters), "chapters": chapters}


def mp3_name(book, number, title):
    """The file name of the MP3 of chapter `number`, titled `title`, in the book folder `book`."""
    words = upload.plain_name(title)
    return f"{book}-{number:03d}{'-' + words if words else ''}.mp3"


class Api:
    """Answers requests: `handle(method, target, headers, body)` returns
    `(status, content type, bytes, extra headers)`."""

    def __init__(self, run, *, loopback=True, files=None, config=None, stop_server=None, setup=None,
                 llm_setup=None, fetch=gutenberg.fetch, encoder=None, decoder=None, recorder=None, card=None,
                 gemma=None, state=None, pc=""):
        """`config` is the `Settings` that `/api/books-folder` writes, `stop_server` what `/api/quit`
        calls, and `setup` the `runtime.SetupJob` of `/api/setup`; without one there is no such
        request. `llm_setup` is the `SetupJob` of `setup --llm`; without one, finding speakers never
        runs it. `fetch` is how `gutenberg` reads a URL. `encoder(source, output, tags, duration_s)` makes
        a chapter's MP3; by default `export.encode_mp3` with the `ffmpeg` setting. `decoder(path,
        start_s, name)` decodes a sound file as `recording.decode` does, with the `ffmpeg` setting.
        `recorder` is the `record.Recorder` of `/api/record`; by default one that records the default
        output device on Windows. `card` is the `{"able", "reason"}` of the card check, which
        `/api/status` gives as `narration`, and `gemma` the same for running Gemma, given as `gemma`;
        without one the card counts as able. `state` is the folder of the Gutenberg catalog, by default
        the books folder, and `pc` the ID in the names of the staging folders."""
        self.encoder = encoder or self.encode_mp3
        self.decoder = decoder or self.decode
        self.recorder = recorder or record.Recorder(open_loopback, self.resample, self.make_recorded,
                                                    supported=sys.platform == "win32")
        self.config = config
        self.state = state or run.queue.root
        self.pc = pc
        self.card = card
        self.refusal = card["reason"] if card else None
        self.gemma = gemma
        self.gemma_refusal = gemma["reason"] if gemma else None
        self.setup = setup
        self.llm_setup = llm_setup
        self._awaiting = set()  # the books whose speakers are to be found when `llm_setup` finishes
        self.stop_server = stop_server
        self._quit = None  # the thread that waits to stop the server
        self.runner = run
        self.queue = run.queue
        self.library = library.Library(self.queue.root)
        self.gutenberg = gutenberg.Finder(self.queue.root, self.state, self.pc, fetch=fetch)
        self.loopback = loopback
        self.files = static_files() if files is None else files
        self._narrators = threading.Lock()  # one change of a narrator or narrate request at a time

    def handle(self, method, target, headers, body=b"", local=False):
        """`local`: the request comes from this PC (see `same_address`)."""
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
        if method == "GET" and path == "/api/gutenberg":
            return self.find(urllib.parse.parse_qs(target.partition("?")[2]))
        if method == "GET" and path == "/api/record":
            available = local and self.recorder.supported
            return js(200, dict(self.recorder.status(), available=True) if available else {"available": False})
        if method == "GET":
            try:
                return self.get(path, headers, urllib.parse.parse_qs(target.partition("?")[2]))
            except (listen.ListenError, cast.Unknown) as e:
                return text(404, str(e))
            except (cast.CastError, narration.NarrationError, OSError) as e:
                return text(400, str(e))
        origin = headers.get("Origin")
        if origin is not None and \
                urllib.parse.urlsplit(origin).netloc.lower() != (headers.get("Host") or "").strip().lower():
            return text(403, "cross-origin request refused")
        sent = (headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if method == "POST" and path in STREAMED:
            # Neither accepted type can be sent cross-origin without a preflight, which gets no answer.
            if sent != "application/octet-stream":
                return text(415, "send application/octet-stream")
            query = urllib.parse.parse_qs(target.partition("?")[2])
            if path == "/api/books":
                return self.add_book(query, headers, body)
            return self.add_sample(query, headers, body)
        if sent != "application/json":
            return text(415, "send application/json")
        try:
            data = json.loads(body or b"{}")
        except ValueError:
            return text(400, "the body is not JSON")
        if not isinstance(data, dict):
            return text(400, "the body must be a JSON object")
        if method == "POST" and path in ("/api/record", "/api/record/cancel"):
            return self.record(path, data, local)
        try:
            return self.change(method, path, data)
        except (jobs.NotFound, cast.Unknown) as e:
            return text(404, str(e))
        except (runner.Busy, runtime.SetupError, narration.Held, narration.Refused) as e:
            return text(409, str(e))
        except jobs.QueueError as e:
            return text(400, str(e))
        except (cast.CastError, design.DesignError, narration.NarrationError, narrator.NarratorError, SettingsError,
                OSError) as e:
            return text(400, str(e))

    def add_book(self, query, headers, body):
        """Imports the uploaded file. `body` is its bytes or a stream of them, read only after the
        `Content-Length` header is accepted."""
        length = (headers.get("Content-Length") or "").strip()
        refused = refuse_length(length)
        if refused:
            return refused
        name = query.get("name", [""])[0]
        most = upload.most_bytes(name)
        if int(length) > most:
            return text(413, f"a book file may be at most {most // (1024 * 1024)} MB")
        given = {key: query.get(key, [None])[0] for key in ("title", "author", "source", "folder")}
        try:
            folder, b = upload.add(self.queue.root, io.BytesIO(body) if isinstance(body, bytes) else body,
                                   int(length), name, **given, pc=self.pc)
        except (ValueError, OSError) as e:
            return text(400, str(e))
        return js(201, added(folder, b))

    def decode(self, path, start_s, name):
        ffmpeg = self.config.ffmpeg if self.config is not None else "ffmpeg"
        return recording.decode(path, start_s, name=name, ffmpeg=ffmpeg)

    def add_sample(self, query, headers, body):
        """Makes a sample from the uploaded sound file. `body` is its bytes or a stream of them, read
        only after the request is accepted."""
        length = (headers.get("Content-Length") or "").strip()
        refused = refuse_length(length)
        if refused:
            return refused
        name = upload.file_name(query.get("name", [""])[0])
        extension = os.path.splitext(name)[1].lower()
        if extension not in recording.EXTENSIONS:
            return text(400, f"a sample is made from a {', '.join(recording.EXTENSIONS)} file")
        book_name = query.get("book", [""])[0]
        folder = self.book_folder(book_name)
        if folder is None:
            return text(404, f"no book {book_name}")
        why = home.refusal(folder)
        if why:
            return text(409, why)
        key = os.path.basename(folder)
        try:
            with self.runner.changing(key):
                pass  # refused before the file is read
        except runner.Busy as e:
            return text(409, str(e))
        character = query.get("character", [None])[0]
        if character is not None:
            stored = cast.read(folder)
            if stored is None or cast.character(stored, character) is None:
                return text(404, f"the cast has no character {character!r}")
        try:
            start_s = recording.check_start(float(query.get("start", ["0"])[0]))
        except ValueError:
            return text(400, "the start time must be from 0:00 to 100 hours")
        if int(length) > recording.MAX_BYTES:
            return text(413, f"a sound file may be at most {recording.MAX_BYTES // (1024 * 1024)} MB")
        staging = upload.staging(self.queue.root, self.pc)
        try:
            path = os.path.join(staging, "sound" + extension)
            upload.receive(io.BytesIO(body) if isinstance(body, bytes) else body, int(length), path)
            clip = recording.sample(self.decoder(path, start_s, name), start_s)
        except (ValueError, OSError) as e:
            return text(400, str(e))
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        try:
            with self.runner.changing(key):
                record = self.queue.add_sample(book_name, lambda seed: design.add_recording(
                    folder, seed, clip, recording.SAMPLE_RATE, file=name, start_s=start_s, character=character))
        except runner.Busy as e:
            return text(409, str(e))
        except (ValueError, OSError) as e:
            return text(400, str(e))
        return js(201, record)

    def resample(self, samples, rate):
        ffmpeg = self.config.ffmpeg if self.config is not None else "ffmpeg"
        return recording.resample(samples, rate, ffmpeg=ffmpeg)

    def make_recorded(self, name, character, pcm):
        """Makes a sample of the book `name` from a recording; returns its record."""
        folder = self.book_folder(name)
        if folder is None:
            raise design.DesignError(f"no book {name}")
        narration.check(folder)
        with self.runner.changing(os.path.basename(folder)):
            return self.queue.add_sample(name, lambda seed: design.add_recorded(
                folder, seed, pcm, recording.SAMPLE_RATE, character=character))

    def record(self, path, data, local):
        """Starts or cancels a recording from Windows. Refused unless the request comes from this PC."""
        if not local:
            return text(403, "a voice can be recorded only on the PC that runs book-nar")
        if not self.recorder.supported:
            return text(400, "a voice can be recorded only on Windows")
        if path == "/api/record/cancel":
            return js(200, self.recorder.cancel())
        name, character = data.get("book"), data.get("character")
        folder = self.book_folder(name)
        if folder is None:
            return text(404, f"no book {name}")
        why = home.refusal(folder)
        if why:
            return text(409, why)
        if character is not None:
            stored = cast.read(folder)
            if stored is None or cast.character(stored, character) is None:
                return text(404, f"the cast has no character {character!r}")
        try:
            with self.runner.changing(os.path.basename(folder)):
                return js(202, self.recorder.start(name, character))
        except (record.Busy, runner.Busy) as e:
            return text(409, str(e))

    def find(self, query):
        """Searches the Gutenberg catalog."""
        try:
            return js(200, self.gutenberg.search(query.get("q", [""])[0], query.get("language", ["en"])[0],
                                                 query.get("sort", ["title"])[0]))
        except (ValueError, OSError) as e:
            return text(400, str(e))

    def add_gutenberg(self, number):
        try:
            folder, b = self.gutenberg.add(number)
        except (ValueError, OSError) as e:
            return text(400, str(e))
        return js(201, added(folder, b))

    def book_folder(self, name):
        """The folder of the book `name` directly inside the books folder, or None."""
        if not isinstance(name, str) or not LISTEN.match(f"/api/listen/{name}"):
            return None
        real = os.path.realpath(os.path.join(self.queue.root, name))
        if os.path.dirname(real) != self.queue.root or not os.path.isfile(os.path.join(real, "book.json")):
            return None
        return real

    def get(self, path, headers, query=None):
        m = VOICE.match(path)
        if m:
            return self.voice(m, headers, query or {})
        m = SPEAKERS.match(path)
        if m and not m.group(5):
            return self.speakers(m)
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
            if m.group(4):
                return self.mp3(m.group(1), folder, int(m.group(4)))
            if m.group(2):
                return js(200, listen.chapter(folder, m.group(2)))
            return js(200, dict(listen.contents(folder), book=m.group(1), recording=self.recording(m.group(1)),
                                play_only=home.play_only(folder)))
        if path == "/api/status":
            return js(200, self.status())
        if path == "/api/queue":
            return js(200, self.runner.queue_view())
        if path == "/api/library":
            return js(200, self.library.view(self.runner.queue_view()))
        if path == "/api/books":
            return js(200, {"books": self.queue.books()})
        return text(404, "not found")

    def encode_mp3(self, source, output, tags, duration_s):
        ffmpeg = self.config.ffmpeg if self.config is not None else "ffmpeg"
        export.encode_mp3(source, output, tags, duration_s, lambda args: encode.run_ffmpeg(args, ffmpeg))

    def mp3(self, name, folder, number):
        """The complete chapter `number` of the book as an MP3 attachment."""
        book = listen.contents(folder)
        entry = book["chapters"][number] if number < len(book["chapters"]) else None
        if entry is None or not entry["complete"]:
            return text(404, f"chapter {number} is not complete")
        with tempfile.TemporaryDirectory(prefix="booknar-mp3-") as tmp:
            output = os.path.join(tmp, "chapter.mp3")
            try:
                self.encoder(os.path.join(folder, entry["file"]), output, export.tags(book, entry),
                             entry["duration_s"])
                with open(output, "rb") as f:
                    data = f.read()
            except (export.ExportError, OSError) as e:
                return text(500, str(e))
        disposition = f'attachment; filename="{mp3_name(name, number, entry["title"])}"'
        return 200, "audio/mpeg", data, {"Content-Disposition": disposition}

    def status(self):
        """The runner's status, with the books folder in use and the one the settings file names,
        which is None when the file cannot be read."""
        status = self.runner.status()
        if self.card is not None:
            status = dict(status, narration=self.card)
        if self.gemma is not None:
            status = dict(status, gemma=self.gemma)
        if self.setup is not None:
            status = dict(status, setup=self.setup.status())
        if self.config is None:
            return status
        try:
            saved = self.config.stored("books")
            if os.path.normcase(os.path.realpath(saved)) == os.path.normcase(self.queue.root):
                saved = self.queue.root
        except (SettingsError, OSError, ValueError):
            saved = None
        return dict(status, books_folder=self.queue.root, saved_books_folder=saved)

    def save_books_folder(self, folder):
        """Creates `folder` and writes it to the settings as `books`. A refused request leaves the
        settings file as it is."""
        folder = folder.strip().strip('"').strip() if isinstance(folder, str) else ""
        if any(c < " " or "\ud800" <= c <= "\udfff" for c in folder) or not fully_qualified(folder):
            raise jobs.QueueError("give the folder's full path, such as C:\\Books")
        if not self.loopback and folder.replace("/", "\\").startswith("\\\\"):
            # A page with no login must not make this machine sign in to a share a visitor names.
            raise jobs.QueueError("a network folder can be set only from this machine; "
                                  "edit \"books\" in the settings file")
        if self.runner.queue_view()["active"] is not None:
            raise runner.Busy("a job is running; pause or stop it before changing the books folder")
        if self.queue.running:
            raise runner.Busy("the queue is started; pause it before changing the books folder")
        folder = os.path.normpath(folder)
        if os.path.exists(folder) and not os.path.isdir(folder):
            raise jobs.QueueError(f"{folder}: is a file, not a folder")
        os.makedirs(folder, exist_ok=True)
        if os.path.normcase(os.path.realpath(folder)) != os.path.normcase(self.queue.root):
            who = perpc.old_server(folder, self.state)
            if who:
                raise runner.Busy(f"{folder} is being served by {who}")
        # Fails now if `serve` could not write there.
        probe = os.path.join(folder, f".booknar-write-{uuid.uuid4().hex}")
        with open(probe, "xb"):
            pass
        os.remove(probe)
        self.config.save("books", folder)
        return js(200, self.status())

    def recording(self, name):
        """The ID of the chapter in the latest batch of the active job, when that job narrates the book
        `name`; else None."""
        active = self.runner.queue_view()["active"]
        if active is None:
            return None
        status = self.runner.status()
        job, progress = status.get("job"), status.get("progress")
        if not job or not progress or job["id"] != active or jobs.kind(job) != jobs.NARRATE or job["book"] != name:
            return None
        return progress.get("chapter")

    def quit(self):
        """Pauses the runner and stops the server, in a thread, once the worker has exited."""
        with self._narrators:
            if self._quit is None:
                self.runner.quit()

                def finish():
                    self.runner.wait()
                    time.sleep(QUIT_REPLY_S)
                    self.stop_server()

                self._quit = threading.Thread(target=finish, name="quit", daemon=True)
                self._quit.start()
        return js(202, self.status())

    def refuse_without_card(self):
        """Raises `runner.Busy` with the reason when the card cannot narrate."""
        if self.refusal is not None:
            raise runner.Busy(self.refusal)

    def refuse_without_gemma(self):
        """Raises `runner.Busy` with the reason when the card cannot run Gemma."""
        if self.gemma_refusal is not None:
            raise runner.Busy(self.gemma_refusal)

    def refuse_during_setup(self):
        if any(s is not None and s.running and s.writes_narration for s in (self.setup, self.llm_setup)):
            raise runner.Busy("narration is being set up; wait for it to finish or stop it")

    def start_setup(self):
        """Starts the setup run, refused while the queue is started or a job runs."""
        with self._narrators:
            if self.runner.queue_view()["active"] is not None or self.queue.running:
                raise runner.Busy("the queue is started; pause it before setting up narration")
            if self.llm_setup is not None and self.llm_setup.running:
                raise runner.Busy("speaker attribution is being set up; wait for it to finish or stop it")
            self.setup.start()
        return js(202, self.status())

    def change(self, method, path, data):
        """Answers a request that changes something. One for a book is refused while `home.refusal` gives
        a reason or the book is being copied."""
        if method == "POST" and path in NEEDS_CARD:
            self.refuse_without_card()
        m = SPEAKERS.match(path)
        folder = self.book_folder(m.group(1) if m else data.get("book")) if method == "POST" else None
        if folder is None:
            return self.apply(method, path, data)
        with self.runner.changing(os.path.basename(folder)):
            narration.check(folder)
            return self.apply(method, path, data)

    def apply(self, method, path, data):
        if method == "POST" and path == "/api/quit" and self.stop_server is not None:
            return self.quit()
        if method == "POST" and path == "/api/setup" and self.setup is not None:
            return self.start_setup()
        if method == "POST" and path == "/api/setup/stop" and self.setup is not None:
            self.setup.stop()
            if self.llm_setup is not None:
                self.llm_setup.stop()
            return js(200, self.status())
        m = SPEAKERS.match(path)
        if m and m.group(5) and method == "POST":
            return self.speakers_change(m.group(1), m.group(5), data)
        if method == "POST" and path in ("/api/start", "/api/narrate", "/api/voice/design"):
            self.refuse_during_setup()
        if method == "POST" and path == "/api/gutenberg/add":
            return self.add_gutenberg(data.get("number"))
        if method == "POST" and path == "/api/books-folder" and self.config is not None:
            return self.save_books_folder(data.get("folder"))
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
            job = self.queue.add(data.get("book"), data.get("chapters"), data.get("batch"))
            return js(201, job)
        if method == "POST" and path == "/api/flag":
            return self.flag(data.get("book"), data.get("sentence"))
        if method == "POST" and path == "/api/voice/design":
            folder = self.book_folder(data.get("book"))
            if folder is None:
                raise jobs.NotFound(f"no book {data.get('book')}")
            character = data.get("character")
            if character is not None:
                stored = cast.read(folder)
                if stored is None or cast.character(stored, character) is None:
                    raise cast.Unknown(f"the cast has no character {character!r}")
            description = data.get("description")
            if description is None or isinstance(description, str) and not description.strip():
                self.refuse_without_gemma()
                self.refuse_without_llm("Gemma is not installed to describe the voice; type a description, or")
            job = self.runner.add_design(data.get("book"), description, data.get("ref_text"),
                                         data.get("language"), data.get("count", 3), character)
            return js(201, job)
        if method == "POST" and path == "/api/voice/choose":
            return self.choose(data.get("book"), data.get("seed"), data.get("confirm"))
        if method == "POST" and path == "/api/voice/reuse":
            return self.reuse(data.get("book"), data.get("from"), data.get("confirm"))
        if method == "POST" and path == "/api/narrate":
            return self.narrate(data.get("book"), data.get("chapters"))
        m = BOOK.match(path)
        if m and method == "DELETE" and not m.group(2):
            return self.delete_book(m.group(1))
        if m and method == "POST" and m.group(2):
            return self.copy_book(m.group(1), data.get("title"))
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
        job, queued = self.queue_chapter(name, number)
        return js(201 if queued else 200, {"sentence": sentence, "job": job, "queued": queued})

    def queue_chapter(self, name, number):
        """`(job, queued)`: a job that is not running and narrates chapter `number` of the book alone,
        added when there is none."""
        view = self.runner.queue_view()
        for job in view["jobs"]:
            if jobs.kind(job) == jobs.NARRATE and job["book"] == name and job["chapters"] == str(number) \
                    and job["id"] != view["active"]:
                return job, False
        return self.queue.add(name, str(number), REDO_BATCH), True

    def reassign(self, name, folder, quotation, character):
        """Assigns the quotation and queues its chapter when a sentence of it is then shown as
        flagged, or the chapter's file or manifest entry is behind. Without a card that can narrate
        it queues nothing."""
        cast.assign_line(folder, quotation, character)
        chapter_id = quotation.split(".")[0]
        number = next(n for n, c in enumerate(narration.load_book(folder)["chapters"]) if c["id"] == chapter_id)
        waiting = listen.flagged(folder, chapter_id)
        wanted = self.refusal is None and (waiting or listen.behind(folder, chapter_id))
        job = self.queue_chapter(name, number)[0] if wanted else None
        return js(200, {"flagged": waiting, "job": job})

    def delete_book(self, name):
        """Deletes the book `name` and removes its jobs from the queue. Refused, leaving both as they
        were, for a book of another PC and while one of its jobs runs or another process narrates it."""
        with self._narrators:
            folder = self.book_folder(name)
            if folder is None:
                raise jobs.NotFound(f"no book {name}")
            why = home.elsewhere(folder)
            if why:
                raise narration.Refused(why)
            name = os.path.basename(folder)
            with self.runner.changing(name):
                held = narration.holder(folder) or speakers.holder(folder)
                if held:
                    raise runner.Busy(held)
                trash = self.runner.remove_book(name, lambda: self.library.discard(name))
        library.empty(trash)
        return js(200, self.library.view(self.runner.queue_view()))

    def copy_book(self, name, title):
        """Copies the book `name` under `title`. Holds no lock that the requests for other books take."""
        folder = self.book_folder(name)
        if folder is None:
            raise jobs.NotFound(f"no book {name}")
        title = copying.check_title(title)
        name = os.path.basename(folder)
        narration.check(folder)
        recorded = self.recorder.status()
        if recorded["state"] == record.RECORDING and self.book_folder(recorded["book"]) == folder:
            raise runner.Busy("a voice is being recorded for the book; cancel it or wait for it to end")
        with self.runner.copying(name) as stopped:
            held = narration.holder(folder) or speakers.holder(folder)
            if held:
                raise runner.Busy(held)
            try:
                made = copying.copy(self.queue.root, folder, title, pc=self.pc, stopped=stopped)
            except moving.Stopped:
                raise runner.Busy(f"book-nar is quitting; {name} was not copied") from None
            except OSError as e:
                raise OSError(f"{name} was not copied: {e.strerror or e}") from None
        return js(201, {"book": made, "title": title})

    def speakers_install(self):
        """`llm_setup`, or None while `speakers_setup` names the install to use."""
        if self.config is not None and self.config.for_speakers() is not self.config:
            return None
        return self.llm_setup

    def speakers(self, m):
        """The Speakers page's data for a book, its unattributed lines, or a chapter's paragraphs."""
        name = m.group(1)
        folder = self.book_folder(name)
        if folder is None:
            return text(404, f"no book {name}")
        if m.group(2):
            return js(200, casting.review(folder))
        if m.group(3):
            return js(200, {"paragraphs": casting.paragraphs(folder, m.group(3))})
        if m.group(4):
            return js(200, casting.name_review(folder, urllib.parse.unquote(m.group(4))))
        view = self.runner.queue_view()
        queued = [j for j in view["jobs"] if jobs.kind(j) == jobs.SPEAKERS and j["book"] == name]
        setup, llm = None, self.speakers_install()
        if llm is not None:
            setup = dict(llm.status(), running=llm.running, narration=llm.narration_pending())
            if not setup["running"] and setup["state"] in ("failed", "stopped"):
                self._awaiting.clear()
        b = narration.load_book(folder)
        return js(200, dict(casting.view(folder), book=name, title=b["title"], author=b["author"],
                            jobs=queued, active=view["active"], queue_running=view["running"], setup=setup,
                            awaiting=name in self._awaiting, play_only=home.play_only(folder),
                            making=sorted({c for j in view["jobs"] if j["book"] == name
                                           for c in jobs.sampled(j) if c is not None})))

    def speakers_change(self, name, action, data):
        if action in ("find", "voices"):
            self.refuse_without_card()
            self.refuse_without_gemma()
        if action == "find":
            return self.find_speakers(name, data.get("confirm"))
        if action == "voices":
            return self.make_voices(name, data)
        with self._narrators:
            if action == "off":
                return self.turn_off(name, data)
            if action == "voice":
                return self.give_voice(name, data)
            if action == "remove":
                return self.remove_speaker(name, data)
            return self.recast(name, action, data)

    def recast(self, name, action, data):
        """Adds a character or a name, assigns lines or marks a narrator, none of which holds the
        narration lock. Answers with `again`, the number of parts to be generated again."""
        folder = self.book_folder(name)
        if folder is None:
            raise jobs.NotFound(f"no book {name}")
        if action == "reassign":
            return self.reassign(os.path.basename(folder), folder, data.get("quotation"), data.get("character"))
        before = casting.resolver(folder)
        before.assigned()
        chapters = None  # the chapters the change can touch; None for all of them
        reply = {}
        if action == "character":
            reply["character"] = cast.add_character(folder, data.get("name"))
        elif action == "name":
            cast.add_name(folder, data.get("character"), data.get("name"))
        elif action == "group":
            chapters = self.answer_group(folder, before, data, reply)
        elif action == "assign":
            if isinstance(data.get("name"), str):
                lines = [line for c in narration.load_book(folder)["chapters"]
                         for line in casting.proposed_under(before, c, data["name"])]
            elif data.get("chapter") is None:
                lines = [data.get("quotation")]
            else:
                lines = casting.unattributed(before, casting.chapter(folder, data["chapter"]))
            cast.assign_lines(folder, lines, data.get("character"))
            chapters = {line.split(".")[0] for line in lines}
            reply["assigned"] = len(lines)
        else:
            cast.mark_narrator(folder, data.get("paragraph"), data.get("character"))
            chapters = {data["paragraph"].split(".")[0]}
        again = casting.generated_again(folder, before, casting.resolver(folder), chapters)[0]
        return js(200, dict(reply, again=again))

    @staticmethod
    def answer_group(folder, before, data, reply):
        """`recast`'s `group`. Returns the chapters it can touch, None for all of them."""
        main, names, answer = data.get("main"), data.get("names"), data.get("answer")
        if not isinstance(main, str) or not isinstance(names, list) or not names \
                or not all(isinstance(n, str) for n in names) or answer not in ("yes", "no"):
            raise jobs.QueueError("group takes a main name, a list of names and an answer, yes or no")
        group = next((g for g in casting.view(folder)["groups"] if cast.name_key(g["main"]) == cast.name_key(main)),
                     None)
        asked = {cast.name_key(n["name"]): n for n in group["names"]} if group else {}
        for n in names:
            if cast.name_key(n) not in asked:
                raise cast.Unknown(f"{n!r} is not proposed as another name of {main!r}")
        names = list({cast.name_key(n): n for n in names}.values())
        if answer == "no":
            cast.refuse(folder, group["main"], names)
            return set()
        character = group["character"] or cast.add_character(folder, group["main"])
        reply["character"] = character
        lines = []
        chapters = set()
        for n in names:
            if asked[cast.name_key(n)]["label"]:
                lines += [line for c in narration.load_book(folder)["chapters"]
                          for line in casting.proposed_under(before, c, n)]
            else:
                cast.add_name(folder, character, n)
                chapters = None
        cast.assign_lines(folder, lines, character)
        if chapters is not None:
            chapters.update(line.split(".")[0] for line in lines)
        return chapters

    def find_speakers(self, name, confirm):
        """Turns the book's speakers on and queues a speakers job. While `setup --llm` is pending it
        first runs that, once `confirm` is true, and does both when it finishes."""
        with self._narrators:
            if self.book_folder(name) is None:
                raise jobs.NotFound(f"no book {name}")
            llm = self.speakers_install()
            if llm is None or not (llm.running or llm.status()["needed"]):
                return js(201, {"setup": False, "job": self.queue_speakers(name)})
            if not llm.running:
                if confirm is not True:
                    raise runner.Busy("speaker attribution is not set up; confirm to download it")
                if self.setup is not None and self.setup.running:
                    raise runner.Busy("narration is being set up; wait for it to finish or stop it")
                if llm.narration_pending() and (self.queue.running or self.runner.queue_view()["active"] is not None):
                    raise runner.Busy("the queue is started; pause it before this setup, which also sets up "
                                      "narration")
                self._awaiting = {name}
                llm.start(then=self.find_after_setup)
            else:
                self._awaiting.add(name)
        return js(202, {"setup": True, "job": None})

    def make_voices(self, name, data):
        """Makes a character of each of the `names` of `data` that the module docstring allows, then
        queues a voices job for the book, for the `characters` of `data` and those, when it has
        `characters`. Refused while the language model is not installed."""
        characters, names = data.get("characters"), data.get("names")
        if characters is not None and not (isinstance(characters, list)
                                           and all(isinstance(c, str) for c in characters)):
            raise jobs.QueueError("characters is a list of cast IDs")
        if names is not None and not (isinstance(names, list) and all(isinstance(n, str) for n in names)):
            raise jobs.QueueError("names is a list of names")
        folder = self.book_folder(name)
        if folder is None:
            raise jobs.NotFound(f"no book {name}")
        self.refuse_during_setup()
        self.refuse_without_llm("the speaker model is not installed;")
        if names:
            with self._narrators:
                waiting = casting.waiting_names(folder)
                made = [cast.add_character(folder, n) for n in dict.fromkeys(n for n in names if n.strip())
                        if not cast.is_label(n) and cast.name_key(n) not in waiting
                        and cast.by_name(cast.read(folder), n) is None]
            if characters is not None:
                characters = characters + made
        return js(201, {"job": self.runner.add_voices(name, characters)})

    def refuse_without_llm(self, reason):
        """Raises `runner.Busy` with `reason` and how to install the language model while it is not
        installed."""
        llm = self.speakers_install()
        if llm is not None and (llm.running or llm.status()["needed"]):
            raise runner.Busy(f"{reason} run `python -m booknar setup --data <folder> --llm`")

    def queue_speakers(self, name):
        """Turns the book's speakers on and queues a speakers job for it, returning the job, or None
        when no chapter waits for one and the names need no grouping."""
        folder = self.book_folder(name)
        if not cast.is_on(cast.read(folder)):
            cast.set_speakers(folder, True)
        b = narration.load_book(folder)
        if all(cast.read_speakers(folder, c) is not None for c in narration.select(b)) \
                and not grouping.wanted(folder, b):
            return None
        return self.queue.add_speakers(name)

    def find_after_setup(self):
        """Does what `find_speakers` was asked to while `setup --llm` ran, waiting for any book that is
        being narrated."""
        while True:
            with self._narrators:
                for name in sorted(self._awaiting):
                    try:
                        folder = self.book_folder(name)
                        if folder is not None:
                            with self.runner.changing(os.path.basename(folder)):
                                self.queue_speakers(name)
                    except (narration.Held, runner.Busy):
                        continue
                    except (ValueError, OSError) as e:
                        sys.stderr.write(f"booknar serve: {name}: speakers were not queued: {e}\n")
                    self._awaiting.discard(name)
                if not self._awaiting:
                    return
            time.sleep(FIND_RETRY_S)

    def turn_off(self, name, data):
        """Turns the book's speakers off. When that would generate sentences again, `confirm` must be
        their number."""
        folder = self.idle_folder(name)
        count = casting.again_without_speakers(folder)
        if data.get("preview") is not True:
            if count and data.get("confirm") != count:
                raise runner.Busy(f"{count:,} sentences would be generated again whole; confirm to turn speakers off")
            cast.set_speakers(folder, False)
            self._awaiting.discard(name)
        return js(200, {"regenerate": count})

    def remove_speaker(self, name, data):
        """Removes `character` (an ID) or `name` from the cast. When that would generate parts again,
        `confirm` must be their number. Refused for a character a queued job makes samples for."""
        folder = self.idle_folder(name)
        character = data.get("character")
        count = 0
        if character is not None:
            if not isinstance(character, str):
                raise jobs.QueueError("character must be an ID")
            if any(character in jobs.sampled(j) for j in self.runner.queue_view()["jobs"] if j["book"] == name):
                raise runner.Busy("a queued job is making samples for this character; wait for it or remove it")
            count = casting.again_without_character(folder, character)
        if data.get("preview") is not True:
            if count and data.get("confirm") != count:
                raise runner.Busy(f"{count:,} narrated parts would be generated again; confirm to remove")
            cast.remove(folder, character, data.get("name") if character is None else None)
        return js(200, {"regenerate": count})

    def give_voice(self, name, data):
        """Gives `character` a voice from paragraph `from`: candidate `seed` of the book, or `voice` of
        the book `book`. When that would generate parts again, `confirm` must be their number."""
        folder = self.idle_folder(name)
        character, start = data.get("character"), data.get("from") or None
        if start is not None:
            cast.check_paragraph(folder, start)
        if data.get("book") is None:
            seed = data.get("seed")
            if isinstance(seed, bool) or not isinstance(seed, int):
                raise jobs.QueueError("seed must be a whole number")
            record = design.read(folder, seed)
            if record is None:
                raise jobs.NotFound(f"no candidate {seed}")
            wav = design.wav_path(folder, seed)
        else:
            other = self.book_folder(data["book"])
            if other is None:
                raise jobs.NotFound(f"no book {data['book']}")
            wav, record = casting.voice_clip(other, data.get("voice"))
        voice_hash = narrator.narrator_hash(record["wav_sha256"], record["ref_text"])
        count = casting.again_with_voice(folder, character, voice_hash, start)
        if data.get("preview") is not True:
            if count and data.get("confirm") != count:
                raise runner.Busy(f"{count:,} narrated parts would be generated again; confirm to change the voice")
            cast.give_voice(folder, character, wav, ref_text=record["ref_text"],
                            description=record.get("description"), seed=record.get("seed"),
                            model=record.get("model"), start=start)
        return js(200, {"voice": voice_hash, "regenerate": count})

    def offered_voices(self, name, books, current):
        """`{"book", "title", "voice", "character", "current"}` for each voice of each other book, by
        title; `current` holds the hashes the character has."""
        found = []
        for b in sorted(books, key=lambda b: (b["title"].casefold(), b["book"])):
            if b["book"] == name:
                continue
            try:
                offered = casting.offered_voices(os.path.join(self.queue.root, b["book"]))
            except (OSError, ValueError, KeyError):
                continue
            found += [{"book": b["book"], "title": b["title"], "voice": voice, "character": character,
                       "current": voice_hash in current} for voice, character, voice_hash in offered]
        return found

    def voice(self, m, headers, query):
        """The Voice page's data for a book or one of its characters, its sample lines, or one of its
        clips."""
        name = m.group(1)
        folder = self.book_folder(name)
        if folder is None:
            return text(404, f"no book {name}")
        if m.group(5):
            file = os.path.join(folder, cast.VOICES, f"{m.group(5)}.wav")
            if not os.path.isfile(file):
                return text(404, "not found")
            return ranged(file, WAV, headers.get("Range"))
        if m.group(2):
            record = design.current_narrator(folder)
            file = os.path.join(folder, narrator.FOLDER, narrator.WAV)
            if record is None or not os.path.isfile(file):
                return text(404, "the book has no narrator yet")
            return ranged(file, WAV, headers.get("Range"))
        if m.group(3):
            seed = int(m.group(3))
            if design.read(folder, seed) is None:
                return text(404, f"no candidate {seed}")
            return ranged(design.wav_path(folder, seed), WAV, headers.get("Range"))
        if m.group(4):
            return js(200, {"lines": design.sample_lines(folder)})
        view = self.runner.queue_view()
        character = query["character"][0] if query.get("character") else None
        queued = [j for j in view["jobs"]
                  if j["book"] == name and character in jobs.sampled(j)]
        books = self.library.view(view)["books"]
        entry = next((b for b in books if b["book"] == name), {"title": name, "author": ""})
        shown = {"book": name, "title": entry["title"], "author": entry["author"], "jobs": queued,
                 "active": view["active"], "play_only": home.play_only(folder)}
        if character is not None:
            data = casting.voice_view(folder, character)
            current = {v["voice"] for v in data["character"]["voices"]}
            return js(200, dict(data, **shown, reuse=self.offered_voices(name, books, current)))
        data = design.view(folder)
        return js(200, dict(data, **shown, reuse=self.reusable(folder, name, books, data["again"])))

    def reusable(self, folder, name, books, again):
        """`{"book", "title", "current", "regenerate"}` for each other book with a narrator, by title.
        `again` is how many sentences another narrator would generate again."""
        record = design.current_narrator(folder)
        current = record.get("narrator_hash") if record else None
        found = []
        for b in sorted(books, key=lambda b: (b["title"].casefold(), b["book"])):
            if b["book"] == name or not b["has_narrator"]:
                continue
            try:
                other = design.current_narrator(os.path.join(self.queue.root, b["book"]))
            except (OSError, ValueError):
                continue
            if other is None:
                continue
            same = current is not None and other.get("narrator_hash") == current
            found.append({"book": b["book"], "title": b["title"], "current": same,
                          "regenerate": 0 if same else again})
        return found

    def idle_folder(self, name):
        """The folder of the book `name`, refused while the book is being narrated."""
        folder = self.book_folder(name)
        if folder is None:
            raise jobs.NotFound(f"no book {name}")
        view = self.runner.queue_view()
        for job in view["jobs"]:
            if job["id"] == view["active"] and jobs.kind(job) == jobs.NARRATE and job["book"] == name:
                raise runner.Busy("the book is being narrated; pause or stop the job first")
        held = narration.holder(folder)
        if held:
            raise runner.Busy(held)
        return folder

    def choose(self, name, seed, confirm):
        """Makes candidate `seed` the book's narrator. When that would generate done sentences again,
        `confirm` must be their number."""
        with self._narrators:
            folder = self.idle_folder(name)
            if isinstance(seed, bool) or not isinstance(seed, int):
                raise jobs.QueueError("seed must be a whole number")
            try:
                count = design.regenerated(folder, seed)
            except design.DesignError as e:
                raise jobs.NotFound(str(e)) from None
            confirmed(count, confirm)
            try:
                record = design.choose(folder, seed)
            except narration.Held as e:
                raise runner.Busy(str(e)) from None
        return narrator_reply(record, count)

    def reuse(self, name, source, confirm):
        """Copies the narrator of the book `source` to the book `name`, confirmed as `choose` is."""
        with self._narrators:
            folder = self.idle_folder(name)
            other = self.book_folder(source)
            if other is None:
                raise jobs.NotFound(f"no book {source}")
            if other == folder:
                raise jobs.QueueError("choose another book's narrator")
            record, wav = narration.load_narrator(other)
            count = design.regenerated_by(folder, narrator.narrator_hash(record["wav_sha256"], record["ref_text"]))
            confirmed(count, confirm)
            try:
                with narration.holding(folder):
                    record = narrator.import_voice(folder, wav, ref_text=record["ref_text"],
                                                   description=record.get("description"),
                                                   seed=record.get("seed"), model=record.get("model"))
            except narration.Held as e:
                raise runner.Busy(str(e)) from None
        return narrator_reply(record, count)

    def narrate(self, name, chapters):
        """Queues the book's `chapters` unless a narration job for it is queued, then starts the queue."""
        if self.book_folder(name) is None:
            raise jobs.NotFound(f"no book {name}")
        with self._narrators:
            job = next((j for j in self.queue.jobs() if jobs.kind(j) == jobs.NARRATE and j["book"] == name), None)
            queued = job is None
            if queued:
                job = self.queue.add(name, chapters)
        self.runner.start()
        return js(201 if queued else 200, {"job": job, "queued": queued})


def open_loopback():
    from booknar import loopback  # Windows only
    return loopback.open_default()


def same_address(client, server):
    """Whether the client address `client` is the address `server` it connected to, which makes the
    request one from this PC."""
    def plain(address):
        ip = ipaddress.ip_address(address.split("%", 1)[0])
        return getattr(ip, "ipv4_mapped", None) or ip
    try:
        return plain(client) == plain(server)
    except ValueError:
        return False


def refuse_length(length):
    """The reply refusing a `Content-Length` of `length`, or None when it is a number."""
    if not length:
        return text(411, "send Content-Length")
    if not (length.isascii() and length.isdigit() and len(length) < 20):
        return text(400, "bad Content-Length")
    return None


def confirmed(count, confirm):
    """Refuses a change of narrator that generates `count` sentences again unless `confirm` is `count`."""
    if count and confirm != count:
        raise runner.Busy(f"{count:,} sentences narrated with the current voice would be generated again; "
                          f"confirm to switch")


def narrator_reply(record, count):
    return js(200, {"narrator": {k: record[k] for k in ("description", "ref_text", "seed", "model")},
                    "regenerate": count})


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
        if method == "POST" and self.path.split("?", 1)[0] in STREAMED:
            body = self.rfile  # `Api.add_book` and `Api.add_sample` check the length and read it in pieces
        elif not 0 <= length <= MAX_BODY:
            return self.reply(*text(400 if length < 0 else 413, "bad or oversized body"))
        else:
            body = self.rfile.read(length) if length else b""
        try:
            local = same_address(self.client_address[0], self.connection.getsockname()[0])
        except (AttributeError, OSError, IndexError, TypeError):
            local = False
        try:
            self.reply(*self.api.handle(method, self.path, self.headers, body, local=local))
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


class Server(http.server.ThreadingHTTPServer):
    """Refuses a port that another socket holds, and keeps any other socket off its own."""

    allow_reuse_address = False
    allow_reuse_port = False
    daemon_threads = True

    def server_bind(self):
        # Without this option, Windows lets a socket that sets SO_REUSEADDR bind a port already held.
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def serve(host, port, *, books, state, config=None, model=None, server_class=Server, runner_class=runner.Runner,
          card_check=None):
    """Serves the books folder `books` with this PC's state folder `state`; `config` and `model` are
    handed to the runner. The page writes the books folder to `config`'s
    file, the default one when `config` is None.
    `card_check()` gives `(narration, gemma)` as `runtime.serve_refusals`, the default, does."""
    config = config or Settings()
    os.makedirs(books, exist_ok=True)
    os.makedirs(state, exist_ok=True)
    shown = f"[{host}]" if ":" in host else host

    def refusal(who):
        return f"book-nar with the state folder {os.path.realpath(state)} is being served by {who}; nothing started"

    with home.using(state), narration.locked(os.path.join(state, LOCK), refusal):
        who = perpc.old_server(books, state)
        if who:
            raise narration.Held(f"{os.path.realpath(books)} is being served by {who}, an older book-nar; "
                                 f"stop it first; nothing started")
        pc = perpc.pc_id(state)
        upload.sweep(books, pc)
        library.sweep(books)
        try:
            server = server_class((host, port), Handler)
        except OSError as e:
            raise OSError(f"cannot listen on {shown}:{port}: {e.strerror or e}; nothing started") from None
        try:
            refusal, gemma = (card_check or runtime.serve_refusals)()
            if refusal is None:
                perpc.adopt(books, state)
            queue = jobs.Queue(books, stored=refusal is None, gemma=gemma is None, folder=state)
            for job in queue.drop_missing():
                print(f"dropped job {job['id']} from the queue: no book {job['book']} in {queue.root}", flush=True)
            run = runner_class(queue, config=config, model=model)
            loopback = is_loopback(host)
            data = os.path.dirname(config.path)
            setup = runtime.SetupJob(data, [sys.executable, "-B", "-m", "booknar", "--settings", config.path,
                                            "setup", "--data", data], log=runner.Log(sys.stdout),
                                     on_done=config.reload, config=config)
            llm_setup = runtime.SetupJob(data, [*setup.command, "--llm"], log=runner.Log(sys.stdout),
                                         llm_requirements=runtime.REQUIREMENTS_LLM, on_done=config.reload,
                                         config=config)
            api = Api(run, state=state, pc=pc, loopback=loopback, config=config, stop_server=lambda: server.shutdown(), setup=setup,
                      llm_setup=llm_setup,
                      card={"able": refusal is None, "reason": refusal},
                      gemma={"able": gemma is None, "reason": gemma})
            recorder = api.recorder
            server.RequestHandlerClass = handler(api)
            if refusal is None:
                print(f"serving http://{shown}:{port}/ with the queue in {run.queue.path}", flush=True)
            else:
                print(f"serving http://{shown}:{port}/ without narration: {refusal}", flush=True)
            if not loopback:
                print(f"the page has no login: anyone who can reach {shown}:{port} can start and stop narration, "
                      f"add, copy and delete books, change the books folder, set up narration and quit book-nar",
                      flush=True)
            if refusal is None:
                run.run()
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                recorder.stop()
                setup.stop()
                llm_setup.stop()
                run.close(timeout=30)
        finally:
            server.server_close()
    return 0
