"""The clips a chapter's sentences are expected to have, and whether a clip is done.

A part is one clip: an ID, the text it speaks, that text's hash and the voice that speaks it. A voice
is a narrator record, as `narrator.json` holds it; this module reads only its `narrator_hash`. Every
sentence has one part, with the sentence's own ID and text, in the book's narrator.

A done record keeps the hash of its text in `text_sha` and the hash of the voice that spoke it in
`narrator_sha`. Only this module reads or writes those two fields.
"""

import os
from typing import NamedTuple


class Part(NamedTuple):
    id: str
    text: str
    text_sha: str
    voice: dict


def part_ids(sentence):
    """The IDs of the sentence's parts, in the order they are spoken."""
    return [sentence["id"]]


def ids(chapter):
    """The IDs of every part of the chapter, in book order."""
    return [i for p in chapter["paragraphs"] for s in p["sentences"] for i in part_ids(s)]


def of_sentence(sentence, voice):
    """The sentence's parts, spoken by `voice`."""
    return [Part(i, sentence["text"], sentence["sha256"], voice) for i in part_ids(sentence)]


def expected(chapter, voice):
    """`(sentence, [Part, ...])` for each sentence of the chapter, in book order, spoken by `voice`."""
    return [(s, of_sentence(s, voice)) for p in chapter["paragraphs"] for s in p["sentences"]]


def is_done(part, record, clip):
    """True when the done record `record` describes the part's text and voice and its file `clip` exists."""
    return (record is not None and record.get("text_sha") == part.text_sha
            and record.get("narrator_sha") == part.voice.get("narrator_hash") and os.path.isfile(clip))


def stamp(part):
    """The fields of a done record that say which part it is the clip of."""
    return {"text_sha": part.text_sha, "narrator_sha": part.voice["narrator_hash"]}


def identity(record):
    """`(text hash, voice hash)` of a done record."""
    return record.get("text_sha"), record.get("narrator_sha")
