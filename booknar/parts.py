"""The clips a chapter's sentences are expected to have, and whether a clip is done.

A part is one clip: an ID, the text it speaks, that text's hash and the voice that speaks it. A voice
is a narrator record, as `narrator.json` holds it; this module reads only its `narrator_hash`.

Without speakers, every sentence has one part, with the sentence's own ID and text, in the book's
narrator. With speakers on (`cast.py`), each span of a sentence (`quotes.py`) gets a voice, and
neighboring spans with the same voice join. A sentence left with one span is one part with its own
ID and text. Otherwise its parts are `<sentence id>.part1`, `.part2`, ..., each with its span's text.

A done record keeps the hash of its text in `text_sha` and the hash of the voice that spoke it in
`narrator_sha`. Only this module reads or writes those two fields.
"""

import os
from typing import NamedTuple

from booknar import book, cast, quotes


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


class Resolved(NamedTuple):
    ready: bool  # False while the chapter waits for the speaker stage
    sentences: list  # (sentence, [Part, ...]) for each sentence, in book order


class Resolver:
    """The parts of one book's sentences, `voice` being the book's narrator record.

    With speakers off, or no `cast.json`, every chapter is ready and resolves as `expected`, and no
    file under `speakers/` is read. With speakers on, a chapter whose `speakers/<chapter id>.json`
    is missing or out of date resolves the same way and is not ready.
    """

    def __init__(self, book_dir, voice):
        self.book_dir = book_dir
        self.voice = voice
        self.stored = cast.read(book_dir)
        self._assigned = None
        self._voices = {}

    def chapter(self, chapter):
        """The chapter's `Resolved`."""
        if not cast.is_on(self.stored):
            return Resolved(True, expected(chapter, self.voice))
        speakers = cast.read_speakers(self.book_dir, chapter)
        if speakers is None:
            return Resolved(False, expected(chapter, self.voice))
        assigned = self.assigned()
        stretches = sorted((n for n in speakers["narrators"]
                            if isinstance(n, dict) and isinstance(n.get("from"), (str, type(None)))),
                           key=lambda n: n.get("from") or "")
        mark = None
        result = []
        for p in chapter["paragraphs"]:
            mark = cast.current(assigned, p["id"], p, kind="narrator") or mark
            narration_voice = self._narration_voice(p, mark, stretches)
            parsed = quotes.parse(p)
            line_voices = {q.id: self._line_voice(q.id, p, assigned, speakers, narration_voice)
                           for q in parsed.quotations}
            for s, spans in zip(p["sentences"], parsed.sentences, strict=True):
                voices = [narration_voice if span.kind == "narration" else line_voices[span.quotation]
                          for span in spans]
                result.append((s, _join(s, spans, voices)))
        return Resolved(True, result)

    def lines(self, chapter):
        """The state of each quotation of the chapter, in book order, for review.

        Each is `{"id", "state"}`. `state` is `"assigned"` (with `character`, a character ID or
        `cast.NARRATOR`), `"proposed"` (with the proposed `name` and its `character`, an ID or None),
        `"unattributed"` (no proposal and no assignment), or `"pending"` for every quotation while the
        chapter has no current `speakers/` file. Reads the files whether speakers are on or off.
        """
        speakers = cast.read_speakers(self.book_dir, chapter)
        assigned = self.assigned() if speakers is not None else {}
        result = []
        for p in chapter["paragraphs"]:
            for q in quotes.parse(p).quotations:
                if speakers is None:
                    result.append({"id": q.id, "state": "pending"})
                    continue
                line = cast.current(assigned, q.id, p)
                name = _proposed(speakers, q.id)
                if line is not None:
                    result.append({"id": q.id, "state": "assigned", "character": line.get("character")})
                elif name is not None:
                    found = cast.by_name(self.stored, name) if self.stored is not None else None
                    result.append({"id": q.id, "state": "proposed", "name": name,
                                   "character": found["id"] if found else None})
                else:
                    result.append({"id": q.id, "state": "unattributed"})
        return result

    def assigned(self):
        """`cast.read_assigned`, read once."""
        if self._assigned is None:
            self._assigned = cast.read_assigned(self.book_dir)
        return self._assigned

    def _narration_voice(self, paragraph, mark, stretches):
        """The voice that reads narration at the paragraph: the narrator mark's character, else the
        character named by the speaker stage's stretch, else the book's narrator. A mark of
        `cast.NARRATOR`, or of a character with no voice there, is the book's narrator."""
        if mark is not None:
            if mark.get("character") == cast.NARRATOR:
                return self.voice
            found = cast.character(self.stored, mark.get("character"))
        else:
            name = None
            for stretch in stretches:
                if (stretch.get("from") or "") <= paragraph["id"]:
                    name = stretch.get("name")
            found = cast.by_name(self.stored, name)
        return self._character_voice(found, paragraph) or self.voice

    def _line_voice(self, quotation_id, paragraph, assigned, speakers, narration_voice):
        """The voice of a quotation: its assigned character's, else its proposed speaker's, else the
        narration voice. A line assigned to `cast.NARRATOR` is read in the narration voice."""
        line = cast.current(assigned, quotation_id, paragraph)
        if line is None:
            found = cast.by_name(self.stored, _proposed(speakers, quotation_id))
        elif line.get("character") == cast.NARRATOR:
            found = None
        else:
            found = cast.character(self.stored, line.get("character"))
        return self._character_voice(found, paragraph) or narration_voice

    def _character_voice(self, character, paragraph):
        """The character's voice record at the paragraph, or None when it has none there."""
        if character is None:
            return None
        voice_hash = cast.voice_at(character, paragraph["id"])
        if voice_hash is None:
            return None
        if voice_hash == self.voice.get("narrator_hash"):
            return self.voice
        if voice_hash not in self._voices:
            self._voices[voice_hash] = cast.read_voice(self.book_dir, voice_hash)
        return self._voices[voice_hash]


def _proposed(speakers, quotation_id):
    """The speaker stage's name for the quotation, or None."""
    proposal = speakers["lines"].get(quotation_id)
    name = proposal.get("speaker") if isinstance(proposal, dict) else None
    return name if isinstance(name, str) else None


def _join(sentence, spans, voices):
    """The sentence's parts from its spans and their voices."""
    runs = []
    for span, voice in zip(spans, voices, strict=True):
        if runs and runs[-1][1]["narrator_hash"] == voice["narrator_hash"]:
            runs[-1][0] += span.text
        else:
            runs.append([span.text, voice])
    if len(runs) == 1:
        return [Part(sentence["id"], sentence["text"], sentence["sha256"], runs[0][1])]
    return [Part(f"{sentence['id']}.part{n}", text, book.sha256_text(text), voice)
            for n, (text, voice) in enumerate(runs, 1)]
