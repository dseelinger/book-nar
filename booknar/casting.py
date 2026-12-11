"""The Speakers page's data, and how many parts a change to a book's cast would generate again."""

import copy
import os
from collections import Counter

from booknar import cast, clips, design, narration, parts, quotes

NO_VOICE = {"narrator_hash": None}  # stands for the narrator of a book that has none


def resolver(book_dir, **supposing):
    """A `parts.Resolver` for the book in its own narrator's voice; `supposing` is its keyword
    arguments."""
    return parts.Resolver(book_dir, design.current_narrator(book_dir) or NO_VOICE, **supposing)


def generated_again(book_dir, before, after, chapter_ids=None):
    """`(parts, sentences)` that resolving with `after` instead of `before` would generate again: of
    the sentences with a done part under `before`, the pending parts `after` has beyond those already
    pending, and how many sentences those are in. `chapter_ids` limits the chapters looked at."""
    extension = clips.FlacWriter.extension
    count = sentences = 0
    for c in narration.load_book(book_dir)["chapters"]:
        if chapter_ids is not None and c["id"] not in chapter_ids:
            continue
        folder = os.path.join(book_dir, narration.WORK, c["id"])
        done = narration.read_done(os.path.join(folder, narration.DONE))
        if not done:
            continue

        def pending(wanted):
            return sum(not parts.is_done(p, done.get(p.id),
                                         narration.clip_path(folder, p.id, done.get(p.id), extension))
                       for p in wanted)

        for (_, old), (_, new) in zip(before.chapter(c).sentences, after.chapter(c).sentences, strict=True):
            missing = pending(old)
            if missing < len(old):
                more = max(0, pending(new) - missing)
                count += more
                sentences += more > 0
    return count, sentences


def again_without_speakers(book_dir):
    """How many sentences turning the book's speakers off would generate again."""
    before = resolver(book_dir)
    if not cast.is_on(before.stored):
        return 0
    after = resolver(book_dir, stored=dict(before.stored, speakers=False))
    return generated_again(book_dir, before, after)[1]


def again_with_voice(book_dir, character_id, voice_hash, start):
    """How many parts giving the character the voice `voice_hash` from paragraph `start` would
    generate again. Raises `cast.Unknown` when the cast has no such character."""
    before = resolver(book_dir)
    stored = copy.deepcopy(before.stored)
    found = None if stored is None else cast.character(stored, character_id)
    if found is None:
        raise cast.Unknown(f"the cast has no character {character_id!r}")
    found["voices"] = cast.with_voice(found["voices"], voice_hash, start)
    after = resolver(book_dir, stored=stored, voices=[{"narrator_hash": voice_hash}])
    return generated_again(book_dir, before, after)[0]


def unattributed(found, chapter):
    """The IDs of the chapter's quotations with no proposed or assigned speaker, `found` being a
    `parts.Resolver`. A chapter with no current `speakers/` file has none."""
    return [line["id"] for line in found.lines(chapter) if line["state"] == "unattributed"]


def view(book_dir):
    """`{"on", "cast", "chapters", "waiting"}`.

    `cast` is every character, `{"id", "name", "aliases", "lines", "voices"}`, and every proposed
    name that no character has, `{"id": None, "name", "lines", "chapters"}`, most lines first.
    `chapters` is those with a current `speakers/` file: `{"id", "number", "title", "stretches",
    "marks", "unattributed"}`. `waiting` counts the others, front matter left out.
    """
    b = narration.load_book(book_dir)
    found = resolver(book_dir)
    stored = found.stored
    counts = Counter()  # character ID to lines
    unmapped = {}  # name key to {"spellings", "lines", "chapters"}
    chapters = []
    waiting = 0

    def note(name, number, lines=0):
        entry = unmapped.setdefault(cast.name_key(name), {"spellings": Counter(), "lines": 0, "chapters": set()})
        entry["spellings"][name] += 1
        entry["lines"] += lines
        entry["chapters"].add(number)

    for number, c in enumerate(b["chapters"]):
        speakers = cast.read_speakers(book_dir, c)
        if speakers is None:
            waiting += not c["front_matter"]
            continue
        lines = found.lines(c)
        by_id = {line["id"]: line for line in lines}
        for line in lines:
            source = by_id[line["of"]] if line["state"] == "continues" else line
            if source.get("character"):
                counts[source["character"]] += 1
            elif source.get("name"):
                note(source["name"], number, 1)
        for proposal in speakers["lines"].values():
            name = proposal.get("speaker") if isinstance(proposal, dict) else None
            if isinstance(name, str) and cast.by_name(stored, name) is None:
                note(name, number)
        stretches = []
        for start, name, told in found.stretches(c):
            who = cast.by_name(stored, name)
            if who is None and isinstance(name, str):
                note(name, number)
            stretches.append({"from": start, "name": name, "character": who["id"] if who else None, "told": told})
        marks = []
        for p in c["paragraphs"]:
            mark = cast.current(found.assigned(), p["id"], p, kind="narrator")
            if mark is not None:
                marks.append({"from": p["id"], "character": mark.get("character")})
        chapters.append({"id": c["id"], "number": number, "title": c["title"], "stretches": stretches,
                         "marks": marks, "unattributed": sum(line["state"] == "unattributed" for line in lines)})

    rows = [{"id": c["id"], "name": c["name"], "aliases": c["aliases"], "lines": counts[c["id"]],
             "voices": voices_of(book_dir, c)} for c in (stored["characters"] if stored else [])]
    rows += [{"id": None, "name": entry["spellings"].most_common(1)[0][0], "lines": entry["lines"],
              "chapters": sorted(entry["chapters"])} for entry in unmapped.values()]
    rows.sort(key=lambda r: (-r["lines"], r["name"].casefold()))
    return {"on": cast.is_on(stored), "cast": rows, "chapters": chapters, "waiting": waiting}


def voices_of(book_dir, character):
    """`{"from", "voice", "description"}` for each of the character's voices."""
    result = []
    for v in character["voices"]:
        try:
            description = cast.read_voice(book_dir, v["voice"]).get("description")
        except (cast.CastError, OSError):
            description = None
        result.append({"from": v["from"], "voice": v["voice"], "description": description})
    return result


def chapter(book_dir, chapter_id):
    """The book's chapter `chapter_id`. Raises `cast.Unknown` when it has none."""
    for c in narration.load_book(book_dir)["chapters"]:
        if c["id"] == chapter_id:
            return c
    raise cast.Unknown(f"the book has no chapter {chapter_id!r}")


def paragraphs(book_dir, chapter_id):
    """`{"id", "text"}` for each paragraph of the chapter. Raises `cast.Unknown` when there is none."""
    return [{"id": p["id"], "text": _text(p)} for p in chapter(book_dir, chapter_id)["paragraphs"]]


def review(book_dir):
    """The unattributed lines in book order, by chapter: `{"chapters": [{"id", "number", "title",
    "lines"}]}`. A line is `{"id", "before", "text"}`: `before` is the previous paragraph's text or
    None, and `text` the line's own paragraph as `[text, whether it is the line]` pairs."""
    found = resolver(book_dir)
    result = []
    for number, c in enumerate(narration.load_book(book_dir)["chapters"]):
        wanted = set(unattributed(found, c)) if cast.read_speakers(book_dir, c) is not None else set()
        if not wanted:
            continue
        lines = []
        before = None
        for p in c["paragraphs"]:
            parsed = quotes.parse(p)
            lines += [{"id": q.id, "before": before, "text": _marked(parsed, q.id)}
                      for q in parsed.quotations if q.id in wanted]
            before = _text(p)
        result.append({"id": c["id"], "number": number, "title": c["title"], "lines": lines})
    return {"chapters": result}


def _text(paragraph):
    return " ".join(s["text"] for s in paragraph["sentences"])


def _marked(parsed, quotation_id):
    """The paragraph's text as `[text, in the quotation]` pairs."""
    runs = []
    for n, spans in enumerate(parsed.sentences):
        for i, span in enumerate(spans):
            text = f" {span.text}" if n and not i else span.text
            inside = span.quotation == quotation_id
            if runs and runs[-1][1] == inside:
                runs[-1][0] += text
            else:
                runs.append([text, inside])
    return runs


def voice_view(book_dir, character_id):
    """The Voice page's data for a character: it, and the candidates made for it, each `current` when
    the character has that voice. Raises `cast.Unknown` when the cast has no such character."""
    stored = cast.read(book_dir)
    found = None if stored is None else cast.character(stored, character_id)
    if found is None:
        raise cast.Unknown(f"the cast has no character {character_id!r}")
    voices = voices_of(book_dir, found)
    current = {v["voice"] for v in voices}
    candidates = [{"seed": r["seed"], "description": r["description"],
                   "duration_s": round(r["samples"] / r["sample_rate"], 2),
                   "current": design.candidate_hash(r) in current} for r in design.candidates(book_dir)
                  if r.get("character") == character_id]
    return {"character": {"id": found["id"], "name": found["name"], "voices": voices},
            "narrator": None, "done": 0, "candidates": candidates, "languages": list(design.LANGUAGES)}


def offered_voices(book_dir):
    """`(voice, character name, voice hash)` for each voice another book can take from this one: its
    narrator, with `voice` `"narrator"` and no name, and each of its characters' voices, `voice`
    being the hash."""
    offered = []
    record = design.current_narrator(book_dir)
    if record is not None and record.get("narrator_hash"):
        offered.append(("narrator", None, record["narrator_hash"]))
    stored = cast.read(book_dir)
    for c in stored["characters"] if stored else []:
        offered += [(h, c["name"], h) for h in dict.fromkeys(v["voice"] for v in c["voices"])]
    return offered


def voice_clip(book_dir, voice):
    """`(path, record)` of the clip of `voice`: `"narrator"`, or a character voice's hash. Raises
    `cast.Unknown` when the book has no such voice."""
    if voice == "narrator":
        record, wav = narration.load_narrator(book_dir)
        return wav, record
    stored = cast.read(book_dir)
    if not any(v["voice"] == voice for c in (stored["characters"] if stored else []) for v in c["voices"]):
        raise cast.Unknown(f"the book has no voice {voice!r}")
    record = cast.read_voice(book_dir, voice)
    wav = os.path.join(book_dir, cast.VOICES, f"{voice}.wav")
    if narration.file_sha256(wav) != record.get("wav_sha256"):
        raise cast.CastError(f"{wav}: its SHA-256 does not match its record")
    return wav, record
