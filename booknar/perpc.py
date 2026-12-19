"""What belongs to one PC, in its state folder (the `state` setting): `pc.json`, with a random `id`
made once and the computer's `name`, the queue, the server's lock and log, the Gutenberg catalog, and
the books' work files (see `home`).

`adopt` moves a queue and a catalog found in the books folder, and `old_server` finds a server that
locks the books folder.
"""

import json
import os
import platform
import re
import shutil
import uuid

from booknar import atomic, desktop, gutenberg, jobs, narration

PC = "pc.json"
LOCK = "serving.lock"
ID = re.compile(r"[0-9a-f]{32}")


def pc(state):
    """This PC's ID and name, from `<state>/pc.json`, which is written when missing. Raises OSError for a
    file that does not hold an ID, rather than replacing it."""
    path = os.path.join(state, PC)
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


def pc_id(state):
    return pc(state)[0]


def _same(books, state):
    try:
        return os.path.samefile(books, state)
    except OSError:
        return False


def old_server(books, state):
    """Who holds `<books>/serving.lock`, the lock of a server that has no state folder, or None."""
    if _same(books, state):  # that lock is then this version's own
        return None
    return narration.lock_holder(os.path.join(books, LOCK), lambda who: who)


def adopt(books, state):
    """Moves the queue and the catalog from the books folder when the state folder has none, and
    removes the old lock and log. The caller has checked `old_server`."""
    if _same(books, state):
        return
    for name in (jobs.FILE, gutenberg.CATALOG_FILE):
        old, new = os.path.join(books, name), os.path.join(state, name)
        if os.path.isfile(old) and not os.path.lexists(new):
            _move(old, new)
    for name in (LOCK, desktop.LOG):
        _remove(os.path.join(books, name))


def _move(old, new):
    """Copies `old` to `new`, keeping its modification time, then removes it. The two may be on
    different drives, where a rename fails."""
    def fill(temp):
        shutil.copyfile(old, temp)
        times = os.stat(old)
        os.utime(temp, ns=(times.st_atime_ns, times.st_mtime_ns))

    atomic.produce(new, fill)
    _remove(old)


def _remove(path):
    try:
        os.remove(path)
    except OSError:  # missing, or open in a program
        pass
