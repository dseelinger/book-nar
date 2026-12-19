"""Moves the `work/` and `runs/` that an earlier version kept in a book's folder to the state folder
(see `home`).

On one drive a folder is renamed. Across drives it is copied to a temporary name in the state folder,
renamed into place, and only then is the old one removed. An old folder is removed only when the new
one has every file of it in the same size, so a move killed at any step carries on at the next start.
"""

import errno
import os
import shutil
import time

from booknar import atomic, book, cast, home, narration

TEMP = ".moving-"
SPEAKERS_LOCK = "attributing.lock"  # in `speakers/`, where an earlier version held it


class Stopped(Exception):
    """`stopped()` was true during a copy; the folder copied from is whole."""


def waiting(root, also=()):
    """The books that have no ID or still have files to move, of those directly inside `root` and the
    paths `also` relative to it."""
    try:
        names = sorted(os.listdir(root))
    except FileNotFoundError:
        return []
    return [n for n in dict.fromkeys([*names, *also]) if os.path.isfile(os.path.join(root, n, book.FILE))
            and (not os.path.lexists(os.path.join(root, n, home.FILE))
                 or any(os.path.isdir(os.path.join(root, n, f)) for f in (home.WORK, home.RUNS)))]


def move(book_dir, pc, pc_name, *, stopped=lambda: False, say=lambda text: None):
    """Gives the book an ID when it has none, then moves its files unless `home.json` names another PC
    than `pc`. A book with a finished sentence gets `pc` first.

    `stopped()` is checked before each file of a copy; when it is true, raises `Stopped`. `say(text)` is
    called before files are moved. Raises `narration.NarrationError` or OSError when the files cannot be
    moved; what was not moved is whole in the old folder.
    """
    old = os.path.join(book_dir, home.WORK)
    record = home.read(book_dir)
    if record is not None and record["pc"] not in (None, pc):
        return
    why = home.shared(book_dir)
    if why:
        raise narration.Refused(why)
    for path in (os.path.join(old, narration.LOCK), os.path.join(book_dir, cast.SPEAKERS, SPEAKERS_LOCK)):
        held = narration.lock_holder(path, lambda who: f"{book_dir} is in use by {who}; its work files were not moved")
        if held:
            raise narration.Held(held)
    _forget(os.path.join(book_dir, cast.SPEAKERS, SPEAKERS_LOCK))
    if os.path.isdir(old) and next(_files(old), None) is None:
        _remove(old)
    finished = any(os.path.basename(name) == narration.DONE for name in _files(old))
    record = home.ensure(book_dir, *((pc, pc_name) if finished else ()))
    if record["pc"] not in (None, pc):  # another PC gave the book its ID meanwhile
        return
    if finished and record["pc"] is None:
        home.claim(book_dir, pc, pc_name)
    for name in (home.RUNS, home.WORK):
        source = os.path.join(book_dir, name)
        if os.path.isdir(source):
            say(f"moving {source} to {home.folder(book_dir)}")
            _move(source, os.path.join(home.folder(book_dir), name), stopped)


def _files(folder):
    """The path of every file in `folder`, relative to it, but for the narration lock."""
    for at, _, names in os.walk(folder):
        for name in names:
            path = os.path.relpath(os.path.join(at, name), folder)
            if path != narration.LOCK:
                yield path


def _move(old, new, stopped):
    temp = os.path.join(os.path.dirname(new), TEMP + os.path.basename(new))
    if os.path.isdir(temp):  # a copy that was killed
        shutil.rmtree(temp)
    if not os.path.isdir(new):
        os.makedirs(os.path.dirname(new), exist_ok=True)
        if os.stat(old).st_dev == os.stat(os.path.dirname(new)).st_dev:
            _forget(os.path.join(old, narration.LOCK))
            try:
                atomic.rename(old, new)
                return
            except OSError as e:
                if e.errno != errno.EXDEV:
                    raise
        try:
            _copy(old, temp, stopped)
            atomic.rename(temp, new)
        except (OSError, Stopped):
            shutil.rmtree(temp, ignore_errors=True)
            raise
    missing = _missing(old, new)
    if missing:
        raise narration.Refused(f"{old} and {new} both hold work files of the book, and {missing} of the first is not "
                                f"in the second, or has another size there; neither was deleted")
    _remove(old)


def _copy(old, temp, stopped):
    """Copies every file of `old` to the new folder `temp`."""
    os.makedirs(temp)
    copy_files(old, temp, _files(old), stopped)


def copy_files(old, new, names, stopped):
    """Copies the files `names`, paths relative to the folder `old`, to the folder `new`, each flushed to
    disk with its times kept. Raises `Stopped` when `stopped()`, checked before each file, is true."""
    for name in names:
        if stopped():
            raise Stopped
        source, target = os.path.join(old, name), os.path.join(new, name)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(source, "rb") as src, open(target, "wb") as f:
            shutil.copyfileobj(src, f, 1 << 20)
            f.flush()
            os.fsync(f.fileno())
        times = os.stat(source)
        os.utime(target, ns=(times.st_atime_ns, times.st_mtime_ns))


def _missing(old, new):
    """The first file of `old` that `new` lacks or has in another size, or None."""
    for name in _files(old):
        try:
            if os.path.getsize(os.path.join(new, name)) == os.path.getsize(os.path.join(old, name)):
                continue
        except FileNotFoundError:
            pass
        return name
    return None


def _remove(folder):
    """Removes `folder`, trying again for `atomic.RETRY_S` while a program has one of its files open."""
    deadline = time.monotonic() + atomic.RETRY_S
    while True:
        try:
            return shutil.rmtree(folder)
        except FileNotFoundError:
            return
        except OSError:
            if time.monotonic() >= deadline:
                raise
        time.sleep(atomic.RETRY_WAIT_S)


def _forget(path):
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
