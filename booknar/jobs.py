"""The narration queue, `<state>/queue.json`: jobs in the order they run, and whether the queue is started.
A new design or voices job goes ahead of the narration and speakers jobs.

A narration job is `{"id", "book", "title", "chapters", "batch"}`: `book` is the book's folder
relative to the books folder, with `/` separators, `chapters` a `--chapters` value or None, and
`batch` a batch size, or None for one chosen from the card's free memory at each worker start. A
design job is `{"id", "kind": "design", "book", "title", "description", "ref_text", "language",
"seeds"}`, with `"character"`, a cast ID, when the voice is for a character. Its `description` is ""
when the language model is to write it: the job keeps "", and its samples read the description from
`descriptions/` (see `describe.describe_voice`). A voices job is `{"id",
"kind": "voices", "book", "title", "language", "characters"}`, `characters` being `{"id", "seeds"}` for
each character it describes and makes samples for. A speakers job is `{"id", "kind": "speakers",
"book", "title", "chapters"}`. A job without `kind` is a narration job. A narration job added for a
book with speakers on, one of whose chapters waits for its speakers, gets a speakers job for the same
chapters directly ahead of it, unless the book's queued speakers jobs select every such chapter. Every
change is written through a temporary file and a rename.
"""

import copy
import json
import os
import threading

from booknar import atomic, book, cast, casting, design, gpu, narration

FORMAT = "booknar-queue"
VERSION = 1
FILE = "queue.json"
MAX_BATCH = max(gpu.REQUIRED_FREE_MB)
NARRATE = "narrate"
DESIGN = "design"
SPEAKERS = "speakers"
VOICES = "voices"
SAMPLES = 3  # the candidates a voices job makes for each character


class QueueError(ValueError):
    pass


def kind(job):
    return job.get("kind", NARRATE)


class NotFound(QueueError):
    pass


def sampled(job):
    """Whom the job makes voice candidates for: cast IDs, and None for the narrator."""
    if kind(job) == DESIGN:
        return [job.get("character")]
    return [c["id"] for c in job["characters"]] if kind(job) == VOICES else []


def _seeds(job):
    """The seeds the job makes candidates with."""
    if kind(job) == DESIGN:
        return job["seeds"]
    return [s for c in job["characters"] for s in c["seeds"]] if kind(job) == VOICES else []


def _needs_gemma(job):
    """Whether the job loads the language model, or may."""
    return kind(job) in (SPEAKERS, VOICES) or kind(job) == DESIGN and not job["description"]


def _chapter_ids(b, chapters):
    """The IDs of the chapters a `--chapters` value selects, or none when it no longer fits the book."""
    try:
        return {c["id"] for c in narration.select(b, narration.parse_chapters(chapters) if chapters else None)}
    except (narration.NarrationError, ValueError):
        return set()


class Queue:
    """The queue of the books in `root`, held in `<folder>/queue.json`, `folder` being `root` by
    default. Safe to use from several threads. With `stored` false
    it starts empty, never reads or writes that file, and refuses a change that would. With `gemma`
    false, `add` queues no speakers job, and the file's jobs that need the language model are kept
    there but left out of `jobs`, `first` and `move`'s positions, so they never run."""

    def __init__(self, root, stored=True, gemma=True, folder=None):
        self.root = os.path.realpath(root)
        self.path = os.path.join(os.path.realpath(folder) if folder else self.root, FILE)
        self.stored = stored
        self.gemma = gemma
        self._lock = threading.RLock()
        self._jobs, self._running, self._next = self._load()

    def _load(self):
        if not self.stored:
            return [], False, 1
        try:
            with open(self.path, encoding="utf-8") as f:
                q = json.load(f)
        except FileNotFoundError:
            return [], False, 1
        except ValueError:
            raise QueueError(f"{self.path}: not JSON") from None
        if not isinstance(q, dict) or q.get("format") != FORMAT or q.get("version") != VERSION:
            raise QueueError(f"{self.path}: not a {FORMAT} version {VERSION} file")
        return list(q["jobs"]), bool(q["running"]), int(q["next_id"])

    def _take(self, folder):
        """`narration.take`, before a job of the book `folder` is saved."""
        if not self.stored:
            raise QueueError("this queue is not kept")
        narration.take(folder)

    def _save(self):
        if not self.stored:
            raise QueueError("this queue is not kept")
        atomic.write_json(self.path, {"format": FORMAT, "version": VERSION, "running": self._running,
                                      "next_id": self._next, "jobs": self._jobs})

    def _shown(self):
        return [j for j in self._jobs if self.gemma or not _needs_gemma(j)]

    def jobs(self):
        with self._lock:
            return copy.deepcopy(self._shown())

    def first(self):
        with self._lock:
            return next(iter(self.jobs()), None)

    @property
    def running(self):
        with self._lock:
            return self._running

    def set_running(self, running):
        with self._lock:
            if self._running != running:
                self._running = running
                self._save()

    def folder(self, job):
        return os.path.join(self.root, *job["book"].split("/"))

    def resolve(self, folder):
        """The book folder `folder` names, relative to the books folder: a path from the current
        folder or from the books folder. Raises QueueError unless it is inside the books folder and
        holds a `book.json`. A path outside the books folder as written is refused before the
        filesystem is touched, so a UNC path opens no network connection."""
        for candidate in (folder, os.path.join(self.root, folder)):
            if not self._inside(os.path.abspath(candidate)):
                continue
            path = os.path.realpath(candidate)
            if self._inside(path) and os.path.isfile(os.path.join(path, book.FILE)):
                return os.path.relpath(path, self.root).replace(os.sep, "/")
        raise QueueError(f"{folder}: not a book folder inside {self.root}")

    def _inside(self, path):
        try:
            return os.path.commonpath([path, self.root]) == self.root and path != self.root
        except ValueError:  # another drive
            return False

    def add(self, folder, chapters=None, batch=None):
        """Appends a job and returns it. Raises QueueError when the book, chapters or batch is refused.

        Like the other methods that add a job, it first makes a book that belongs to no PC this PC's,
        and raises `narration.Refused` for a book that `narration.check` refuses."""
        if not isinstance(folder, str) or not folder.strip():
            raise QueueError("give the book's folder")
        if batch is not None and (isinstance(batch, bool) or not isinstance(batch, int)
                                  or not 1 <= batch <= MAX_BATCH):
            raise QueueError(f"the batch size must be 1 to {MAX_BATCH}")
        if chapters is not None and not isinstance(chapters, str):
            raise QueueError("chapters must be text such as 19, 19,21 or 1-5")
        chapters = chapters.strip() if chapters and chapters.strip() else None
        rel = self.resolve(folder.strip())
        book_dir = os.path.join(self.root, *rel.split("/"))
        try:
            b = narration.load_book(book_dir)
            selected = narration.select(b, narration.parse_chapters(chapters) if chapters else None)
            waiting = ({c["id"] for c in selected if cast.read_speakers(book_dir, c) is None}
                       if cast.is_on(cast.read(book_dir)) else set())
        except (narration.NarrationError, OSError, ValueError) as e:
            raise QueueError(str(e)) from None
        with self._lock:
            covered = set().union(*(_chapter_ids(b, j["chapters"]) for j in self._jobs
                                    if kind(j) == SPEAKERS and j["book"] == rel))
            self._take(book_dir)
            if self.gemma and waiting - covered:
                self._jobs.append({"id": self._next, "kind": SPEAKERS, "book": rel, "title": b["title"],
                                   "chapters": chapters})
                self._next += 1
            job = {"id": self._next, "book": rel, "title": b["title"], "chapters": chapters, "batch": batch}
            self._jobs.append(job)
            self._next += 1
            self._save()
            return dict(job)

    def add_speakers(self, folder):
        """Queues a speakers job for every chapter but front matter, directly ahead of the book's first
        narration job, and returns it; the book's queued job of that kind is returned instead when
        there is one. Raises QueueError when the book is refused."""
        if not isinstance(folder, str) or not folder.strip():
            raise QueueError("give the book's folder")
        rel = self.resolve(folder.strip())
        try:
            b = narration.load_book(os.path.join(self.root, *rel.split("/")))
        except (narration.NarrationError, OSError, ValueError) as e:
            raise QueueError(str(e)) from None
        with self._lock:
            for j in self._jobs:
                if kind(j) == SPEAKERS and j["book"] == rel and j["chapters"] is None:
                    return copy.deepcopy(j)
            job = {"id": self._next, "kind": SPEAKERS, "book": rel, "title": b["title"], "chapters": None}
            at = next((i for i, j in enumerate(self._jobs) if kind(j) == NARRATE and j["book"] == rel),
                      len(self._jobs))
            self._take(self.folder(job))
            self._jobs.insert(at, job)
            self._next += 1
            self._save()
            return copy.deepcopy(job)

    def _free_seed(self, rel):
        """The seed after every one used by the book's candidates and its queued jobs."""
        used = design.used_seeds(os.path.join(self.root, *rel.split("/")))
        used.update(s for j in self._jobs if j["book"] == rel for s in _seeds(j))
        return max(used, default=0) + 1

    def add_sample(self, folder, make):
        """Returns `make(seed)`, `seed` being one that no candidate of the book `folder` and no queued
        job uses. Holds the queue's lock meanwhile, so no job added then takes it."""
        rel = self.resolve(folder.strip())
        with self._lock:
            return make(self._free_seed(rel))

    def _insert_ahead(self, job):
        """Saves `job` ahead of the first narration or speakers job, and returns a copy."""
        self._take(self.folder(job))
        at = next((i for i, j in enumerate(self._jobs) if kind(j) in (NARRATE, SPEAKERS)), len(self._jobs))
        self._jobs.insert(at, job)
        self._next += 1
        self._save()
        return copy.deepcopy(job)

    def add_design(self, folder, description, ref_text, language, count=3, character=None):
        """Adds a design job for `count` candidates, ahead of the first narration or speakers job, and returns it.
        Its seeds follow every seed used by the book's candidates and its queued design jobs.
        `character` is the cast ID the candidates are for, None for the narrator. A `description` that
        is None or empty is kept as "", for the language model to write. Raises QueueError when refused."""
        if not isinstance(folder, str) or not folder.strip():
            raise QueueError("give the book's folder")
        try:
            description, ref_text = design.check(description, ref_text, language, count, blank=True)
        except design.DesignError as e:
            raise QueueError(str(e)) from None
        rel = self.resolve(folder.strip())
        book_dir = os.path.join(self.root, *rel.split("/"))
        try:
            b = narration.load_book(book_dir)
        except (narration.NarrationError, OSError, ValueError) as e:
            raise QueueError(str(e)) from None
        with self._lock:
            first = self._free_seed(rel)
            job = {"id": self._next, "kind": DESIGN, "book": rel, "title": b["title"], "description": description,
                   "ref_text": ref_text, "language": language, "seeds": list(range(first, first + count))}
            if character is not None:
                job["character"] = character
            return self._insert_ahead(job)

    def add_voices(self, folder, characters=None):
        """Adds a voices job, where `add_design` would add a design job, for every character that has
        neither a voice nor a candidate and that no queued job makes candidates for, and returns it.
        With `characters`, a list of cast IDs, only those of them are considered.
        The book's queued voices job is returned when that is nobody. Raises QueueError when refused."""
        if not isinstance(folder, str) or not folder.strip():
            raise QueueError("give the book's folder")
        rel = self.resolve(folder.strip())
        book_dir = os.path.join(self.root, *rel.split("/"))
        try:
            b = narration.load_book(book_dir)
            with self._lock:
                mine = [j for j in self._jobs if j["book"] == rel]
                queued = {c for j in mine for c in sampled(j)}
                ids = [c for c in casting.without_voice(book_dir) if c not in queued
                       and (characters is None or c in characters)]
                if not ids:
                    waiting = next((j for j in mine if kind(j) == VOICES), None)
                    if waiting is None:
                        raise QueueError("every character has a voice or samples")
                    return copy.deepcopy(waiting)
                first = self._free_seed(rel)
                return self._insert_ahead(
                    {"id": self._next, "kind": VOICES, "book": rel, "title": b["title"], "language": "English",
                     "characters": [{"id": c, "seeds": list(range(first + n * SAMPLES, first + (n + 1) * SAMPLES))}
                                    for n, c in enumerate(ids)]})
        except narration.Refused:
            raise
        except (cast.CastError, narration.NarrationError, OSError) as e:
            raise QueueError(str(e)) from None

    def remove(self, job_id):
        with self._lock:
            self._jobs.pop(self._index(job_id))
            self._save()

    def remove_book(self, book):
        """Removes every job of `book`."""
        with self._lock:
            kept = [j for j in self._jobs if j["book"] != book]
            if len(kept) != len(self._jobs):
                self._jobs = kept
                self._save()

    def drop_missing(self):
        """Removes and returns the jobs whose book is not in the books folder."""
        with self._lock:
            gone = [j for j in self._jobs if not os.path.isfile(os.path.join(self.folder(j), book.FILE))]
            if gone:
                self._jobs = [j for j in self._jobs if j not in gone]
                self._save()
            return gone

    def move(self, job_id, index):
        """Moves a job to `index`, clamped to the queue."""
        if isinstance(index, bool) or not isinstance(index, int):
            raise QueueError("index must be a whole number")
        with self._lock:
            job = self._jobs.pop(self._index(job_id))
            shown = self._shown()
            index = max(0, index)
            at = self._jobs.index(shown[index]) if index < len(shown) else len(self._jobs)
            self._jobs.insert(at, job)
            self._save()

    def _index(self, job_id):
        for i, j in enumerate(self._jobs):
            if j["id"] == job_id:
                return i
        raise NotFound(f"no job {job_id} in the queue")

    def books(self):
        """Every book folder directly inside the books folder: `{"book", "title", "author", "chapters"}`."""
        found = []
        try:
            names = sorted(os.listdir(self.root))
        except FileNotFoundError:
            return found
        for name in names:
            try:
                b = narration.load_book(os.path.join(self.root, name))
            except (narration.NarrationError, OSError, ValueError):
                continue
            found.append({"book": name, "title": b["title"], "author": b["author"],
                          "chapters": [{"number": n, "id": c["id"], "title": c["title"],
                                        "front_matter": c["front_matter"],
                                        "sentences": sum(len(p["sentences"]) for p in c["paragraphs"])}
                                       for n, c in enumerate(b["chapters"])]})
        return found
