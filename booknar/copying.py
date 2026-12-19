"""Copies a book into a new, independent one: a folder in the books folder, with a title and an ID of
its own, and its own work files in the state folder (see `home`).

The copy is staged as an upload is (see `upload`). Its `home.json` is written first, so
`upload.sweep` finds the work files of a copy that was killed, and the staged folder is renamed into
place last. The work files are copied before the audio: a command-line run encodes its last chapter
without a lock, and a chapter encoded meanwhile is then encoded again in the copy. Every file keeps its
modification time, which `listen.flagged` compares, but `book.json` and `manifest.json`, which get the
new title.
"""

import os
import uuid

from booknar import (atomic, book, cast, export, home, listen, manifest, moving, narration, sentences, speakers,
                     upload)

# What is directly in the book's folder and not copied as it is.
LEFT = (home.FILE, book.FILE, manifest.FILE, home.WORK, home.RUNS, export.FOLDER)
LOCKS = (narration.LOCK, os.path.join(cast.SPEAKERS, speakers.LOCK))


def check_title(title):
    """`title` as one line. Raises `narration.Refused` for one that is blank or too long."""
    title = upload.one_line(title) if isinstance(title, str) else None
    if not title:
        raise narration.Refused("give the copy a title")
    if len(title) > sentences.MOST_TITLE_CHARACTERS:
        raise narration.Refused(f"the title has more than {sentences.MOST_TITLE_CHARACTERS} characters")
    return title


def copy(root, book_dir, title, *, pc="", stopped=lambda: False):
    """Copies the book `book_dir`, a folder directly inside `root`, under the title `title`, and returns
    the name of the new folder. `pc` is the ID in the staging folder's name.

    Holds the book's narration and speaker stage locks. Raises `narration.Held` or `narration.Refused`
    as they do, `moving.Stopped` when `stopped()`, checked before each file, is true, and OSError. Then
    nothing of the copy is left, except what could not be removed, which `upload.sweep` removes.
    """
    with narration.holding(book_dir), speakers.holding(book_dir):
        b = narration.load_book(book_dir)
        held = upload.staging(root, pc)
        try:
            made = os.path.join(held, upload.STAGED)
            atomic.write_json(os.path.join(made, home.FILE), dict(home.read(book_dir), id=uuid.uuid4().hex))
            mine = home.folder(made)
            os.makedirs(mine)
            work = narration.work_dir(book_dir)
            if os.path.isdir(work):
                moving.copy_files(work, os.path.join(mine, home.WORK), _files(work), stopped)
            moving.copy_files(book_dir, made, _files(book_dir, LEFT), stopped)
            atomic.write_json(os.path.join(made, book.FILE), dict(b, title=title))
            _copy_manifest(book_dir, made, title)
            with upload.importing:
                return upload.place(made, root, upload.slug(title))
        finally:
            upload.discard(held)


def _copy_manifest(book_dir, made, title):
    """Copies the manifest, when there is one, with the new title. One that `listen` does not read is
    copied as it is."""
    if not os.path.isfile(os.path.join(book_dir, manifest.FILE)):
        return
    try:
        m = listen.read_manifest(book_dir)
        m = dict(m, book=dict(m["book"], title=title))
    except (ValueError, KeyError, TypeError):
        moving.copy_files(book_dir, made, [manifest.FILE], lambda: False)
    else:
        atomic.write_json(os.path.join(made, manifest.FILE), m)


def _files(folder, left=()):
    """The path of every file in `folder`, relative to it, but for the lock files and what `left` names
    directly in it. Raises OSError for a folder that cannot be listed."""
    def failed(error):
        raise error

    for at, folders, names in os.walk(folder, onerror=failed):
        if at == folder:
            folders[:] = [name for name in folders if name not in left]
            names = [name for name in names if name not in left]
        for name in names:
            path = os.path.relpath(os.path.join(at, name), folder)
            if path not in LOCKS:
                yield path
