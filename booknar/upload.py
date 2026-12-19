"""A book sent by the page, imported into a new folder in the books folder.

The upload is written and imported inside a staging folder in the books folder, and the finished
book folder is renamed into place. No name the sender gives is used in a path, except a `folder`
that `folder_name` accepts.
"""

import os
import re
import shutil
import tempfile
import threading
import unicodedata

from booknar import atomic, book, home, importer

MAX_BYTES = {".txt": 16 * 1024 * 1024, ".epub": 50 * 1024 * 1024, ".docx": 50 * 1024 * 1024}
CHUNK = 1 << 20
STAGING = ".booknar-upload-"
STAGED = "book"  # the new book's folder in a staging folder
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}")
DEVICES = {"con", "prn", "aux", "nul", *(f"{port}{n}" for port in ("com", "lpt") for n in range(10))}
SLUG_LENGTH = 60

# One import at a time: each holds its whole file in memory, and two books must not take one folder name.
importing = threading.Lock()


class UploadError(ValueError):
    pass


def folder_name(name):
    """Whether `name` may be a new book's folder. No dot is allowed, so it cannot be `..` or the name
    of a file in the books folder, such as `queue.json`."""
    return bool(NAME.fullmatch(name)) and name.lower() not in DEVICES


def plain_name(text):
    """`text` as lowercase ASCII letters, digits and hyphens, at most `SLUG_LENGTH` characters, or
    "" when it has no ASCII letter or digit."""
    spaced = re.sub("[\u2013\u2014]", "-", text)
    plain = unicodedata.normalize("NFKD", spaced).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", "-", plain.replace("'", "")).strip("-")[:SLUG_LENGTH].rstrip("-")


def slug(title):
    """A folder name for `title`: `plain_name`, never empty or a Windows device name."""
    words = plain_name(title) or "book"
    return f"{words}-book" if words in DEVICES else words


def most_bytes(name):
    """The largest upload accepted for a file called `name`. A name `add` refuses gets the largest
    limit of any type."""
    return MAX_BYTES.get(_extension(file_name(name)), max(MAX_BYTES.values()))


def staging(root, pc):
    """A new staging folder in `root` for the PC with the ID `pc`."""
    return tempfile.mkdtemp(prefix=f"{STAGING}{pc}-", dir=root)


def add(root, stream, length, name, *, title=None, author=None, source=None, folder=None, pc=""):
    """Imports the `length` bytes of `stream`, a file called `name`, into a new folder directly
    inside `root`, and returns `(folder, book)`.

    The folder is `folder`, or a slug of the book's title, with `-2`, `-3` added while it is taken.
    A refusal or failure raises ValueError or OSError and leaves nothing in `root`.
    """
    name = file_name(name)
    extension = _extension(name)
    if extension == ".doc":
        raise UploadError(book.DOC_REFUSED)
    if extension not in MAX_BYTES:
        raise UploadError("a book is added from a .txt, .epub or .docx file")
    folder = one_line(folder)
    if folder and not folder_name(folder):
        raise UploadError(f"{folder}: not a folder name")
    held = staging(root, pc)
    try:
        path = os.path.join(held, "upload" + extension)
        receive(stream, length, path)
        made = os.path.join(held, STAGED)
        with importing:
            try:
                b, _ = importer.import_file(path, made, title=one_line(title), author=one_line(author),
                                            source=one_line(source) or name)
            except ValueError as e:
                message = str(e).replace(path, name)
                raise UploadError(re.sub(r"give --(title|author)", lambda m: f"fill in {m[1].title()}",
                                         message)) from None
            return place(made, root, folder or slug(b["title"])), b
    finally:
        shutil.rmtree(held, ignore_errors=True)


def sweep(root, pc):
    """Removes the staging folders a killed server of the PC `pc` left in `root`, with the work files
    of a copy staged there. The caller holds that PC's server lock."""
    for entry in os.scandir(root):
        if entry.name.startswith(f"{STAGING}{pc}-") and entry.is_dir(follow_symlinks=False):
            discard(entry.path)


def discard(held):
    """Removes the staging folder `held`, and first the work files of a copy staged in it. When those
    cannot be removed, or another program holds the `home.json` that finds them, the folder is left for
    `sweep`."""
    try:
        if not home.remove_work(os.path.join(held, STAGED), os.path.dirname(held)):
            return
    except PermissionError:
        return
    except OSError:
        pass
    shutil.rmtree(held, ignore_errors=True)


def one_line(value):
    """`value` as one line without control characters, or None when nothing is left."""
    kept = "".join(c for c in " ".join((value or "").split()) if unicodedata.category(c) not in ("Cc", "Cs"))
    return kept or None


def file_name(name):
    """The last part of the path the sender gave, as one line."""
    return one_line(name.replace("\\", "/").rsplit("/", 1)[-1]) or ""


def _extension(name):
    return os.path.splitext(name)[1].lower()


def receive(stream, length, path):
    """Writes the `length` bytes of `stream` to `path`. Raises UploadError when it ends sooner."""
    with open(path, "wb") as f:
        while length:
            chunk = stream.read(min(length, CHUNK))
            if not chunk:
                raise UploadError("the upload stopped before the whole file arrived")
            f.write(chunk)
            length -= len(chunk)


def place(made, root, wanted):
    """Renames the folder `made` to `wanted` in `root`, numbered while taken; returns the name. The
    caller holds `importing`."""
    number = 1
    while True:
        name = wanted if number == 1 else f"{wanted}-{number}"
        target = os.path.join(root, name)
        if not os.path.lexists(target):
            if os.path.dirname(os.path.realpath(target)) != root:
                raise UploadError(f"{name}: not a folder name")
            atomic.rename(made, target)
            return name
        number += 1
