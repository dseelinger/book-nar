"""Writes `<book>/manifest.json`, the published description of a book's audio.

`docs/manifest.md` documents the format. A chapter is complete when its file is current (see
`encode`); only then does it carry `file`, `duration_s` and the offsets of its paragraphs and
sentences.
"""

import os

from booknar import atomic, encode, narration, narrator

FORMAT = "book-nar/manifest"
VERSION = 1
FILE = "manifest.json"
MODE = "icl"


def seconds(samples, rate):
    return round(samples / rate, 3)


def build(book_dir, *, model):
    """The manifest object. `model` names the model that speaks the sentences."""
    b = narration.load_book(book_dir)
    voice, _ = narration.load_narrator(book_dir)
    resolver = narration.resolver(book_dir, voice)
    return {
        "format": FORMAT,
        "version": VERSION,
        "book": {"title": b["title"], "author": b["author"], "language": b["language"], "source": b["source"]},
        "narrator": {
            "description": voice["description"],
            "reference_audio": f"{narrator.FOLDER}/{voice['wav']}",
            "reference_text": voice["ref_text"],
            "design_model": voice["model"],
            "model": model,
            "mode": MODE,
        },
        "audio": {"codec": encode.CODEC, "container": encode.CONTAINER, "bitrate_kbps": encode.BITRATE_KBPS,
                  "channels": encode.CHANNELS},
        "chapters": [_chapter(book_dir, c, resolver) for c in b["chapters"]],
    }


def _chapter(book_dir, chapter, resolver):
    records = encode.finished(book_dir, chapter, resolver)
    complete = records is not None and encode.is_current(book_dir, chapter, records)
    entry = {"id": chapter["id"], "title": chapter["title"]}
    if not complete:
        entry.update(words=chapter["words"], complete=False, front_matter=chapter["front_matter"],
                     paragraphs=[{"id": p["id"], "sentences": [_sentence(s) for s in p["sentences"]]}
                                 for p in chapter["paragraphs"]])
        return entry
    lay = encode.layout(chapter, records)
    rate = lay["sample_rate"]
    entry.update(file=encode.relative_file(chapter), duration_s=seconds(lay["samples"], rate),
                 words=chapter["words"], complete=True, front_matter=chapter["front_matter"])
    paragraphs = []
    for p, placed in zip(chapter["paragraphs"], lay["paragraphs"], strict=True):
        sentences = []
        for s, at in zip(p["sentences"], placed["sentences"], strict=True):
            sentences.append({**_sentence(s), "start_s": seconds(at["start"], rate), "end_s": seconds(at["end"], rate)})
        paragraphs.append({"id": p["id"], "start_s": seconds(placed["start"], rate),
                           "end_s": seconds(placed["end"], rate), "sentences": sentences})
    entry["paragraphs"] = paragraphs
    return entry


def _sentence(s):
    return {"id": s["id"], "text": s["text"], "words": s["words"]}


def write(book_dir, *, model):
    """Builds the manifest and writes it to `<book_dir>/manifest.json`; returns it."""
    m = build(book_dir, model=model)
    atomic.write_json(os.path.join(book_dir, FILE), m)
    return m
