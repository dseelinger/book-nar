"""The Listen page's data: a book's chapters as its `manifest.json` gives them, which sentences the
page shows as flagged, and who speaks each quotation.

A sentence is shown as flagged while its chapter's file does not hold what a narration run would
make of it: while a redo of one of its parts is outstanding, or the chapter has a file that is not
current and one of its parts is not done, has a clip newer than the chapter's `encoded.json` (written
just after the file), or differs in text or voice from the sentence the manifest lists for that file.
While the chapter waits for its speakers, only an outstanding redo and a newer clip count.

A book that this PC can only play (see `home.play_only`) is shown from the manifest and the audio alone.
No sentence of it is shown as flagged, and a chapter is complete once its file is here, since a sync
may bring the manifest first.
"""

import json
import os

from booknar import cast, encode, home, manifest, narration, quotes


VERSIONS = (1, 2)  # the manifest versions this page reads


class ListenError(ValueError):
    pass


def read_manifest(book_dir):
    path = os.path.join(book_dir, manifest.FILE)
    try:
        with open(path, encoding="utf-8") as f:
            m = json.load(f)
    except FileNotFoundError:
        raise ListenError(f"{book_dir}: no {manifest.FILE} yet; narrate a chapter first") from None
    except ValueError:
        raise ListenError(f"{path}: not JSON") from None
    if not isinstance(m, dict) or m.get("format") != manifest.FORMAT:
        raise ListenError(f"{path}: not a {manifest.FORMAT} file")
    if m.get("version") not in VERSIONS:
        raise ListenError(f"{path}: manifest version {m.get('version')!r}; this version of book-nar reads "
                          f"versions {', '.join(map(str, VERSIONS))}")
    return m


def arrived(book_dir, entry):
    """Whether the manifest's chapter `entry` is complete and its file is here, in the size the manifest
    gives when it gives one."""
    if not entry["complete"]:
        return False
    try:
        size = os.path.getsize(os.path.join(book_dir, entry["file"]))
    except OSError:
        return False
    return entry.get("file_bytes") in (None, size)


def contents(book_dir):
    """`{"title", "author", "chapters"}`: each chapter's number, ID, title, and for a complete one its
    file, duration and `version`, which changes whenever the file is encoded again. A book without a
    manifest yet is listed from `book.json`, with no chapter complete."""
    played = home.play_only(book_dir)
    if os.path.isfile(os.path.join(book_dir, manifest.FILE)):
        m = read_manifest(book_dir)
    else:
        b = narration.load_book(book_dir)
        m = {"book": b, "chapters": [dict(c, complete=False) for c in b["chapters"]]}
    chapters = []
    for number, c in enumerate(m["chapters"]):
        entry = {"number": number, "id": c["id"], "title": c["title"],
                 "complete": arrived(book_dir, c) if played else c["complete"], "front_matter": c["front_matter"]}
        if entry["complete"]:
            entry.update(file=c["file"], duration_s=c["duration_s"],
                         version=c.get("audio_id") if played else _encoded(book_dir, c["id"]))
        chapters.append(entry)
    return {"title": m["book"]["title"], "author": m["book"]["author"], "chapters": chapters}


def chapter(book_dir, chapter_id):
    """The manifest's entry for the chapter, with its number, `version`, `flagged`, the IDs of its
    sentences shown as flagged, and `speakers` (see `speakers`). A book whose narrator or voices
    cannot be read has neither. Raises ListenError when the manifest has no such chapter."""
    m = read_manifest(book_dir)
    played = home.play_only(book_dir)
    for number, c in enumerate(m["chapters"]):
        if c["id"] == chapter_id:
            entry = dict(c, number=number, flagged=[], speakers=None)
            if played:
                entry["complete"] = arrived(book_dir, c)
                return dict(entry, version=c.get("audio_id")) if entry["complete"] else entry
            try:
                entry.update(flagged=flagged(book_dir, chapter_id, c), speakers=speakers(book_dir, chapter_id))
            except narration.NarrationError:
                pass  # the chapter's audio still plays
            if c["complete"]:
                entry["version"] = _encoded(book_dir, chapter_id)
            return entry
    raise ListenError(f"the manifest has no chapter {chapter_id!r}")


def version(book_dir, chapter_id):
    """The `version` that `contents` gives for the chapter, or None."""
    if not home.play_only(book_dir):
        return _encoded(book_dir, chapter_id)
    entry = next((c for c in read_manifest(book_dir)["chapters"] if c["id"] == chapter_id), None)
    return entry.get("audio_id") if entry and arrived(book_dir, entry) else None


def _encoded(book_dir, chapter_id):
    """The chapter's `version` from its work files."""
    record = encode.read_record(book_dir, {"id": chapter_id})
    return record.get("input_sha") if isinstance(record, dict) else None


def flagged(book_dir, chapter_id, listed=None):
    """The IDs of the chapter's sentences shown as flagged, in book order. `listed` is the manifest's
    entry for the chapter, read when None."""
    folder = os.path.join(narration.work_dir(book_dir), chapter_id)
    redo = narration.read_done(os.path.join(folder, narration.REDO))
    b = narration.load_book(book_dir)
    c = next((c for c in b["chapters"] if c["id"] == chapter_id), None)
    if c is None:
        return []
    has_file = os.path.isfile(os.path.join(book_dir, encode.AUDIO, encode.file_name(c)))
    if not has_file and not redo:
        return []
    voice, _ = narration.load_narrator(book_dir)
    resolved = narration.resolve(narration.resolver(book_dir, voice), c)
    records = encode.finished_parts(book_dir, c, resolved.sentences)
    stale = has_file and (records is None or not encode.is_current(book_dir, c, records))
    held = _held(book_dir, chapter_id, listed) if stale and resolved.ready else {}
    default = voice["narrator_hash"]
    encoded_ns = mtime_ns(os.path.join(folder, encode.RECORD))
    done = narration.read_done(os.path.join(folder, narration.DONE))

    def newer(part):
        record = done.get(part.id)
        if record is None or encoded_ns is None:
            return False
        clip_ns = mtime_ns(narration.clip_path(folder, part.id, record, encode.EXTENSION))
        return clip_ns is not None and clip_ns > encoded_ns

    def waiting(s, wanted):
        if any(narration.outstanding(done.get(part.id), redo.get(part.id)) for part in wanted):
            return True
        if not stale:
            return False
        if resolved.ready:
            if narration.done_records(folder, wanted, done, encode.EXTENSION) is None:
                return True
            if s["id"] in held and held[s["id"]] != _spoken(manifest._sentence(s, wanted, default)):
                return True
        return any(newer(part) for part in wanted)

    return [s["id"] for s, wanted in resolved.sentences if waiting(s, wanted)]


def behind(book_dir, chapter_id):
    """True when the chapter has an encoded file and either that file is not current or the manifest
    does not list the chapter as complete: a narration run of it has something to write even with
    no sentence flagged."""
    c = next((c for c in narration.load_book(book_dir)["chapters"] if c["id"] == chapter_id), None)
    if c is None or not os.path.isfile(os.path.join(book_dir, encode.AUDIO, encode.file_name(c))):
        return False
    voice, _ = narration.load_narrator(book_dir)
    records = encode.finished(book_dir, c, narration.resolver(book_dir, voice))
    if records is None or not encode.is_current(book_dir, c, records):
        return True
    try:
        listed = next((m for m in read_manifest(book_dir)["chapters"] if m["id"] == chapter_id), None)
    except ListenError:
        return True
    return listed is None or not listed["complete"]


def _held(book_dir, chapter_id, listed):
    """`{sentence id: _spoken}` for what the chapter's file holds, as the manifest lists it; empty
    when the manifest does not list the file's sentences."""
    if listed is None:
        try:
            listed = next((c for c in read_manifest(book_dir)["chapters"] if c["id"] == chapter_id), None)
        except ListenError:
            return {}
    if not listed or not listed.get("complete"):
        return {}
    return {s["id"]: _spoken(s) for p in listed["paragraphs"] for s in p["sentences"]}


def _spoken(entry):
    """`(text, voice hash or None for the narrator)` of each part of a manifest sentence entry."""
    return [(p["text"], p.get("voice")) for p in entry.get("parts") or [entry]]


def speakers(book_dir, chapter_id):
    """`{"characters": [{"id", "name"}], "sentences": {sentence id: [quotation]}}`, a quotation being
    `{"id", "text", "character", "name"}`: its text within the sentence, and who speaks it, as a
    character ID or `cast.NARRATOR` (None when no character has the name) and a name (None when nobody
    is named). None while the book's speakers are off or the chapter waits for them."""
    stored = cast.read(book_dir)
    if not cast.is_on(stored):
        return None
    c = next((c for c in narration.load_book(book_dir)["chapters"] if c["id"] == chapter_id), None)
    if c is None or cast.read_speakers(book_dir, c) is None:
        return None
    voice, _ = narration.load_narrator(book_dir)
    lines = {line["id"]: line for line in narration.resolver(book_dir, voice).lines(c)}
    sentences = {}
    for p in c["paragraphs"]:
        for s, spans in zip(p["sentences"], quotes.parse(p).sentences, strict=True):
            said = {}
            for span in spans:
                if span.quotation is not None:
                    said[span.quotation] = said.get(span.quotation, "") + span.text
            if said:
                sentences[s["id"]] = [dict(_speaker(stored, lines, q), id=q, text=text.strip())
                                      for q, text in said.items()]
    return {"characters": [{"id": x["id"], "name": x["name"]} for x in stored["characters"]],
            "sentences": sentences}


def _speaker(stored, lines, quotation_id):
    line = lines[quotation_id]
    if line["state"] == "continues":
        line = lines[line["of"]]
    character = line.get("character")
    found = cast.character(stored, character)
    return {"character": character, "name": found["name"] if found else line.get("name")}


def mtime_ns(path):
    try:
        return os.stat(path).st_mtime_ns
    except FileNotFoundError:
        return None
