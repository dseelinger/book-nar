"""Writes files whole or not at all: a temporary file in the target's folder, renamed into place."""

import hashlib
import json
import os
import tempfile


def write(path, fill):
    """Writes `path` by calling `fill(f)` on a binary temporary file, then renames it into place.

    If `fill` or the rename raises, the temporary file is removed and any previous `path` is left
    as it was.
    """
    folder, name = os.path.split(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=folder, prefix="." + name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            fill(f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    except BaseException:
        try:
            os.remove(temp)
        except FileNotFoundError:
            pass
        raise


def produce(path, make):
    """Writes `path` by calling `make(temp)` with the path of an empty temporary file in its folder,
    then renames that file into place. For a program that writes a file by name.

    If `make` or the rename raises, the temporary file is removed and any previous `path` is left
    as it was.
    """
    folder, name = os.path.split(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=folder, prefix="." + name + ".", suffix=".tmp")
    os.close(fd)
    try:
        make(temp)
        with open(temp, "r+b") as f:
            os.fsync(f.fileno())
        os.replace(temp, path)
    except BaseException:
        try:
            os.remove(temp)
        except FileNotFoundError:
            pass
        raise


def write_bytes(path, data):
    write(path, lambda f: f.write(data))


def json_bytes(obj):
    """`obj` as UTF-8 JSON, indented, keys in insertion order, LF line endings, a final newline."""
    return (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def write_json(path, obj):
    write_bytes(path, json_bytes(obj))


def copy(source, path):
    """Copies `source` to `path` and returns the SHA-256 hex digest of the bytes written."""
    digest = hashlib.sha256()

    def fill(f):
        with open(source, "rb") as src:
            while chunk := src.read(1 << 20):
                digest.update(chunk)
                f.write(chunk)

    write(path, fill)
    return digest.hexdigest()
