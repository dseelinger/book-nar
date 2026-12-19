"""The `import` command's work: a source file into `<book>/book.json`, without losing finished work."""

import os

from booknar import atomic, book, clips, design, home, narration, parts


def import_file(path, book_dir, *, title=None, author=None, source=None, replace=False):
    """Writes `<book_dir>/book.json` from a `.txt`, `.epub`, `.docx` or `.json` file.

    Returns `(book, again)`. `again` is None when the folder had no `book.json`, else
    `(ids_gone, text_changed)`: how many done sentences will be generated again. A folder with a
    `book.json` is refused unless `replace`, and while it is being narrated. Gives a book without an
    ID one (see `home`). Writes no other file but the narration lock.
    """
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except PermissionError as e:
        if os.path.splitext(path)[1].lower() != ".docx":
            raise
        raise book.BookError(f"{path}: access was denied; if the file is open in Word, close it") from e
    new = book.parse(raw, path, title=title, author=author, source=source)
    target = os.path.join(book_dir, book.FILE)
    if not os.path.exists(target):
        atomic.write_json(target, new)
        home.ensure(book_dir)
        return new, None
    if not replace:
        raise book.BookError(f"{target} exists; give --replace to import over it")
    with narration.holding(book_dir):
        again = generated_again(book_dir, new)
        atomic.write_json(target, new)
    return new, again


def generated_again(book_dir, new):
    """`(ids_gone, text_changed)` among the sentences of `<book_dir>/book.json` that are done, were
    the book object `new` to replace it."""
    try:
        old = narration.load_book(book_dir)
    except ValueError as e:
        raise book.BookError(f"the existing book cannot be read, so nothing was replaced: {e}") from e
    voice = design.current_narrator(book_dir)
    if voice is None:
        return 0, 0
    hashes = {s["id"]: s["sha256"] for c in new["chapters"] for p in c["paragraphs"] for s in p["sentences"]}
    resolver = parts.Resolver(book_dir, voice)
    gone = changed = 0
    work = narration.work_dir(book_dir)
    for c in old["chapters"]:
        folder = os.path.join(work, c["id"])
        done = narration.read_done(os.path.join(folder, narration.DONE))
        for s, wanted in resolver.chapter(c).sentences:
            if narration.done_records(folder, wanted, done, clips.FlacWriter.extension) is None:
                continue
            if s["id"] not in hashes:
                gone += 1
            elif hashes[s["id"]] != s["sha256"]:
                changed += 1
    return gone, changed
