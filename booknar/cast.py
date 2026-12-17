"""A book's cast: who speaks its quotations and its narration, and in which voice.

Files in the book's folder:

- `cast.json`: whether speakers are on, and the characters. Each character has an ID given once from
  `next_id`, a name, the aliases a proposed name is matched against, and its voices, each from the
  paragraph it starts at (`null` is the start of the book). The optional `removed` lists, by
  `name_key`, the names taken off the cast that Gemma's proposals still use. The optional `refused`
  lists the `[main name, other name]` pairs, each by `name_key`, that the maintainer answered No to
  when grouping proposed them as one person. Written only by the functions here.
- `voices/<voice hash>.wav` and `voices/<voice hash>.json`: a character's reference clip and its
  record, with the fields of `narrator.json`. The voice hash is `narrator.narrator_hash`.
- `descriptions/<character id>.json`: the language model's description of a character's voice and the
  line its samples read, written by `describe.py`. `descriptions/narrator.json` (`NARRATOR`) is the
  same for the book's narrator.
- `speakers/<chapter id>.json`: the speaker stage's proposals for a chapter.
- `speakers/groups.json`: the names the speaker stage found to mean one person (see `grouping.py`).
- `speakers/assigned.jsonl`: the maintainer's line assignments and narrator marks. The last line for
  an ID wins; a winning line whose `paragraph_sha` no longer matches its paragraph is ignored.

Paragraph IDs have fixed-width numbers, so as strings they sort in book order.
"""

import hashlib
import json
import os
import threading
import time

from booknar import atomic, narration, narrator, quotes

FORMAT = "booknar-cast"
VERSION = 1
FILE = "cast.json"
VOICES = "voices"
SPEAKERS = "speakers"
SPEAKERS_FORMAT = "booknar-speakers"
SPEAKERS_VERSION = 1
ASSIGNED = "assigned.jsonl"
DESCRIPTIONS = "descriptions"
DESCRIPTION_FORMAT = "booknar-description"
DESCRIPTION_VERSION = 1
NARRATOR = "narrator"  # the book's narrator, where a character ID is expected

_writing = threading.Lock()  # held while `cast.json` is read and written back


class CastError(ValueError):
    pass


class Unknown(CastError):
    """The book or its cast has no such character, paragraph or quotation."""


def path(book_dir):
    return os.path.join(book_dir, FILE)


def speakers_path(book_dir, chapter_id):
    return os.path.join(book_dir, SPEAKERS, f"{chapter_id}.json")


def assigned_path(book_dir):
    return os.path.join(book_dir, SPEAKERS, ASSIGNED)


def description_path(book_dir, character_id):
    return os.path.join(book_dir, DESCRIPTIONS, f"{character_id}.json")


def name_key(name):
    """`name` case-folded, with each run of whitespace as one space."""
    return " ".join(name.split()).casefold()


def read(book_dir):
    """`cast.json`'s object, or None when the book has none. Raises CastError when it is not a
    version 1 cast."""
    try:
        with open(path(book_dir), encoding="utf-8") as f:
            cast = json.load(f)
    except FileNotFoundError:
        return None
    except ValueError as e:
        raise CastError(f"{path(book_dir)}: {e}") from None
    if not _valid(cast):
        raise CastError(f"{path(book_dir)}: not a {FORMAT} version {VERSION} file")
    return cast


def _valid(cast):
    if not (isinstance(cast, dict) and cast.get("format") == FORMAT and cast.get("version") == VERSION
            and isinstance(cast.get("speakers"), bool) and isinstance(cast.get("next_id"), int)
            and isinstance(cast.get("characters"), list)
            and (cast.get("removed") is None
                 or (isinstance(cast["removed"], list) and all(isinstance(n, str) for n in cast["removed"])))
            and (cast.get("refused") is None
                 or (isinstance(cast["refused"], list)
                     and all(isinstance(pair, list) and len(pair) == 2 and all(isinstance(n, str) for n in pair)
                             for pair in cast["refused"])))):
        return False
    for c in cast["characters"]:
        if not (isinstance(c, dict) and isinstance(c.get("id"), str) and isinstance(c.get("name"), str)
                and isinstance(c.get("aliases"), list) and all(isinstance(a, str) for a in c["aliases"])
                and isinstance(c.get("voices"), list)):
            return False
        for v in c["voices"]:
            if not (isinstance(v, dict) and isinstance(v.get("voice"), str)
                    and (v.get("from") is None or isinstance(v.get("from"), str))):
                return False
    return True


def is_removed(cast, name):
    """True when `cast`, a `read` result or None, lists `name` as removed."""
    return cast is not None and name_key(name) in cast.get("removed", ())


def is_label(name):
    """True when `name` has no capital letter, such as "the daughter": a label that can mean another
    person in another chapter."""
    return not any(char.isupper() for char in name)


def is_refused(cast, main_names, name):
    """True when `cast`, a `read` result or None, has a refusal of `name` under any of `main_names`."""
    if cast is None:
        return False
    refused = {tuple(pair) for pair in cast.get("refused", ())}
    return any((name_key(main), name_key(name)) in refused for main in main_names)


def is_on(cast):
    """True when `cast`, a `read` result, has speakers turned on."""
    return cast is not None and cast["speakers"]


def character(cast, character_id):
    """The character with ID `character_id`, or None."""
    return next((c for c in cast["characters"] if c["id"] == character_id), None)


def by_name(cast, name):
    """The character that has `name` as an alias, or None; `cast` may be None."""
    if cast is None or not isinstance(name, str):
        return None
    key = name_key(name)
    return next((c for c in cast["characters"] if any(name_key(a) == key for a in c["aliases"])), None)


def speaker_key(cast, name):
    """A key that is equal for two names that mean one speaker: the character's when one has the
    name, else the name's."""
    found = by_name(cast, name)
    return ("name", name_key(name)) if found is None else ("character", found["id"])


def names_of(cast, name):
    """`name` and every other name of the character that has it."""
    found = by_name(cast, name)
    return [name] if found is None else [name, found["name"], *found["aliases"]]


def voice_at(character, paragraph_id):
    """The hash of the character's voice at the paragraph, or None when it has none there."""
    found = None
    for v in character["voices"]:
        if v["from"] is None or v["from"] <= paragraph_id:
            found = v["voice"]
    return found


def read_voice(book_dir, voice_hash):
    """`voices/<voice_hash>.json`'s object. Raises CastError when it is missing or names another voice."""
    file = os.path.join(book_dir, VOICES, f"{voice_hash}.json")
    try:
        with open(file, encoding="utf-8") as f:
            record = json.load(f)
    except (FileNotFoundError, ValueError) as e:
        raise CastError(f"{file}: {e}") from None
    if not isinstance(record, dict) or record.get("narrator_hash") != voice_hash:
        raise CastError(f"{file}: not the record of voice {voice_hash}")
    return record


def read_speakers(book_dir, chapter):
    """The chapter's `speakers/<chapter id>.json` object while it was made from the chapter's
    current text, else None."""
    try:
        with open(speakers_path(book_dir, chapter["id"]), encoding="utf-8") as f:
            record = json.load(f)
    except (FileNotFoundError, ValueError):
        return None
    if not (isinstance(record, dict) and record.get("format") == SPEAKERS_FORMAT
            and record.get("version") == SPEAKERS_VERSION and record.get("chapter") == chapter["id"]
            and record.get("chapter_sha") == chapter["sha256"]
            and isinstance(record.get("lines"), dict) and isinstance(record.get("narrators"), list)):
        return None
    return record


def read_description(book_dir, character_id):
    """`descriptions/<character_id>.json`'s object, or None when there is none that can be read."""
    try:
        with open(description_path(book_dir, character_id), encoding="utf-8") as f:
            record = json.load(f)
    except (FileNotFoundError, ValueError):
        return None
    if not (isinstance(record, dict) and record.get("format") == DESCRIPTION_FORMAT
            and record.get("version") == DESCRIPTION_VERSION and record.get("character") == character_id
            and isinstance(record.get("description"), str) and isinstance(record.get("ref_text"), str)):
        return None
    return record


def read_assigned(book_dir):
    """The last line of `speakers/assigned.jsonl` for each ID."""
    return narration.read_done(assigned_path(book_dir))


def current(assigned, item_id, paragraph, kind=None):
    """The assignment of `item_id` in `assigned` when it is of `kind` (None for a line, "narrator"
    for a mark) and was made on `paragraph`'s current text, else None."""
    record = assigned.get(item_id)
    if record is None or record.get("kind") != kind or record.get("paragraph_sha") != paragraph["sha256"]:
        return None
    return record


def _new():
    return {"format": FORMAT, "version": VERSION, "speakers": False, "next_id": 1, "characters": []}


def _read_or_new(book_dir):
    cast = read(book_dir)
    return _new() if cast is None else cast


def _write(book_dir, cast):
    atomic.write_json(path(book_dir), cast)


def _require(cast, character_id):
    found = None if cast is None else character(cast, character_id)
    if found is None:
        raise Unknown(f"the cast has no character {character_id!r}")
    return found


def _check_names(cast, names, owner=None):
    for name in names:
        if not isinstance(name, str) or not name.strip():
            raise CastError("a name is empty")
        other = by_name(cast, name)
        if other is not None and other is not owner:
            raise CastError(f"{name!r} is already a name of {other['id']} ({other['name']})")


def set_speakers(book_dir, on):
    """Turns the book's speakers on or off. Holds the book's narration lock; raises `narration.Held`
    while another handle holds it."""
    narration.load_book(book_dir)
    with narration.holding(book_dir), _writing:
        cast = _read_or_new(book_dir)
        cast["speakers"] = bool(on)
        _write(book_dir, cast)


def add_character(book_dir, name, aliases=None):
    """Adds a character named `name` whose aliases are `aliases`, `[name]` when None; returns its ID.
    Raises CastError when an alias is another character's."""
    narration.load_book(book_dir)
    aliases = [name] if aliases is None else list(aliases)
    with _writing:
        cast = _read_or_new(book_dir)
        if not isinstance(name, str) or not name.strip():
            raise CastError("a character's name is empty")
        _check_names(cast, aliases)
        _restore(cast, [name, *aliases])
        cid = f"k{cast['next_id']}"
        cast["next_id"] += 1
        cast["characters"].append({"id": cid, "name": name, "aliases": aliases, "voices": []})
        _write(book_dir, cast)
    return cid


def add_name(book_dir, character_id, name):
    """Adds `name` to the character's aliases. Raises CastError when it is another character's."""
    with _writing:
        cast = _read_or_new(book_dir)
        found = _require(cast, character_id)
        _check_names(cast, [name], owner=found)
        if _restore(cast, [name]):
            _write(book_dir, cast)
        if all(name_key(a) != name_key(name) for a in found["aliases"]):
            found["aliases"].append(name)
            _write(book_dir, cast)


def _restore(cast, names):
    """Takes `names` off `cast`'s removed list; True when it changed."""
    keys = {name_key(n) for n in names}
    before = cast.get("removed", [])
    kept = [n for n in before if n not in keys]
    if len(kept) == len(before):
        return False
    cast["removed"] = kept
    return True


def refuse(book_dir, main, names):
    """Records that each of `names` is not another name of `main`."""
    with _writing:
        cast = _read_or_new(book_dir)
        refused = cast.setdefault("refused", [])
        for name in names:
            pair = [name_key(main), name_key(name)]
            if pair not in refused:
                refused.append(pair)
        _write(book_dir, cast)


def remove(book_dir, character_id=None, name=None, wallclock=time.time):
    """Removes the character, or the name that no character has, from the cast: the narrator reads
    its lines from then on. The character's current line assignments and narrator marks are
    reassigned to `NARRATOR`, then its names are listed as removed and it is dropped. Holds the book's
    narration lock; raises `narration.Held` while another handle holds it, `Unknown` for a character
    the cast lacks and `CastError` for a name a character has or one that is empty."""
    b = narration.load_book(book_dir)
    shas = {p["id"]: p["sha256"] for c in b["chapters"] for p in c["paragraphs"]}
    with narration.holding(book_dir), _writing:
        cast = _read_or_new(book_dir)
        if character_id is not None:
            found = _require(cast, character_id)
            names = [found["name"], *found["aliases"]]
        elif isinstance(name, str) and name.strip():
            other = by_name(cast, name)
            if other is not None:
                raise CastError(f"{name!r} is a name of {other['id']} ({other['name']}); remove the character")
            found, names = None, [name]
        else:
            raise CastError("a name is empty")
        if found is not None:
            log = narration.JsonLines(assigned_path(book_dir))
            for record in read_assigned(book_dir).values():
                item = str(record.get("id"))
                paragraph = item if record.get("kind") == "narrator" else item.rpartition(".")[0]
                if record.get("character") == character_id and shas.get(paragraph) == record.get("paragraph_sha"):
                    log.append(dict(record, character=NARRATOR, at=narration.utc_stamp(wallclock())))
            cast["characters"].remove(found)
        removed = cast.setdefault("removed", [])
        removed += [k for k in dict.fromkeys(name_key(n) for n in names) if k not in removed]
        _write(book_dir, cast)


def give_voice(book_dir, character_id, wav, *, ref_text, description, seed, model, start=None, refuse=None):
    """Gives the character the voice of the clip `wav` from paragraph `start` (None: the start of the
    book), replacing any voice it had from there. Writes `voices/<voice hash>.wav` and `.json`, then
    `cast.json`; returns the voice hash. Holds the book's narration lock; raises `narration.Held` while
    another handle holds it.

    `refuse(character, voice hash)` is called while nothing else can write `cast.json`. When it
    returns true, nothing is written and the result is None."""
    if start is not None:
        check_paragraph(book_dir, start)
    narrator.check(wav, ref_text)
    with open(wav, "rb") as f:
        wav_sha256 = hashlib.file_digest(f, "sha256").hexdigest()
    voice_hash = narrator.narrator_hash(wav_sha256, ref_text)
    folder = os.path.join(book_dir, VOICES)
    with narration.holding(book_dir), _writing:
        cast = read(book_dir)
        found = _require(cast, character_id)
        if refuse is not None and refuse(found, voice_hash):
            return None
        if atomic.copy(wav, os.path.join(folder, f"{voice_hash}.wav")) != wav_sha256:
            raise CastError(f"{wav} changed while it was copied; nothing was given")
        atomic.write_json(os.path.join(folder, f"{voice_hash}.json"),
                          narrator.record(f"{voice_hash}.wav", wav_sha256, ref_text=ref_text,
                                          description=description, seed=seed, model=model))
        found["voices"] = with_voice(found["voices"], voice_hash, start)
        _write(book_dir, cast)
    return voice_hash


def with_voice(voices, voice_hash, start):
    """A character's `voices` with `voice_hash` from paragraph `start`, in paragraph order."""
    result = [v for v in voices if v["from"] != start] + [{"from": start, "voice": voice_hash}]
    return sorted(result, key=lambda v: (v["from"] is not None, v["from"] or ""))


def assign_line(book_dir, quotation_id, character_id, wallclock=time.time):
    """Records that the character, or `NARRATOR`, speaks the quotation. A line assigned to `NARRATOR`
    is read in the narration voice at its paragraph."""
    assign_lines(book_dir, [quotation_id], character_id, wallclock)


def assign_lines(book_dir, quotation_ids, character_id, wallclock=time.time):
    """`assign_line` for each of `quotation_ids`; none is recorded unless the book has them all."""
    b = narration.load_book(book_dir)
    found = []
    for quotation_id in quotation_ids:
        if not isinstance(quotation_id, str):
            raise Unknown(f"the book has no quotation {quotation_id!r}")
        paragraph = _paragraph(b, quotation_id.rpartition(".")[0])
        if quotation_id not in {q.id for q in quotes.parse(paragraph).quotations}:
            raise Unknown(f"the book has no quotation {quotation_id!r}")
        found.append((quotation_id, paragraph))
    _check_speaker(book_dir, character_id)
    log = narration.JsonLines(assigned_path(book_dir))
    for quotation_id, paragraph in found:
        log.append({"id": quotation_id, "paragraph_sha": paragraph["sha256"], "character": character_id,
                    "at": narration.utc_stamp(wallclock())})


def mark_narrator(book_dir, paragraph_id, character_id, wallclock=time.time):
    """Makes the character, or `NARRATOR` for the book's narrator, narrate from the paragraph to the
    next mark or the end of its chapter."""
    paragraph = _paragraph(narration.load_book(book_dir), paragraph_id)
    _check_speaker(book_dir, character_id)
    narration.JsonLines(assigned_path(book_dir)).append(
        {"id": paragraph_id, "kind": "narrator", "paragraph_sha": paragraph["sha256"],
         "character": character_id, "at": narration.utc_stamp(wallclock())})


def _check_speaker(book_dir, character_id):
    if character_id == NARRATOR:
        return
    _require(read(book_dir), character_id)


def check_paragraph(book_dir, paragraph_id):
    """Raises `Unknown` unless the book has the paragraph."""
    _paragraph(narration.load_book(book_dir), paragraph_id)


def _paragraph(b, paragraph_id):
    chapter_id = paragraph_id.split(".", 1)[0] if isinstance(paragraph_id, str) else None
    for c in b["chapters"]:
        if c["id"] == chapter_id:
            for p in c["paragraphs"]:
                if p["id"] == paragraph_id:
                    return p
    raise Unknown(f"the book has no paragraph {paragraph_id!r}")
