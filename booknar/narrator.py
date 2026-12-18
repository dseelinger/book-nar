"""Imports a book's narrator: the reference clip and how it was designed, in `<book>/narrator/`.

The narrator hash is the SHA-256 hex digest of the UTF-8 bytes of the WAV's SHA-256 hex digest, a
"\\n", and the reference text, which is "" for a voice with no words. The clip is written before
`narrator.json`, so a failed import can leave a new clip beside the previous `narrator.json`: a
reader compares the SHA-256 of `narrator.wav` with `wav_sha256`.
"""

import hashlib
import os

from booknar import atomic, book

FORMAT = "booknar-narrator"
VERSION = 1
FOLDER = "narrator"
WAV = "narrator.wav"
FILE = "narrator.json"


class NarratorError(ValueError):
    pass


def narrator_hash(wav_sha256, ref_text):
    return hashlib.sha256(f"{wav_sha256}\n{ref_text}".encode("utf-8")).hexdigest()


def check(wav, ref_text):
    """Raises NarratorError unless `wav` starts as a WAV file and `ref_text` is "", a voice with no
    words, or has text."""
    if ref_text and not ref_text.strip():
        raise NarratorError("the reference text is blank")
    with open(wav, "rb") as f:
        head = f.read(12)
    if head[:4] != b"RIFF" or head[8:12] != b"WAVE":
        raise NarratorError(f"{wav}: not a WAV file")


def record(wav_name, wav_sha256, *, ref_text, description, seed, model):
    """A voice's record, as `narrator.json` holds it, for the clip `wav_name` beside it."""
    return {
        "format": FORMAT,
        "version": VERSION,
        "wav": wav_name,
        "wav_sha256": wav_sha256,
        "ref_text": ref_text,
        "description": description,
        "seed": seed,
        "model": model,
        "narrator_hash": narrator_hash(wav_sha256, ref_text),
    }


def import_voice(book_dir, wav, *, ref_text, description, seed, model):
    """Copies `wav` into `<book_dir>/narrator/` and writes `narrator.json`; returns its object."""
    if not os.path.isfile(os.path.join(book_dir, book.FILE)):
        raise NarratorError(f"{book_dir}: no {book.FILE}; import the book first")
    check(wav, ref_text)
    folder = os.path.join(book_dir, FOLDER)
    wav_sha256 = atomic.copy(wav, os.path.join(folder, WAV))
    result = record(WAV, wav_sha256, ref_text=ref_text, description=description, seed=seed, model=model)
    atomic.write_json(os.path.join(folder, FILE), result)
    return result
