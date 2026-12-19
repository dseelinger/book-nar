"""Narrates a book's pending parts in batches into `<chapter id>/` in the folder `work_dir` gives, which
is in this PC's state folder (see `home`).

A sentence is spoken as one or more parts, as `parts.Resolver` gives them; without speakers a
sentence is one part with the sentence's ID. Each part's clip is `<part id>.<extension>`, written
through a temporary file and a rename. Then a line is appended to the chapter's `done.jsonl` and
flushed to disk. A part is done when its clip exists and the last line for its ID records its
current text hash and its voice's hash; anything else is pending. A sentence is done when all of its
parts are. A chapter that is not ready (it waits for the speaker stage) is not narrated.

A batch holds pending parts of one chapter, in book order, in any mix of voices. Its seed is 1234
plus the book-order index of the sentence of its first part: the 0-based position among all of the
book's sentences, front matter included.

A line in the chapter's `redo.jsonl` flags a done part's clip, named by the `seed` and `made_at` of
its done record. While the part's last done record still has them, the redo is outstanding: the part
stays done and is pending too. It is generated alone, with a seed one above every seed in its done
lines, into `<part id>.<seed>.<extension>`, and its done record names that file in `clip`. The
earlier clip is kept.

A clip that reaches the engine's length limit is written and recorded like any other, and its redo
is then flagged.

A part with no letter or digit, such as a row of dashes between sections, is not sent to the model,
which never ends a clip for it. Its clip is `WORDLESS_S` of silence at the sample rate of the model's
clips, and its done record has `silent` true. While no clip of this run or of the book gives that
rate, a batch of only such parts stays pending.

One `narrate` at a time holds a book: it takes an OS byte-range lock on `narrating.lock` in the
book's state folder, which the OS releases when the holder exits or is killed. The holder writes its
PID and start time into the file for the refusal message.
"""

import array
import contextlib
import hashlib
import json
import os
import sys
import time
from collections import Counter
from typing import NamedTuple

from booknar import atomic, book, cast, clips, engine, home, narrator, parts
from booknar.guard import EliteRunning, is_running

if os.name == "nt":
    import msvcrt
else:
    import fcntl

SEED = 1234
DONE = "done.jsonl"
REDO = "redo.jsonl"
LOCK = "narrating.lock"
LOCK_AT = 1 << 20  # Windows locks are mandatory: the locked byte lies past the text so others can read it.
WORDLESS_S = 0.4


class NarrationError(ValueError):
    pass


class Held(NarrationError):
    pass


class Refused(NarrationError):
    """The book must not be narrated or changed now, as `home.refusal` says."""


class Paused(Exception):
    pass


def work_dir(book_dir):
    """The folder of the book's work files. A caller that writes there calls `check` first."""
    return home.place(book_dir, home.WORK)


def runs_dir(book_dir):
    """The folder of the book's run logs."""
    return home.place(book_dir, home.RUNS)


def check(book_dir):
    """Raises `Refused` when the book must not be narrated or changed now (see `home.refusal`)."""
    why = home.refusal(book_dir)
    if why:
        raise Refused(why)


def take(book_dir):
    """`check`, then makes a book that belongs to no PC yet this PC's, before a GPU job of it. Does
    nothing more for a folder without a book."""
    check(book_dir)
    if os.path.isfile(os.path.join(book_dir, book.FILE)):
        home.take(book_dir)


def keep(book_dir):
    """Raises `Refused` when the book now belongs to another PC. A run calls it before each step it
    writes. While `home.json` cannot be read, it is tried again for up to `atomic.RETRY_S`."""
    deadline = time.monotonic() + atomic.RETRY_S
    while True:
        try:
            why = home.elsewhere(book_dir)
            break
        except OSError:  # a sync may be replacing the file
            if time.monotonic() >= deadline:
                raise
        time.sleep(atomic.RETRY_WAIT_S)
    if why:
        raise Refused(why)


def lock_path(book_dir, name):
    """The path of the book's lock file `name`, after `check`. Creates the book's state folder, and an
    ID for a book without one."""
    check(book_dir)
    home.ensure(book_dir)
    folder = home.folder(book_dir)
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, name)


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
    """Holds the book's narration lock for the `with` block. Raises `Held` while another handle holds
    it, and `Refused` as `check` does."""
    return locked(lock_path(book_dir, LOCK), lambda who: _held_message(book_dir, who), wallclock)


def holder(book_dir, now=time.time):
    """The refusal message while another handle holds the book's narration lock, or the one that an
    earlier version keeps in the book's own `work/`, else None. Creates nothing."""
    for folder in (home.folder(book_dir), os.path.join(book_dir, home.WORK)):
        held = folder and lock_holder(os.path.join(folder, LOCK), lambda who: _held_message(book_dir, who), now)
        if held:
            return held
    return None


def blocked(book_dir):
    """Why a narration run would not start now, as `home.refusal` or `holder` says, or None."""
    return home.refusal(book_dir) or holder(book_dir)


def lock_holder(path, refusal, now=time.time):
    """`refusal(who)` while another handle holds the lock file at `path`, else None. Creates nothing."""
    try:
        fd = _open_lock(path, create=False)
    except FileNotFoundError:
        return None
    try:
        if _try_lock(fd):
            _unlock(fd)
            return None
        return refusal(_who(fd, now()))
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
    if file_sha256(wav) != record["wav_sha256"]:
        raise NarrationError(f"{wav}: its SHA-256 does not match {narrator.FILE}; import the narrator again")
    return record, wav


def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def load_voices(book_dir, records, narrator_record, narrator_wav):
    """An `engine.Voice` for each voice record in `records`, keyed by its hash. The narrator's clip is
    `narrator_wav`, already checked; any other voice's clip is `voices/<wav>`, refused unless its
    SHA-256 matches the record's `wav_sha256`."""
    voices = {}
    for record in records:
        voice_hash = record.get("narrator_hash")
        if voice_hash == narrator_record["narrator_hash"]:
            voices[voice_hash] = engine.Voice(voice_hash, narrator_wav, narrator_record["ref_text"])
            continue
        name, sha, ref_text = record.get("wav"), record.get("wav_sha256"), record.get("ref_text")
        if not all(isinstance(v, str) for v in (name, sha, ref_text)):
            raise NarrationError(f"{book_dir}: the record of voice {voice_hash} lacks its wav, wav_sha256 "
                                 f"or ref_text; give the character the voice again")
        wav = os.path.join(book_dir, cast.VOICES, name)
        try:
            found = file_sha256(wav)
        except OSError as e:
            raise NarrationError(f"{wav}: {e.strerror or e}; give the character the voice again") from None
        if found != sha:
            raise NarrationError(f"{wav}: its SHA-256 does not match its record; give the character the voice again")
        voices[voice_hash] = engine.Voice(voice_hash, wav, ref_text)
    return voices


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


def clip_name(part_id, record, extension):
    """The file name of the clip that the done record `record` describes."""
    name = record.get("clip") if record else None
    return name if isinstance(name, str) else f"{part_id}.{extension}"


def outstanding(record, redo):
    """True when the redo line `redo` flags the clip that the done record `record` describes."""
    return (record is not None and redo is not None and "seed" in record
            and (redo.get("seed"), redo.get("made_at")) == (record.get("seed"), record.get("made_at")))


def next_seed(records, part_id):
    """One above every seed in the done lines `records` for the part."""
    seeds = [r["seed"] for r in records if r["id"] == part_id and isinstance(r.get("seed"), int)]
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


class Planned(NamedTuple):
    chapter: dict
    sentences: list  # (book index, sentence) for each sentence, in book order
    done: int  # how many sentences have every part done and no redo outstanding
    pending: list  # (book index of its sentence, sentence, part) for each part to make, in book order
    redo: dict  # part ID to the seed to make it with, for each pending part whose redo is outstanding
    ready: bool  # False while the chapter waits for the speaker stage; it then has nothing pending


def plan(b, chapters, book_dir, resolver, extension):
    """A `Planned` for each chapter, its parts as `resolver`, a `parts.Resolver`, gives them."""
    index = {}
    for c in b["chapters"]:
        for p in c["paragraphs"]:
            for s in p["sentences"]:
                index[s["id"]] = len(index)
    result = []
    work = work_dir(book_dir)
    for c in chapters:
        folder = os.path.join(work, c["id"])
        lines = read_lines(os.path.join(folder, DONE))
        done = {r["id"]: r for r in lines}
        flags = read_done(os.path.join(folder, REDO))
        resolved = resolver.chapter(c)
        sentences = [(index[s["id"]], s) for s, _ in resolved.sentences]
        finished = 0
        pending = []
        redo = {}
        for s, wanted in resolved.sentences:
            todo = []
            for part in wanted:
                record = done.get(part.id)
                if not parts.is_done(part, record, clip_path(folder, part.id, record, extension)):
                    todo.append(part)
                elif outstanding(record, flags.get(part.id)):
                    todo.append(part)
                    redo[part.id] = next_seed(lines, part.id)
            if not todo:
                finished += 1
            pending.extend((index[s["id"]], s, part) for part in todo)
        if not resolved.ready:
            pending, redo = [], {}
        result.append(Planned(c, sentences, finished, pending, redo, resolved.ready))
    return result


def part_words(sentence, part):
    """The words of `part`, a part of `sentence`."""
    return sentence["words"] if part.id == sentence["id"] else book.word_count(part.text)


def clip_path(folder, part_id, record, extension):
    return os.path.join(folder, clip_name(part_id, record, extension))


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
    work = work_dir(book_dir)
    for c in chapters:
        for record in read_lines(os.path.join(work, c["id"], DONE)):
            if isinstance(record.get("sample_rate"), int):
                rate = record["sample_rate"]
    return rate


def groups(pending, batch, redo):
    """`(group, seed)` for each model call, in book order. A part in `redo` is alone, with its seed; the
    others go in runs of up to `batch`, seeded 1234 plus the book-order index of the first's sentence."""
    run = []
    for item in pending:
        seed = redo.get(item[2].id)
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


def resolver(book_dir, voice):
    """A `parts.Resolver` for the book whose narrator record is `voice`. Raises NarrationError when
    its `cast.json` cannot be read."""
    try:
        return parts.Resolver(book_dir, voice)
    except cast.CastError as e:
        raise NarrationError(str(e)) from None


def resolve(found, chapter):
    """`found.chapter(chapter)`, `found` being a `parts.Resolver`. Raises NarrationError when a voice
    record it names cannot be read."""
    try:
        return found.chapter(chapter)
    except cast.CastError as e:
        raise NarrationError(str(e)) from None


def redo_line(part_id, record, wallclock):
    """The redo line that flags the clip the done record `record` describes."""
    return {"id": part_id, "seed": record.get("seed"), "made_at": record.get("made_at"),
            "flagged_at": utc_stamp(wallclock())}


def flag(book_dir, item_id, extension=clips.FlacWriter.extension, wallclock=time.time):
    """Appends a redo line to its chapter's `redo.jsonl` for the current clip of the part `item_id`, or
    of each current part of the sentence `item_id`.

    Returns `(chapter number, chapter)`. Raises NarrationError when the book has no such sentence or
    part, it is not done, or its chapter waits for its speakers, and `Refused` as `check` does.
    """
    b = load_book(book_dir)
    check(book_dir)
    voice, _ = load_narrator(book_dir)
    cid = item_id.split(".", 1)[0] if isinstance(item_id, str) else None
    for number, c in enumerate(b["chapters"]):
        if c["id"] != cid:
            continue
        chapter = resolve(resolver(book_dir, voice), c)
        if not chapter.ready:
            raise NarrationError(f"{item_id}: chapter {cid} waits for its speakers; it cannot be flagged")
        resolved = chapter.sentences
        wanted = next((found for s, found in resolved if s["id"] == item_id), None)
        if wanted is None:
            wanted = next(([part] for _, found in resolved for part in found if part.id == item_id), None)
        if wanted is None:
            break
        folder = os.path.join(work_dir(book_dir), cid)
        done = read_done(os.path.join(folder, DONE))
        records = done_records(folder, wanted, done, extension)
        if records is None:
            raise NarrationError(f"{item_id} is not narrated yet")
        for part, record in zip(wanted, records, strict=True):
            if not isinstance(record.get("seed"), int):
                raise NarrationError(f"{part.id}: its done line has no seed; it cannot be flagged")
        log = JsonLines(os.path.join(folder, REDO))
        for part, record in zip(wanted, records, strict=True):
            log.append(redo_line(part.id, record, wallclock))
        return number, c
    raise NarrationError(f"the book has no sentence {item_id!r}")


def narrate(book_dir, *, open_engine, writer, elite_running, numbers=None, batch=8, limit=None,
            out=sys.stdout, report=None, clock=time.monotonic, wallclock=time.time, pause_requested=None):
    """Generates the pending parts of the chosen chapters. Returns the number of parts generated.

    `open_engine()` is called only when there is pending work, after the clip of every voice the
    pending parts use has been read and checked. `elite_running()` is checked before that and before
    each batch; when it is true, `EliteRunning` is raised and nothing new is started. `keep` is called
    before each batch, so a run ends when the book becomes another PC's.
    `pause_requested()` is checked at the same points; when it is true, `Paused` is raised. `limit`
    caps the parts generated in this run.
    `report(kind, text, record)` receives the `"plan"` message, a `"capped"` message for each part
    whose clip reached the length limit, and each `"batch"` message with its runs line; by default
    `text` is printed to `out`. The counts of done sentences in `"plan"` and `"batch"` agree with
    `design.done_count`, but for sentences with a redo outstanding, which count as not done.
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
        try:
            chapters = plan(b, select(b, numbers), book_dir, resolver(book_dir, record), writer.extension)
        except cast.CastError as e:
            raise NarrationError(str(e)) from None

        run_total = sum(len(p.sentences) for p in chapters)
        run_done = sum(p.done for p in chapters)
        waiting = sum(not p.ready for p in chapters)
        work = []
        room = limit
        for p in chapters:
            pending = p.pending
            if room is not None:
                pending = pending[:room]
                room -= len(pending)
            if pending:
                # The parts each sentence has pending, counted before `limit`: a sentence is done when
                # the last of them is made.
                left = Counter(s["id"] for _, s, _ in p.pending)
                work.append((p.chapter, p.done, pending, p.redo, left))
        pending_words = sum(part_words(s, part) for _, _, pending, _, _ in work for _, s, part in pending)
        pending_count = sum(len(pending) for _, _, pending, _, _ in work)
        text = f"{run_done}/{run_total} sentences done; {pending_count} to narrate, {pending_words:,} words"
        if waiting:
            text += f"; {waiting} chapter{'s' if waiting > 1 else ''} wait{'' if waiting > 1 else 's'} for speakers"
        report("plan", text, {"run_done": run_done, "run_total": run_total, "pending": pending_count,
                              "pending_words": pending_words, **({"waiting": waiting} if waiting else {})})
        if not work:
            return 0

        voices = load_voices(book_dir, {part.voice["narrator_hash"]: part.voice
                                        for _, _, pending, _, _ in work for _, _, part in pending}.values(),
                             record, wav)
        guard(elite_running, pause_requested)
        tts = open_engine()
        runs = JsonLines(os.path.join(runs_dir(book_dir), utc_stamp(wallclock(), "%Y%m%dT%H%M%SZ") + ".jsonl"))
        made = words = 0
        audio_s = 0.0
        started = None
        rate = known_rate(book_dir, b["chapters"])
        for c, chapter_done, pending, redo, left in work:
            folder = os.path.join(work_dir(book_dir), c["id"])
            log = JsonLines(os.path.join(folder, DONE))
            chapter_total = sum(len(p["sentences"]) for p in c["paragraphs"])
            for group, seed in groups(pending, batch, redo):
                guard(elite_running, pause_requested)
                keep(book_dir)
                spoken = [part for _, _, part in group if speakable(part.text)]
                if not spoken and rate is None:
                    continue
                if started is None:
                    started = clock()
                t = clock()
                g = (tts.generate([part.text for part in spoken], seed,
                                  [voices[part.voice["narrator_hash"]] for part in spoken]) if spoken else None)
                make_s = clock() - t
                memory = tts.memory() if spoken else {}
                if g is not None:
                    if len(g.clips) != len(spoken):
                        raise RuntimeError(f"the engine returned {len(g.clips)} clips for {len(spoken)} parts")
                    rate = g.sample_rate
                made_clips = iter(zip(g.clips, g.frames, strict=True) if g is not None else [])
                finished = 0
                for _, s, part in group:
                    silent = not speakable(part.text)
                    clip, frames = (silence(rate), None) if silent else next(made_clips)
                    named = {"clip": f"{part.id}.{seed}.{writer.extension}"} if part.id in redo else {}
                    atomic.write(clip_path(folder, part.id, named, writer.extension),
                                 lambda f, clip=clip: writer.write(f, clip, rate))
                    done = {"id": part.id, **parts.stamp(part),
                            "samples": len(clip), "sample_rate": rate, "seed": seed,
                            "batch": 0 if silent else g.together, "made_at": utc_stamp(wallclock()),
                            **({"silent": True} if silent else {}), **named}
                    log.append(done)
                    audio_s += len(clip) / rate
                    if not silent and engine.at_limit(len(clip), frames, rate):
                        JsonLines(os.path.join(folder, REDO)).append(redo_line(part.id, done, wallclock))
                        limit_s = frames / engine.FRAME_RATE
                        report("capped", f"{part.id}: reached the {limit_s:g} s limit; flagged",
                               {"id": part.id, "limit_s": limit_s})
                    else:
                        left[s["id"]] -= 1
                        finished += not left[s["id"]]
                made += len(group)
                words += sum(part_words(s, part) for _, s, part in group)
                chapter_done += finished
                run_done += finished
                elapsed = max(clock() - started, 1e-9)
                now = wallclock()
                remaining = pending_words - words
                wps = words / elapsed
                finish = now + remaining / wps if wps else now
                line = {"at": utc_stamp(now), "chapter": c["id"], "title": c["title"],
                        "first": group[0][2].id, "last": group[-1][2].id, "sentences": len(group),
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
