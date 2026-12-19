"""Which PC holds a book's work files, and where: `<book>/home.json` and `<state>/books/<id>/`.

`home.json` is `{"format", "version", "id", "pc", "pc_name"}`. `id` is random and made once, so that
renaming or moving the book's folder keeps its work files. `pc` is the ID in `pc.json` (see `perpc`)
of the PC that holds them, or null, and `pc_name` that computer's name. The first GPU job of a book
names its PC (see `take`). Every other PC only plays the book; so does any PC that has no work files
of a narrated book (see `play_only`).

`<state>/books/<id>/` holds `work/`, `runs/`, `narrating.lock` and `attributing.lock`. The process
names its state folder once, with `use`; until it has, a call that needs the folder raises `NoState`.

A book from an earlier version has `work/` and `runs/` in its own folder until `moving` moves them.
Until then they are only read there, and `refusal` says why the book is not narrated or changed.
"""

import contextlib
import json
import os
import platform
import re
import shutil
import time
import uuid

from booknar import atomic

FILE = "home.json"
PC = "pc.json"
MANIFEST = "manifest.json"
FORMAT = "booknar-home"
VERSION = 1
BOOKS = "books"
WORK = "work"
RUNS = "runs"
ID = re.compile(r"[0-9a-f]{32}")
READ_S = 0.5
READ_WAIT_S = 0.01

_state = None


class NoState(RuntimeError):
    """The process was not given its state folder."""


def use(folder):
    """Makes `folder` this process's state folder; returns the one it replaces, or None."""
    global _state
    before, _state = _state, None if folder is None else os.path.abspath(folder)
    return before


@contextlib.contextmanager
def using(folder):
    """`use` for the `with` block."""
    before = use(folder)
    try:
        yield
    finally:
        use(before)


def state():
    if _state is None:
        raise NoState("this process was not given its state folder")
    return _state


def this_pc(folder=None):
    """This PC's ID and name, from `pc.json` in the state folder `folder`, by default the process's,
    which is written when missing. Raises OSError for a file that does not hold an ID, rather than
    replacing it."""
    path = os.path.join(folder or state(), PC)
    try:
        with open(path, encoding="utf-8") as f:
            record = json.load(f)
    except FileNotFoundError:
        record = {"id": uuid.uuid4().hex, "name": platform.node()}
        atomic.write_json(path, record)
    except ValueError:
        record = None
    value = record.get("id") if isinstance(record, dict) else None
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise OSError(f"{path}: holds no PC ID; delete it to make a new one")
    return value, record.get("name")


def _load(path):
    """The JSON in `path`. Windows refuses a file with PermissionError while it is being replaced, so
    that error is raised only once it has lasted for `READ_S`."""
    deadline = time.monotonic() + READ_S
    while True:
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
        time.sleep(READ_WAIT_S)


def read(book_dir):
    """The book's `home.json`, or None when it has none. Raises OSError for a file that cannot be read
    or names no ID, since a new ID would lose the book's work files."""
    path = os.path.join(book_dir, FILE)
    try:
        record = _load(path)
    except FileNotFoundError:
        return None
    except ValueError:
        record = None
    if not isinstance(record, dict) or record.get("format") != FORMAT or record.get("version") != VERSION \
            or not isinstance(record.get("id"), str) or not ID.fullmatch(record["id"]) \
            or "pc" not in record or not isinstance(record["pc"], (str, type(None))):
        raise OSError(f"{path}: not a {FORMAT} version {VERSION} file; the book's work files cannot be found")
    return record


def ensure(book_dir, pc=None, pc_name=None):
    """The book's `home.json`, made with a new ID and the PC `pc` when it has none."""
    record = read(book_dir)
    if record is None:
        atomic.create_json(os.path.join(book_dir, FILE), {"format": FORMAT, "version": VERSION, "id": uuid.uuid4().hex,
                                                          "pc": pc, "pc_name": pc_name})
        record = read(book_dir)
    return record


def claim(book_dir, pc, pc_name):
    """Names the PC `pc` as the one that holds the book's work files."""
    atomic.write_json(os.path.join(book_dir, FILE), dict(ensure(book_dir, pc, pc_name), pc=pc, pc_name=pc_name))


def take(book_dir):
    """Names this PC in the `home.json` of a book that belongs to no PC yet."""
    if ensure(book_dir)["pc"] is None:
        claim(book_dir, *this_pc())


def folder(book_dir):
    """This PC's folder for the book, which may not exist, or None for a book without an ID."""
    parent = os.path.join(state(), BOOKS)
    record = read(book_dir)
    return None if record is None else os.path.join(parent, record["id"])


def place(book_dir, name):
    """Where the folder `name`, `WORK` or `RUNS`, of the book is read. That is the book's own folder
    only for a book without an ID, or while the files are there and not in the state folder."""
    mine, old = folder(book_dir), os.path.join(book_dir, name)
    if mine is None:
        return old
    new = os.path.join(mine, name)
    return old if os.path.isdir(old) and not os.path.isdir(new) else new


def having(root, book_id):
    """The folders directly inside `root` whose `home.json` has the ID `book_id`."""
    found = []
    for entry in os.scandir(root):
        try:
            record = read(entry.path)
        except OSError:  # not a folder, or a book that cannot be read
            continue
        if record and record["id"] == book_id:
            found.append(entry.path)
    return sorted(found)


def remove_work(book_dir, root):
    """Removes the work files of the book `book_dir`, which is in a trash or staging folder, unless a
    book in the books folder `root` has its ID. Returns False when some could not be removed."""
    record = read(book_dir)
    if record is None or having(root, record["id"]):
        return True
    work = folder(book_dir)
    shutil.rmtree(work, ignore_errors=True)
    return not os.path.isdir(work)


def shared(book_dir):
    """Why the book is refused when another beside it has its ID, or None."""
    record = read(book_dir)
    if record is None:
        return None
    others = [path for path in having(os.path.dirname(os.path.abspath(book_dir)), record["id"])
              if not os.path.samefile(path, book_dir)]
    if not others:
        return None
    return (f"{os.path.abspath(book_dir)} and {' and '.join(others)} are copies of one book and have the same work "
            f"files; delete one of them, or delete {FILE} in the copy to narrate it on its own")


def elsewhere(book_dir):
    """Why this PC must not change the book when `home.json` names another, or None."""
    record = read(book_dir)
    if record is None or record["pc"] is None or record["pc"] == this_pc()[0]:
        return None
    return f"This book is narrated on {record.get('pc_name') or 'another PC'}. Change it there."


def play_only(book_dir):
    """Why this PC can only play the book, from its manifest and audio, or None: it belongs to another
    PC, or it has a narrated chapter and no work files here. A `home.json` that cannot be read is a
    reason."""
    try:
        return elsewhere(book_dir) or _without_work(book_dir)
    except OSError as e:
        return str(e)


def refusal(book_dir):
    """Why the book must not be narrated or changed now, or None: one PC writes a book, and no finished
    sentence is generated again. A `home.json` that cannot be read is a reason."""
    try:
        return shared(book_dir) or in_the_book(book_dir) or play_only(book_dir)
    except OSError as e:
        return str(e)


def _without_work(book_dir):
    """Why a book whose manifest lists a complete chapter is refused when its work files are not on
    this PC, or None."""
    mine = folder(book_dir)
    if mine is not None and os.path.isdir(mine) or os.path.isdir(os.path.join(book_dir, WORK)):
        return None
    try:
        with open(os.path.join(book_dir, MANIFEST), encoding="utf-8") as f:
            if not any(c["complete"] for c in json.load(f)["chapters"]):
                return None
    except (OSError, ValueError, KeyError, TypeError):  # no manifest, or not one this version reads
        return None
    missing = f"the folder {mine} is missing" if mine else f"the book has no {FILE} to find them by"
    return f"This book is narrated, but its work files are not on this PC: {missing}. It can only be played here."


def in_the_book(book_dir):
    """Why a book with a `work/` in its own folder is refused, or None."""
    old = os.path.join(book_dir, WORK)
    if not os.path.isdir(old):
        return None
    mine, record = folder(book_dir), read(book_dir)
    if mine is not None and os.path.isdir(os.path.join(mine, WORK)):
        return (f"the book has work files in both {old} and {os.path.join(mine, WORK)}. The first folder is removed "
                f"when book-nar's server starts, unless it has a file that the second lacks or has in another size")
    owner = f" on {record['pc_name']}" if record and record["pc"] and record.get("pc_name") else ""
    return (f"the book's work files are still in {old}; book-nar moves them to its state folder when its server "
            f"starts{owner}")
