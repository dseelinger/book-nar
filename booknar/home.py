"""Which PC holds a book's work files, and where: `<book>/home.json` and `<state>/books/<id>/`.

`home.json` is `{"format", "version", "id", "pc", "pc_name"}`. `id` is random and made once, so that
renaming or moving the book's folder keeps its work files. `pc` is the ID in `pc.json` (see `perpc`)
of the PC that holds them, or null, and `pc_name` that computer's name.

`<state>/books/<id>/` holds `work/`, `runs/`, `narrating.lock` and `attributing.lock`. The process
names its state folder once, with `use`; until it has, a call that needs the folder raises `NoState`.

A book from an earlier version has `work/` and `runs/` in its own folder until `moving` moves them.
Until then they are only read there, and `refusal` says why the book is not narrated or changed.
"""

import contextlib
import json
import os
import re
import uuid

from booknar import atomic

FILE = "home.json"
FORMAT = "booknar-home"
VERSION = 1
BOOKS = "books"
WORK = "work"
RUNS = "runs"
ID = re.compile(r"[0-9a-f]{32}")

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


def read(book_dir):
    """The book's `home.json`, or None when it has none. Raises OSError for a file that cannot be read
    or names no ID, since a new ID would lose the book's work files."""
    path = os.path.join(book_dir, FILE)
    try:
        with open(path, encoding="utf-8") as f:
            record = json.load(f)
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


def refusal(book_dir):
    """Why the book must not be narrated or changed now, so that no finished sentence is generated
    again, or None. A `home.json` that cannot be read is a reason."""
    try:
        return shared(book_dir) or _in_the_book(book_dir)
    except OSError as e:
        return str(e)


def _in_the_book(book_dir):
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
