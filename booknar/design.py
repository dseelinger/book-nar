"""Designs voice candidates for a book into `<book>/narrator/candidates/`, and makes one the narrator.

A candidate is `<seed>.wav`, 16-bit mono PCM, then `<seed>.json` beside it, each written through a
temporary file and a rename. The JSON records the description, reference line, language, seed and
model and the WAV's SHA-256, and, for a candidate made for a character, its cast ID as `character`.
A candidate exists when its JSON does and the WAV's SHA-256 matches it; a design run makes only the
seeds that do not exist. Each seed is one model call with that seed set.

A candidate cut from a sound file (`add_recording`) has no words: its `ref_text`, `model` and
`language` are "", its `description` names the file and the start time, and `file` and `start_s`
hold them. One recorded from what Windows played (`add_recorded`) is the same, with the description
"Recorded from Windows" and the date and time, and no `file` or `start_s`. It is narrated from its speaker embedding alone (see `engine.QwenEngine.prompt`).
"""

import array
import hashlib
import io
import json
import os
import re
import sys
import time
import wave
from typing import NamedTuple

from booknar import atomic, book, cast, clips, narration, narrator, parts, recording

FORMAT = "booknar-candidate"
VERSION = 1
FOLDER = "candidates"
LANGUAGES = ("English", "Chinese", "German", "Italian", "Portuguese", "Spanish", "Japanese", "Korean",
             "French", "Russian")
MAX_CANDIDATES = 8
MAX_TEXT = 2000
LINE_WORDS = range(10, 21)
FILE_NAME = re.compile(r"^(\d+)\.(?:wav|json)$")


class DesignError(ValueError):
    pass


def folder(book_dir):
    return os.path.join(book_dir, narrator.FOLDER, FOLDER)


def wav_path(book_dir, seed):
    return os.path.join(folder(book_dir), f"{seed}.wav")


def json_path(book_dir, seed):
    return os.path.join(folder(book_dir), f"{seed}.json")


def model_name(path):
    """The model's name for a folder: `X` for a Hugging Face cache snapshot of `models--Qwen--X`,
    otherwise the folder's own name."""
    parts = os.path.normpath(path).replace("\\", "/").split("/")
    for part in reversed(parts):
        if part.startswith("models--"):
            return part.split("--")[-1]
    return parts[-1]


def check(description, ref_text, language, count, blank=False):
    """`(description, ref_text)` stripped. Raises DesignError unless the settings can be designed. With
    `blank`, a description that is None or empty, for the language model to write, is given as ""."""
    if blank and (description is None or isinstance(description, str) and not description.strip()):
        description = ""
    elif not isinstance(description, str) or not description.strip():
        raise DesignError("give a description of the voice")
    if not isinstance(ref_text, str) or not ref_text.strip():
        raise DesignError("give a reference line for the voice to read")
    if len(description) > MAX_TEXT or len(ref_text) > MAX_TEXT:
        raise DesignError(f"the description and the reference line are at most {MAX_TEXT:,} characters")
    if "\n" in ref_text.strip() or "\r" in ref_text.strip():
        raise DesignError("the reference line is one line")
    if language not in LANGUAGES:
        raise DesignError(f"the language must be one of {', '.join(LANGUAGES)}")
    if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= MAX_CANDIDATES:
        raise DesignError(f"the number of candidates must be 1 to {MAX_CANDIDATES}")
    return description.strip(), ref_text.strip()


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def read(book_dir, seed):
    """The candidate's record, or None when it does not exist or its WAV does not match it."""
    try:
        with open(json_path(book_dir, seed), encoding="utf-8") as f:
            record = json.load(f)
        if not isinstance(record, dict) or record.get("format") != FORMAT or record.get("seed") != seed:
            return None
        if sha256_file(wav_path(book_dir, seed)) != record.get("wav_sha256"):
            return None
    except (FileNotFoundError, ValueError):
        return None
    return record


def used_seeds(book_dir):
    """Every seed with a WAV or JSON file in the candidates folder, whole or not."""
    try:
        names = os.listdir(folder(book_dir))
    except FileNotFoundError:
        return set()
    return {int(m.group(1)) for m in map(FILE_NAME.match, names) if m}


def candidates(book_dir):
    """Every candidate's record, by seed."""
    return [r for r in (read(book_dir, seed) for seed in sorted(used_seeds(book_dir))) if r is not None]


def wav_bytes(clip, sample_rate):
    f = io.BytesIO()
    clips.WavWriter().write(f, clip, sample_rate)
    return f.getvalue()


class Samples(NamedTuple):
    """Candidates to make from one description, one per seed, for a cast ID or None, the narrator."""
    description: str
    ref_text: str
    seeds: list
    character: str | None = None


def missing(book_dir, samples):
    """Whether a seed of `samples`, a list of `Samples`, has no candidate."""
    return any(read(book_dir, seed) is None for s in samples for seed in s.seeds)


def design(book_dir, *, description, ref_text, seeds, character=None, **options):
    """`design_all` for one `Samples`."""
    return design_all(book_dir, [Samples(description, ref_text, seeds, character)], **options)


def design_all(book_dir, samples, *, open_designer, language, model, elite_running, pause_requested=None,
               report=None, wallclock=time.time):
    """Makes the candidates of `samples`, a list of `Samples`, that do not exist. Returns the number made.

    `open_designer()` is called once, and only when there is one to make. `elite_running()` and
    `pause_requested()` are checked before that and before each candidate, as in `narration.narrate`.
    `report(kind, text, record)` receives a `"plan"` message and a `"candidate"` message for each
    candidate made. Raises DesignError when a seed is taken by a candidate with other settings.
    """
    if report is None:
        def report(kind, text, record):
            print(text, flush=True)
    seeds = [seed for s in samples for seed in s.seeds]
    if any(not s.seeds for s in samples) or len(set(seeds)) != len(seeds) or \
            any(isinstance(s, bool) or not isinstance(s, int) or s < 0 for s in seeds):
        raise DesignError("the seeds must be distinct whole numbers")
    if not os.path.isfile(os.path.join(book_dir, book.FILE)):
        raise DesignError(f"{book_dir}: no {book.FILE}; import the book first")
    pending = []  # (seed, settings)
    for s in samples:
        description, ref_text = check(s.description, s.ref_text, language, 1)
        settings = {"description": description, "ref_text": ref_text, "language": language, "model": model}
        for seed in s.seeds:
            record = read(book_dir, seed)
            if record is None:
                pending.append((seed, settings if s.character is None else dict(settings, character=s.character)))
            elif record.get("character") != s.character or any(record.get(k) != v for k, v in settings.items()):
                raise DesignError(f"candidate {seed} already exists with other settings")
    total = len(seeds)
    done = total - len(pending)
    report("plan", f"{done}/{total} candidates done; {len(pending)} to design",
           {"run_done": done, "run_total": total, "pending": len(pending)})
    if not pending:
        return 0
    narration.guard(elite_running, pause_requested)
    designer = open_designer()
    for seed, settings in pending:
        narration.guard(elite_running, pause_requested)
        clip, sample_rate = designer.design(settings["ref_text"], settings["description"], language, seed)
        data = wav_bytes(clip, sample_rate)
        narration.keep(book_dir)
        atomic.write_bytes(wav_path(book_dir, seed), data)
        record = {"format": FORMAT, "version": VERSION, "seed": seed, **settings,
                  "wav": f"{seed}.wav", "wav_sha256": hashlib.sha256(data).hexdigest(),
                  "samples": len(clip), "sample_rate": sample_rate,
                  "made_at": narration.utc_stamp(wallclock())}
        atomic.write_json(json_path(book_dir, seed), record)
        done += 1
        report("candidate", f"candidate {seed}: {len(clip) / sample_rate:.2f} s ({done}/{total})",
               dict(record, run_done=done, run_total=total, **designer.memory()))
    return len(pending)


def pcm_wav_bytes(pcm, sample_rate):
    """A mono 16-bit WAV of `pcm`, an `array("h")`."""
    if sys.byteorder == "big":
        pcm = array.array("h", pcm)
        pcm.byteswap()
    f = io.BytesIO()
    with wave.open(f, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm.tobytes())
    return f.getvalue()


def add_recording(book_dir, seed, pcm, sample_rate, *, file, start_s, character=None, wallclock=time.time):
    """Makes candidate `seed` from `pcm`, 16-bit mono samples cut from the sound file called `file` at
    `start_s` seconds, for the cast ID `character` or the narrator; returns its record. The caller
    gives a seed that no candidate and no queued job uses."""
    return _add_wordless(book_dir, seed, pcm, sample_rate, f"{file} at {recording.clock(start_s)}",
                         {"file": file, "start_s": start_s}, character, wallclock)


def recorded_description(when):
    """"Recorded from Windows" with the local date and time of `when`, a Unix time."""
    t = time.localtime(when)
    hour = t.tm_hour % 12 or 12
    return (f"Recorded from Windows, {time.strftime('%B', t)} {t.tm_mday}, {t.tm_year}, "
            f"{hour}:{t.tm_min:02d} {'AM' if t.tm_hour < 12 else 'PM'}")


def add_recorded(book_dir, seed, pcm, sample_rate, *, character=None, wallclock=time.time):
    """Makes candidate `seed` from `pcm`, 16-bit mono samples recorded from what Windows played, for the
    cast ID `character` or the narrator; returns its record. The caller gives a seed that no candidate
    and no queued job uses."""
    return _add_wordless(book_dir, seed, pcm, sample_rate, recorded_description(wallclock()), {}, character,
                         wallclock)


def _add_wordless(book_dir, seed, pcm, sample_rate, description, fields, character, wallclock):
    if not os.path.isfile(os.path.join(book_dir, book.FILE)):
        raise DesignError(f"{book_dir}: no {book.FILE}; import the book first")
    if seed in used_seeds(book_dir):
        raise DesignError(f"candidate {seed} already exists")
    data = pcm_wav_bytes(pcm, sample_rate)
    atomic.write_bytes(wav_path(book_dir, seed), data)
    record = {"format": FORMAT, "version": VERSION, "seed": seed,
              "description": description, "ref_text": "", "language": "", "model": "", **fields}
    if character is not None:
        record["character"] = character
    record.update({"wav": f"{seed}.wav", "wav_sha256": hashlib.sha256(data).hexdigest(), "samples": len(pcm),
                   "sample_rate": sample_rate, "made_at": narration.utc_stamp(wallclock())})
    atomic.write_json(json_path(book_dir, seed), record)
    return record


def current_narrator(book_dir):
    """The book's `narrator.json`, or None when it has none."""
    try:
        with open(os.path.join(book_dir, narrator.FOLDER, narrator.FILE), encoding="utf-8") as f:
            record = json.load(f)
    except FileNotFoundError:
        return None
    return record if isinstance(record, dict) else None


def done_counts(book_dir, voice, front_matter=True):
    """`(done, in_voice)`: how many of the book's sentences are done, `voice` being the book's
    narrator, and how many of those have a part in that voice. `front_matter` False leaves out the
    front matter chapters."""
    b = narration.load_book(book_dir)
    extension = clips.FlacWriter.extension
    resolver = parts.Resolver(book_dir, voice)
    done_n = in_voice = 0
    folder = narration.work_dir(book_dir)
    for c in b["chapters"]:
        if c["front_matter"] and not front_matter:
            continue
        work = os.path.join(folder, c["id"])
        done = narration.read_done(os.path.join(work, narration.DONE))
        for _, wanted in resolver.chapter(c).sentences:
            if narration.done_records(work, wanted, done, extension) is not None:
                done_n += 1
                in_voice += any(p.voice["narrator_hash"] == voice["narrator_hash"] for p in wanted)
    return done_n, in_voice


def done_count(book_dir, voice, front_matter=True):
    """How many of the book's sentences are done, `voice` being the book's narrator; `front_matter`
    False leaves out the front matter chapters."""
    return done_counts(book_dir, voice, front_matter)[0]


def candidate_hash(record):
    return narrator.narrator_hash(record["wav_sha256"], record["ref_text"])


def regenerated_by(book_dir, narrator_sha):
    """How many sentences would be generated again if the narrator whose hash is `narrator_sha` became
    the book's: the done sentences with a part in the current narrator's voice, or none when that is
    the current one."""
    current = current_narrator(book_dir)
    if current is None or current.get("narrator_hash") == narrator_sha:
        return 0
    return done_counts(book_dir, current)[1]


def regenerated(book_dir, seed):
    """`regenerated_by` for candidate `seed`."""
    record = read(book_dir, seed)
    if record is None:
        raise DesignError(f"no candidate {seed}")
    return regenerated_by(book_dir, candidate_hash(record))


def sample_lines(book_dir):
    """`{"id", "chapter", "text"}` for every sentence of 10 to 20 words outside front matter, in book
    order; `chapter` is the chapter's number."""
    return [{"id": s["id"], "chapter": n, "text": s["text"]}
            for n, c in enumerate(narration.load_book(book_dir)["chapters"]) if not c["front_matter"]
            for p in c["paragraphs"] for s in p["sentences"]
            if s["words"] in LINE_WORDS and len(s["text"]) <= MAX_TEXT]


def choose(book_dir, seed):
    """Makes candidate `seed` the book's narrator, as `voice import` does; returns `narrator.json`'s object.

    Holds the book's narration lock while it does, so no narration starts on a half-written narrator.
    Raises `narration.Held` while another handle holds it.
    """
    record = read(book_dir, seed)
    if record is None:
        raise DesignError(f"no candidate {seed}")
    with narration.holding(book_dir):
        return narrator.import_voice(book_dir, wav_path(book_dir, seed), ref_text=record["ref_text"],
                                     description=record["description"], seed=seed, model=record["model"])


def view(book_dir):
    """The Voice page's data: the current narrator, how many sentences are done with it, how many of
    those another narrator would generate again (`again`), every candidate made for the narrator with
    its length, whether it is the narrator, and how many sentences choosing it would generate again,
    and `description`, the language model's description of the narrator's voice, or None."""
    current = current_narrator(book_dir)
    current_sha = current.get("narrator_hash") if current else None
    done, again = done_counts(book_dir, current) if current_sha else (0, 0)
    shown = []
    for r in candidates(book_dir):
        if r.get("character") is not None:
            continue
        is_current = candidate_hash(r) == current_sha
        shown.append({"seed": r["seed"], "description": r["description"], "ref_text": r["ref_text"],
                      "language": r["language"], "model": r["model"], "made_at": r.get("made_at"),
                      "duration_s": round(r["samples"] / r["sample_rate"], 2), "current": is_current,
                      "regenerate": 0 if is_current else again, "file": r.get("file"),
                      "start_s": r.get("start_s")})
    narrator_view = None
    if current:
        narrator_view = {k: current.get(k) for k in ("description", "ref_text", "seed", "model")}
    described = cast.read_description(book_dir, cast.NARRATOR)
    return {"narrator": narrator_view, "done": done, "again": again, "candidates": shown,
            "description": described["description"] if described else None, "languages": list(LANGUAGES)}
