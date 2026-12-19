"""Writes `<book>/manifest.json`, the published description of a book's audio.

`docs/manifest.md` documents the format. A chapter is complete when its file is current (see
`encode`); only then does it carry `file`, `file_bytes`, `audio_id`, `duration_s` and the offsets of
its paragraphs, sentences and parts.
"""

import os

from booknar import atomic, cast, encode, narration, narrator

FORMAT = "book-nar/manifest"
VERSION = 2
FILE = "manifest.json"
MODES = ("icl", "x_vector")  # a voice with words, and one without


def mode(record):
    """How the voice record `record` is narrated: `"x_vector"` when it has no words, else `"icl"`."""
    return MODES[0] if record["ref_text"] else MODES[1]


def seconds(samples, rate):
    return round(samples / rate, 3)


def build(book_dir, *, model):
    """The manifest object. `model` names the model that speaks the sentences."""
    b = narration.load_book(book_dir)
    voice, _ = narration.load_narrator(book_dir)
    resolver = narration.resolver(book_dir, voice)
    default = voice["narrator_hash"]
    used = {}
    chapters = []
    for c in b["chapters"]:
        resolved = narration.resolve(resolver, c).sentences
        for _, wanted in resolved:
            for part in wanted:
                if part.voice["narrator_hash"] != default:
                    used.setdefault(part.voice["narrator_hash"], part.voice)
        chapters.append(_chapter(book_dir, c, resolved, default))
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
            "mode": mode(voice),
        },
        "voices": [_voice(record, resolver.stored) for record in used.values()],
        "audio": {"codec": encode.CODEC, "container": encode.CONTAINER, "bitrate_kbps": encode.BITRATE_KBPS,
                  "channels": encode.CHANNELS},
        "chapters": chapters,
    }


def _voice(record, stored):
    """A `voices` entry for the voice record `record`, `stored` being the book's cast."""
    voice_hash = record["narrator_hash"]
    return {
        "id": voice_hash,
        "characters": [c["name"] for c in stored["characters"] if any(v["voice"] == voice_hash for v in c["voices"])],
        "description": record["description"],
        "reference_audio": f"{cast.VOICES}/{record['wav']}",
        "reference_text": record["ref_text"],
        "design_model": record["model"],
        "mode": mode(record),
    }


def _chapter(book_dir, chapter, resolved, default):
    """The chapter's entry. `resolved` is `(sentence, [Part, ...])` for each of its sentences in book
    order, and `default` the hash of the book narrator's voice."""
    records = encode.finished_parts(book_dir, chapter, resolved)
    complete = records is not None and encode.is_current(book_dir, chapter, records)
    entry = {"id": chapter["id"], "title": chapter["title"]}
    sentence_parts = iter(wanted for _, wanted in resolved)
    if not complete:
        entry.update(words=chapter["words"], complete=False, front_matter=chapter["front_matter"],
                     paragraphs=[{"id": p["id"], "sentences": [_sentence(s, next(sentence_parts), default)
                                                               for s in p["sentences"]]}
                                 for p in chapter["paragraphs"]])
        return entry
    lay = encode.layout(chapter, records)
    rate = lay["sample_rate"]
    sentence_records = iter(encode.by_sentence(chapter, records))
    entry.update(file=encode.relative_file(chapter),
                 file_bytes=os.path.getsize(os.path.join(book_dir, encode.AUDIO, encode.file_name(chapter))),
                 audio_id=encode.input_hash(chapter, records), duration_s=seconds(lay["samples"], rate),
                 words=chapter["words"], complete=True, front_matter=chapter["front_matter"])
    paragraphs = []
    for p, placed in zip(chapter["paragraphs"], lay["paragraphs"], strict=True):
        sentences = []
        for s, at in zip(p["sentences"], placed["sentences"], strict=True):
            ends = []
            position = at["start"]
            for record in next(sentence_records):
                ends.append((position, position + record["samples"]))
                position += record["samples"]
            sentences.append(_sentence(s, next(sentence_parts), default,
                                       [(seconds(a, rate), seconds(b, rate)) for a, b in ends]))
        paragraphs.append({"id": p["id"], "start_s": seconds(placed["start"], rate),
                           "end_s": seconds(placed["end"], rate), "sentences": sentences})
    entry["paragraphs"] = paragraphs
    return entry


def _sentence(s, wanted, default, offsets=None):
    """The sentence's entry from its parts `wanted`; `offsets` is `(start_s, end_s)` of each part, or
    None when its chapter is not complete."""
    entry = {"id": s["id"], "text": s["text"], "words": s["words"]}
    if len(wanted) == 1 and wanted[0].voice["narrator_hash"] != default:
        entry.update(voice=wanted[0].voice["narrator_hash"], speaker=wanted[0].speaker)
    if offsets is not None:
        entry.update(start_s=offsets[0][0], end_s=offsets[-1][1])
    if len(wanted) > 1:
        entry["parts"] = []
        for n, part in enumerate(wanted):
            voice_hash = part.voice["narrator_hash"]
            item = {"text": part.text, "voice": None if voice_hash == default else voice_hash,
                    "speaker": part.speaker}
            if offsets is not None:
                item.update(start_s=offsets[n][0], end_s=offsets[n][1])
            entry["parts"].append(item)
    return entry


def write(book_dir, *, model):
    """Builds the manifest and writes it to `<book_dir>/manifest.json`; returns it. Raises
    `narration.Refused`, writing nothing, as `narration.check` does."""
    m = build(book_dir, model=model)
    narration.check(book_dir)
    atomic.write_json(os.path.join(book_dir, FILE), m)
    return m
