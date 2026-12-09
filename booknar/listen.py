"""The Listen page's data: a book's chapters as its `manifest.json` gives them, and which sentences
the page shows as flagged.

A sentence is shown as flagged from its redo line until its chapter's file holds a clip made after
that line: while the redo is outstanding, and while the chapter's file is not current and is older
than the clip made since.
"""

import json
import os

from booknar import encode, manifest, narration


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


def contents(book_dir):
    """`{"title", "author", "chapters"}`: each chapter's number, ID, title, and for a complete one its
    file, duration and `version`, which changes whenever the file is encoded again. A book without a
    manifest yet is listed from `book.json`, with no chapter complete."""
    if os.path.isfile(os.path.join(book_dir, manifest.FILE)):
        m = read_manifest(book_dir)
    else:
        b = narration.load_book(book_dir)
        m = {"book": b, "chapters": [dict(c, complete=False) for c in b["chapters"]]}
    chapters = []
    for number, c in enumerate(m["chapters"]):
        entry = {"number": number, "id": c["id"], "title": c["title"], "complete": c["complete"],
                 "front_matter": c["front_matter"]}
        if c["complete"]:
            entry.update(file=c["file"], duration_s=c["duration_s"], version=version(book_dir, c["id"]))
        chapters.append(entry)
    return {"title": m["book"]["title"], "author": m["book"]["author"], "chapters": chapters}


def chapter(book_dir, chapter_id):
    """The manifest's entry for the chapter, with its number, `version` and `flagged`, the IDs of its
    sentences shown as flagged. Raises ListenError when the manifest has no such chapter."""
    m = read_manifest(book_dir)
    for number, c in enumerate(m["chapters"]):
        if c["id"] == chapter_id:
            entry = dict(c, number=number, flagged=flagged(book_dir, chapter_id))
            if c["complete"]:
                entry["version"] = version(book_dir, chapter_id)
            return entry
    raise ListenError(f"the manifest has no chapter {chapter_id!r}")


def version(book_dir, chapter_id):
    record = encode.read_record(book_dir, {"id": chapter_id})
    return record.get("input_sha") if isinstance(record, dict) else None


def flagged(book_dir, chapter_id):
    """The IDs of the chapter's sentences shown as flagged, in book order: those with a part shown as
    flagged."""
    folder = os.path.join(book_dir, narration.WORK, chapter_id)
    redo = narration.read_done(os.path.join(folder, narration.REDO))
    if not redo:
        return []
    b = narration.load_book(book_dir)
    c = next((c for c in b["chapters"] if c["id"] == chapter_id), None)
    if c is None:
        return []
    voice, _ = narration.load_narrator(book_dir)
    resolver = narration.resolver(book_dir, voice)
    records = encode.finished(book_dir, c, resolver)
    current = records is not None and encode.is_current(book_dir, c, records)
    encoded_ns = mtime_ns(os.path.join(book_dir, encode.AUDIO, encode.file_name(c)))
    done = narration.read_done(os.path.join(folder, narration.DONE))
    return [s["id"] for s, wanted in narration.resolve(resolver, c).sentences
            if any(_shown(folder, redo.get(part.id), done.get(part.id), current, encoded_ns) for part in wanted)]


def _shown(folder, line, record, current, encoded_ns):
    """True when the part whose redo line is `line` and done record is `record` is shown as flagged."""
    if line is None or record is None:
        return False
    if narration.outstanding(record, line):
        return True
    if not current and str(record.get("made_at", "")) >= str(line.get("flagged_at", "")):
        clip_ns = mtime_ns(narration.clip_path(folder, record["id"], record, encode.EXTENSION))
        return clip_ns is not None and (encoded_ns is None or clip_ns > encoded_ns)
    return False


def mtime_ns(path):
    try:
        return os.stat(path).st_mtime_ns
    except FileNotFoundError:
        return None
