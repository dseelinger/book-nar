"""Narrates a book's pending sentences in batches into `<book>/work/<chapter id>/`.

Each sentence's clip is `<sentence id>.<extension>`, written through a temporary file and a rename.
Then a line is appended to the chapter's `done.jsonl` and flushed to disk. A sentence is done when
its clip exists and the last line for its ID records its current text hash and the book's narrator
hash; anything else is pending.

A batch holds pending sentences of one chapter, in book order. Its seed is 1234 plus the book-order
index of its first sentence: the 0-based position among all of the book's sentences, front matter
included.

A line in the chapter's `redo.jsonl` flags a done sentence's clip, named by the `seed` and `made_at`
of its done record. While the sentence's last done record still has them, the redo is outstanding:
the sentence stays done and is pending too. It is generated alone, with a seed one above every seed
in its done lines, into `<sentence id>.<seed>.<extension>`, and its done record names that file in
`clip`. The earlier clip is kept.

A sentence with no letter or digit, such as a row of dashes between sections, is not sent to the
model, which never ends a clip for it. Its clip is `WORDLESS_S` of silence at the sample rate of the
model's clips, and its done record has `silent` true. While no clip of this run or of the book gives
that rate, a batch of only such sentences stays pending.

One `narrate` at a time holds a book: it takes an OS byte-range lock on `<book>/work/narrating.lock`,
which the OS releases when the holder exits or is killed. The holder writes its PID and start time
into the file for the refusal message.
"""

import array
import contextlib
import hashlib
import json
import os
import sys
import time

from booknar import atomic, book, clips, narrator, parts
from booknar.guard import EliteRunning, is_running

if os.name == "nt":
    import msvcrt
else:
    import fcntl

SEED = 1234
WORK = "work"
RUNS = "runs"
DONE = "done.jsonl"
REDO = "redo.jsonl"
LOCK = "narrating.lock"
LOCK_AT = 1 << 20  # Windows locks are mandatory: the locked byte lies past the text so others can read it.
WORDLESS_S = 0.4


class NarrationError(ValueError):
    pass


class Held(NarrationError):
    pass


class Paused(Exception):
    pass


def _try_lock(fd):
    """Locks `fd`'s file without waiting. Returns False when another handle holds it."""
    try:
        if os.name == "nt":
            os.lseek(fd, LOCK_AT, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (PermissionError, BlockingIOError):
        return False
    return True


def _unlock(fd):
    if os.name == "nt":
        os.lseek(fd, LOCK_AT, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        fcntl.flock(fd, fcntl.LOCK_UN)


def _who(fd, now):
    """The holder recorded in the lock file."""
    os.lseek(fd, 0, os.SEEK_SET)
    try:
        record = json.loads(os.read(fd, 4096))
        return f"process {int(record['pid'])}, since {eta_text(now, float(record['since']))}"
    except (ValueError, TypeError, KeyError):
        return "another process"


def _held_message(book_dir, who):
    return f"{book_dir} is being narrated by {who}; nothing started"


def _open_lock(path, create):
    flags = os.O_RDWR | getattr(os, "O_BINARY", 0) | (os.O_CREAT if create else 0)
    return os.open(path, flags)


@contextlib.contextmanager
def locked(path, refusal, wallclock=time.time):
    """Holds the lock file at `path` for the `with` block. While another handle holds it, raises
    `Held(refusal(who))`, `who` naming that process and when it took the lock."""
    fd = _open_lock(path, create=True)
    try:
        if not _try_lock(fd):
            raise Held(refusal(_who(fd, wallclock())))
        try:
            os.ftruncate(fd, 0)
            os.lseek(fd, 0, os.SEEK_SET)
            os.write(fd, json.dumps({"pid": os.getpid(), "since": wallclock()}).encode("utf-8"))
            yield
        finally:
            _unlock(fd)
    finally:
        os.close(fd)


def holding(book_dir, wallclock=time.time):
    """Holds the book's narration lock for the `with` block. Raises `Held` while another handle holds it."""
    os.makedirs(os.path.join(book_dir, WORK), exist_ok=True)
    return locked(os.path.join(book_dir, WORK, LOCK), lambda who: _held_message(book_dir, who), wallclock)


def holder(book_dir, now=time.time):
    """The refusal message while another handle holds the book's narration lock, else None. Creates nothing."""
    try:
        fd = _open_lock(os.path.join(book_dir, WORK, LOCK), create=False)
    except FileNotFoundError:
        return None
    try:
        if _try_lock(fd):
            _unlock(fd)
            return None
        return _held_message(book_dir, _who(fd, now()))
    finally:
        os.close(fd)


def load_book(book_dir):
    path = os.path.join(book_dir, book.FILE)
    if not os.path.isfile(path):
        raise NarrationError(f"{book_dir}: no {book.FILE}; import the book first")
    with open(path, encoding="utf-8") as f:
        b = json.load(f)
    if b.get("format") != book.FORMAT or b.get("version") != book.VERSION:
        raise NarrationError(f"{path}: not a {book.FORMAT} version {book.VERSION} file")
    return b


def load_narrator(book_dir):
    """`narrator.json` and the path of its clip, refused unless the clip's SHA-256 matches `wav_sha256`."""
    folder = os.path.join(book_dir, narrator.FOLDER)
    path = os.path.join(folder, narrator.FILE)
    if not os.path.isfile(path):
        raise NarrationError(f"{book_dir}: no {narrator.FOLDER}/{narrator.FILE}; import the narrator first")
    with open(path, encoding="utf-8") as f:
        record = json.load(f)
    wav = os.path.join(folder, record["wav"])
    digest = hashlib.sha256()
    with open(wav, "rb") as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    if digest.hexdigest() != record["wav_sha256"]:
        raise NarrationError(f"{wav}: its SHA-256 does not match {narrator.FILE}; import the narrator again")
    return record, wav


def parse_chapters(spec):
    """Chapter numbers from `"19"`, `"19,21"` or `"19-22"`, as a set of ints."""
    numbers = set()
    for part in spec.split(","):
        part = part.strip()
        try:
            if "-" in part:
                first, last = (int(x) for x in part.split("-", 1))
                if first > last:
                    raise ValueError
                numbers.update(range(first, last + 1))
            else:
                numbers.add(int(part))
        except ValueError:
            raise NarrationError(f"--chapters: {part!r} is not a chapter number or range") from None
    return numbers


def select(b, numbers=None):
    """The chapters to narrate, in book order: those numbered, or every chapter but front matter."""
    chapters = b["chapters"]
    if numbers is None:
        return [c for c in chapters if not c["front_matter"]]
    missing = sorted(n for n in numbers if not 0 <= n < len(chapters))
    if missing:
        raise NarrationError(f"--chapters: the book has chapters 0 to {len(chapters) - 1}, not {missing}")
    return [c for n, c in enumerate(chapters) if n in numbers]


def read_lines(path):
    """Every parseable line with a text `id` in a JSON lines file, in order; a missing file has none."""
    try:
        with open(path, "rb") as f:
            lines = f.read().split(b"\n")
    except FileNotFoundError:
        return []
    records = []
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict) and isinstance(record.get("id"), str):
            records.append(record)
    return records


def read_done(path):
    """The last parseable line for each ID in a `done.jsonl` or `redo.jsonl`; a missing file is empty."""
    return {record["id"]: record for record in read_lines(path)}


def clip_name(sentence_id, record, extension):
    """The file name of the clip that the done record `record` describes."""
    name = record.get("clip") if record else None
    return name if isinstance(name, str) else f"{sentence_id}.{extension}"


def outstanding(record, redo):
    """True when the redo line `redo` flags the clip that the done record `record` describes."""
    return (record is not None and redo is not None and "seed" in record
            and (redo.get("seed"), redo.get("made_at")) == (record.get("seed"), record.get("made_at")))


def next_seed(records, sentence_id):
    """One above every seed in the done lines `records` for the sentence."""
    seeds = [r["seed"] for r in records if r["id"] == sentence_id and isinstance(r.get("seed"), int)]
    return max(seeds) + 1 if seeds else SEED


class JsonLines:
    """Appends JSON lines to a file, each flushed to disk.

    Opening ends an unterminated last line, so a torn record stays a line of its own.
    """

    def __init__(self, path):
        self.path = path
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        try:
            with open(path, "r+b") as f:
                f.seek(0, os.SEEK_END)
                if f.tell():
                    f.seek(-1, os.SEEK_END)
                    if f.read(1) != b"\n":
                        f.write(b"\n")
                        f.flush()
                        os.fsync(f.fileno())
        except FileNotFoundError:
            pass

    def append(self, record):
        line = json.dumps(record, ensure_ascii=False) + "\n"
        with open(self.path, "ab") as f:
            f.write(line.encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())


def utc_stamp(t, fmt="%Y-%m-%dT%H:%M:%SZ"):
    return time.strftime(fmt, time.gmtime(t))


def eta_text(now, finish):
    """`21:47` local time, with the weekday when it is not today: `Tue 03:12`."""
    at = time.localtime(finish)
    same_day = time.localtime(now)[:3] == at[:3]
    return time.strftime("%H:%M" if same_day else "%a %H:%M", at)


def plan(b, chapters, book_dir, voice, extension):
    """For each chapter, `(chapter, sentences, pending, redo)`; each sentence is `(book index, sentence)`.

    `redo` maps the ID of each pending sentence whose redo is outstanding to the seed to make it with.
    """
    index = {}
    for c in b["chapters"]:
        for p in c["paragraphs"]:
            for s in p["sentences"]:
                index[s["id"]] = len(index)
    result = []
    for c in chapters:
        folder = os.path.join(book_dir, WORK, c["id"])
        lines = read_lines(os.path.join(folder, DONE))
        done = {r["id"]: r for r in lines}
        flags = read_done(os.path.join(folder, REDO))
        sentences = [(index[s["id"]], s) for p in c["paragraphs"] for s in p["sentences"]]
        pending = []
        redo = {}
        for (i, s), (_, wanted) in zip(sentences, parts.expected(c, voice), strict=True):
            records = done_records(folder, wanted, done, extension)
            if records is None:
                pending.append((i, s))
            elif any(outstanding(r, flags.get(part.id)) for part, r in zip(wanted, records, strict=True)):
                pending.append((i, s))
                redo[s["id"]] = next_seed(lines, s["id"])
        result.append((c, sentences, pending, redo))
    return result


def clip_path(folder, sentence_id, record, extension):
    return os.path.join(folder, clip_name(sentence_id, record, extension))


def done_records(folder, wanted, done, extension):
    """The done records of the parts `wanted`, or None unless every one is done. `done` maps part IDs
    to their latest done records."""
    records = []
    for part in wanted:
        record = done.get(part.id)
        if not parts.is_done(part, record, clip_path(folder, part.id, record, extension)):
            return None
        records.append(record)
    return records


def speakable(text):
    """True when `text` has a letter or a digit for the model to read."""
    return any(ch.isalnum() for ch in text)


def silence(sample_rate):
    return array.array("f", bytes(4 * round(WORDLESS_S * sample_rate)))


def known_rate(book_dir, chapters):
    """The sample rate of the last done record in the chapters, or None."""
    rate = None
    for c in chapters:
        for record in read_lines(os.path.join(book_dir, WORK, c["id"], DONE)):
            if isinstance(record.get("sample_rate"), int):
                rate = record["sample_rate"]
    return rate


def groups(pending, batch, redo):
    """`(group, seed)` for each model call, in book order. A sentence in `redo` is alone, with its seed;
    the others go in runs of up to `batch`, seeded 1234 plus the book-order index of the first."""
    run = []
    for item in pending:
        seed = redo.get(item[1]["id"])
        if seed is None:
            run.append(item)
            continue
        yield from _batches(run, batch)
        run = []
        yield [item], seed
    yield from _batches(run, batch)


def _batches(run, batch):
    for start in range(0, len(run), batch):
        group = run[start:start + batch]
        yield group, SEED + group[0][0]


def flag(book_dir, sentence_id, extension=clips.FlacWriter.extension, wallclock=time.time):
    """Appends a redo line for the sentence's current clip to its chapter's `redo.jsonl`.

    Returns `(chapter number, chapter)`. Raises NarrationError when the book has no such sentence or
    it is not done.
    """
    b = load_book(book_dir)
    voice, _ = load_narrator(book_dir)
    cid = sentence_id.split(".", 1)[0] if isinstance(sentence_id, str) else None
    for number, c in enumerate(b["chapters"]):
        if c["id"] != cid:
            continue
        sentence = next((s for p in c["paragraphs"] for s in p["sentences"] if s["id"] == sentence_id), None)
        if sentence is None:
            break
        folder = os.path.join(book_dir, WORK, cid)
        done = read_done(os.path.join(folder, DONE))
        if done_records(folder, parts.of_sentence(sentence, voice), done, extension) is None:
            raise NarrationError(f"{sentence_id} is not narrated yet")
        record = done[sentence_id]
        if not isinstance(record.get("seed"), int):
            raise NarrationError(f"{sentence_id}: its done line has no seed; it cannot be flagged")
        JsonLines(os.path.join(folder, REDO)).append({"id": sentence_id, "seed": record.get("seed"),
                                                     "made_at": record.get("made_at"),
                                                     "flagged_at": utc_stamp(wallclock())})
        return number, c
    raise NarrationError(f"the book has no sentence {sentence_id!r}")


def narrate(book_dir, *, open_engine, writer, elite_running, numbers=None, batch=8, limit=None,
            out=sys.stdout, report=None, clock=time.monotonic, wallclock=time.time, pause_requested=None):
    """Generates the pending sentences of the chosen chapters. Returns the number generated.

    `open_engine(narrator_wav, ref_text)` is called only when there is pending work.
    `elite_running()` is checked before that and before each batch; when it is true, `EliteRunning`
    is raised and nothing new is started. `pause_requested()` is checked at the same points; when it is
    true, `Paused` is raised. `limit` caps the sentences generated in this run.
    `report(kind, text, record)` receives the `"plan"` message and each `"batch"` message with its
    runs line; by default `text` is printed to `out`.
    The book's narration lock is held from before the narrator is read until return; while another
    handle holds it, `Held` is raised and nothing is started.
    """
    if report is None:
        def report(kind, text, record):
            print(text, file=out, flush=True)
    if batch < 1:
        raise NarrationError("--batch must be at least 1")
    b = load_book(book_dir)
    with holding(book_dir, wallclock):
        record, wav = load_narrator(book_dir)
        chapters = plan(b, select(b, numbers), book_dir, record, writer.extension)

        run_total = sum(len(sentences) for _, sentences, _, _ in chapters)
        run_done = run_total - sum(len(pending) for _, _, pending, _ in chapters)
        work = []
        room = limit
        for c, sentences, pending, redo in chapters:
            chapter_done = len(sentences) - len(pending)
            if room is not None:
                pending = pending[:room]
                room -= len(pending)
            if pending:
                work.append((c, chapter_done, pending, redo))
        pending_words = sum(s["words"] for _, _, pending, _ in work for _, s in pending)
        pending_count = sum(len(pending) for _, _, pending, _ in work)
        report("plan", f"{run_done}/{run_total} sentences done; {pending_count} to narrate, {pending_words:,} words",
               {"run_done": run_done, "run_total": run_total, "pending": pending_count, "pending_words": pending_words})
        if not work:
            return 0

        guard(elite_running, pause_requested)
        engine = open_engine(wav, record["ref_text"])
        runs = JsonLines(os.path.join(book_dir, RUNS, utc_stamp(wallclock(), "%Y%m%dT%H%M%SZ") + ".jsonl"))
        made = words = 0
        audio_s = 0.0
        started = None
        rate = known_rate(book_dir, b["chapters"])
        for c, chapter_done, pending, redo in work:
            folder = os.path.join(book_dir, WORK, c["id"])
            log = JsonLines(os.path.join(folder, DONE))
            chapter_total = sum(len(p["sentences"]) for p in c["paragraphs"])
            for group, seed in groups(pending, batch, redo):
                guard(elite_running, pause_requested)
                spoken = [s["text"] for _, s in group if speakable(s["text"])]
                if not spoken and rate is None:
                    continue
                if started is None:
                    started = clock()
                t = clock()
                g = engine.generate(spoken, seed) if spoken else None
                make_s = clock() - t
                memory = engine.memory() if spoken else {}
                if g is not None:
                    if len(g.clips) != len(spoken):
                        raise RuntimeError(f"the engine returned {len(g.clips)} clips for {len(spoken)} sentences")
                    rate = g.sample_rate
                made_clips = iter(g.clips if g is not None else [])
                for _, s in group:
                    (part,) = parts.of_sentence(s, record)
                    silent = not speakable(s["text"])
                    clip = silence(rate) if silent else next(made_clips)
                    named = {"clip": f"{s['id']}.{seed}.{writer.extension}"} if s["id"] in redo else {}
                    atomic.write(clip_path(folder, s["id"], named, writer.extension),
                                 lambda f, clip=clip: writer.write(f, clip, rate))
                    log.append({"id": s["id"], **parts.stamp(part),
                                "samples": len(clip), "sample_rate": rate, "seed": seed,
                                "batch": 0 if silent else g.together, "made_at": utc_stamp(wallclock()),
                                **({"silent": True} if silent else {}), **named})
                    audio_s += len(clip) / rate
                made += len(group)
                words += sum(s["words"] for _, s in group)
                chapter_done += len(group)
                run_done += len(group)
                elapsed = max(clock() - started, 1e-9)
                now = wallclock()
                remaining = pending_words - words
                wps = words / elapsed
                finish = now + remaining / wps if wps else now
                line = {"at": utc_stamp(now), "chapter": c["id"], "title": c["title"],
                        "first": group[0][1]["id"], "last": group[-1][1]["id"], "sentences": len(group),
                        "seed": seed, "batch": g.together if g else 0, "make_s": round(make_s, 3),
                        "chapter_done": chapter_done, "chapter_total": chapter_total,
                        "run_done": run_done, "run_total": run_total,
                        "x_realtime": round(audio_s / elapsed, 3), "words_per_second": round(wps, 2),
                        "remaining_words": remaining, "eta": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(finish)),
                        **memory}
                runs.append(line)
                report("batch", f"{c['id']} {c['title']}  chapter {chapter_done}/{chapter_total}  "
                                f"run {run_done}/{run_total}  {line['x_realtime']:.2f}x real time  "
                                f"{line['words_per_second']:.1f} words/s  ETA {eta_text(now, finish)}", line)
        return made


def guard(elite_running, pause_requested=None):
    found = elite_running()
    if found:
        raise EliteRunning(f"{is_running(found)}; nothing new started")
    if pause_requested and pause_requested():
        raise Paused("paused; nothing new started")
