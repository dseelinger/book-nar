"""The clips a chapter's sentences are expected to have, and whether a clip is done.

A part is one clip: an ID, the text it speaks, that text's hash, the voice that speaks it and its
speaker. A voice is a narrator record, as `narrator.json` holds it; this module reads only its
`narrator_hash`. The speaker is the name of the character whose line or narration the part is, or None
for the book's narrator, an unattributed line, a name that matches no character, or a part whose
spans have different speakers. The speaker is not part of a clip's identity.

Without speakers, every sentence has one part, with the sentence's own ID and text, in the book's
narrator. With speakers on (`cast.py`), each span of a sentence (`quotes.py`) gets a voice, and
neighboring spans with the same voice join. A quotation that runs over several paragraphs is read
in the voice of the quotation it began with, until a continuation of it is assigned. A sentence left
with one span is one part with its own ID and text. Otherwise its parts are `<sentence id>.part1`,
`.part2`, ..., each with its span's text.

Names are matched through the cast: every name of one character means that character.

A story that stops and resumes keeps its teller. A chain head (a quotation that runs into the next
paragraph and continues none) that follows another in its chapter is read as the speaker of that
earlier one, unless its paragraph has narration, its proposed speaker speaks a quotation that is
neither a chain head nor a continuation, the paragraph before it names that speaker, or it is
assigned.

A done record keeps the hash of its text in `text_sha` and the hash of the voice that spoke it in
`narrator_sha`. Only this module reads or writes those two fields.
"""

import os
import re
from typing import NamedTuple

from booknar import book, cast, quotes

_FIRST_PERSON = re.compile(r"\bI\b|(?i:\b(?:me|my|mine|myself)\b)")


class Part(NamedTuple):
    id: str
    text: str
    text_sha: str
    voice: dict
    speaker: str | None = None


def sentence_id(part_id):
    """The ID of the sentence that the part `part_id` belongs to."""
    head, _, tail = part_id.rpartition(".")
    return head if tail.startswith("part") and tail[4:].isdigit() else part_id


def of_sentence(sentence, voice):
    """The sentence as one part, spoken by `voice`."""
    return [Part(sentence["id"], sentence["text"], sentence["sha256"], voice)]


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

    `stored`, a cast object, and `voices`, voice records, take the place of the files', to resolve
    the book as a change not yet made would.
    """

    def __init__(self, book_dir, voice, *, stored=None, voices=()):
        self.book_dir = book_dir
        self.voice = voice
        self.stored = cast.read(book_dir) if stored is None else stored
        self._assigned = None
        self._voices = {v["narrator_hash"]: v for v in voices}

    def chapter(self, chapter):
        """The chapter's `Resolved`."""
        if not cast.is_on(self.stored):
            return Resolved(True, expected(chapter, self.voice))
        speakers = cast.read_speakers(self.book_dir, chapter)
        if speakers is None:
            return Resolved(False, expected(chapter, self.voice))
        assigned = self.assigned()
        stretches = _stretches(speakers)
        paragraphs = {p["id"]: p for p in chapter["paragraphs"]}
        parsed = {p["id"]: quotes.parse(p) for p in chapter["paragraphs"]}
        stretches = _told_in_first_person(stretches, parsed)
        regions = quotes.carried(chapter["paragraphs"])
        sources = _sources(chapter["paragraphs"], assigned)
        tellers = _resumed(chapter["paragraphs"], parsed, speakers, assigned, self.stored)
        mark = None
        result = []
        for p in chapter["paragraphs"]:
            mark = cast.current(assigned, p["id"], p, kind="narrator") or mark
            narration = self._narration_voice(p, mark, stretches)
            region = regions.get(p["id"])
            source = region.head if region else None  # whose speaker the carried region has
            for s, spans, placed in zip(p["sentences"], parsed[p["id"]].sentences, quotes.place(parsed[p["id"]]),
                                        strict=True):
                voiced = []
                for start, span in placed:
                    source = sources.get(span.quotation, source)
                    said = source if region is not None and start < region.end else span.quotation
                    if said in tellers:
                        said = tellers[said].source
                    voiced.append(narration if said is None else self._line_voice(
                        said, paragraphs[_paragraph_id(said)], assigned, speakers, p, narration))
                result.append((s, _join(s, spans, voiced)))
        return Resolved(True, result)

    def lines(self, chapter):
        """The state of each quotation of the chapter, in book order, for review.

        Each is `{"id", "state"}`. `state` is `"assigned"` (with `character`, a character ID or
        `cast.NARRATOR`), `"proposed"` (with the proposed `name` and its `character`, an ID or None),
        `"continues"` (a continuation with no assignment, with `of`, the quotation whose speaker it
        takes), `"unattributed"` (no proposal and no assignment), or `"pending"` for every quotation
        while the chapter has no current `speakers/` file. A chain head that resumes an earlier story
        has `resumes`, the earlier head's ID, and is `"proposed"` with the name it takes from it (None
        for the book's narrator), or `"unattributed"` when that head has no speaker. Reads the files
        whether speakers are on or off.
        """
        speakers = cast.read_speakers(self.book_dir, chapter)
        assigned = self.assigned() if speakers is not None else {}
        sources = _sources(chapter["paragraphs"], assigned)
        paragraphs = {p["id"]: p for p in chapter["paragraphs"]}
        parsed = {p["id"]: quotes.parse(p) for p in chapter["paragraphs"]}
        tellers = ({} if speakers is None
                   else _resumed(chapter["paragraphs"], parsed, speakers, assigned, self.stored))
        result = []
        for p in chapter["paragraphs"]:
            for q in parsed[p["id"]].quotations:
                if speakers is None:
                    result.append({"id": q.id, "state": "pending"})
                    continue
                line = cast.current(assigned, q.id, p)
                name = _proposed(speakers, q.id)
                if line is not None:
                    result.append({"id": q.id, "state": "assigned", "character": line.get("character")})
                elif q.id in sources:
                    result.append({"id": q.id, "state": "continues", "of": sources[q.id]})
                elif q.id in tellers:
                    said = tellers[q.id].source
                    result.append(self._resumed_line(
                        q.id, tellers[q.id].resumes, said, paragraphs[_paragraph_id(said)], assigned, speakers))
                elif name is not None:
                    found = cast.by_name(self.stored, name)
                    result.append({"id": q.id, "state": "proposed", "name": name,
                                   "character": found["id"] if found else None})
                else:
                    result.append({"id": q.id, "state": "unattributed"})
        return result

    def _resumed_line(self, quotation_id, resumes, said, said_in, assigned, speakers):
        """The `lines` entry of a chain head that takes the speaker of the quotation `said` of the
        paragraph `said_in`."""
        line = cast.current(assigned, said, said_in)
        if line is None:
            name = _proposed(speakers, said)
            found = cast.by_name(self.stored, name)
            character = found["id"] if found else None
        else:
            character = line.get("character")
            name = None
            if character != cast.NARRATOR and self.stored is not None:
                name = _name(cast.character(self.stored, character))
        if name is None and character is None:
            return {"id": quotation_id, "state": "unattributed", "resumes": resumes}
        return {"id": quotation_id, "state": "proposed", "name": name, "character": character, "resumes": resumes}

    def stretches(self, chapter):
        """`(from, name, told)` for each of the speaker stage's narrator stretches of the chapter, in
        book order; `told` is False when the name is not used because the stretch's narration is in
        the third person. A chapter with no current `speakers/` file has none."""
        speakers = cast.read_speakers(self.book_dir, chapter)
        if speakers is None:
            return []
        stretches = _stretches(speakers)
        kept = _told_in_first_person(stretches, {p["id"]: quotes.parse(p) for p in chapter["paragraphs"]})
        return [(s.get("from"), s.get("name"), s.get("name") == k.get("name"))
                for s, k in zip(stretches, kept, strict=True)]

    def assigned(self):
        """`cast.read_assigned`, read once."""
        if self._assigned is None:
            self._assigned = cast.read_assigned(self.book_dir)
        return self._assigned

    def _narration_voice(self, paragraph, mark, stretches):
        """`(voice, speaker)` of narration at the paragraph. The voice is the narrator mark's
        character's, else that of the character named by the speaker stage's stretch, else the book's
        narrator's. `stretches` are those of `_told_in_first_person`. A mark of `cast.NARRATOR`, or of
        a character with no voice there, gives the book's narrator's voice. The speaker is that
        character's name, or None."""
        if mark is not None:
            if mark.get("character") == cast.NARRATOR:
                return self.voice, None
            found = cast.character(self.stored, mark.get("character"))
        else:
            name = None
            for stretch in stretches:
                if (stretch.get("from") or "") <= paragraph["id"]:
                    name = stretch.get("name")
            found = cast.by_name(self.stored, name)
        return self._character_voice(found, paragraph) or self.voice, _name(found)

    def _line_voice(self, quotation_id, said_in, assigned, speakers, paragraph, narration):
        """`(voice, speaker)` of text read in `paragraph` as the quotation of paragraph `said_in`,
        `narration` being `paragraph`'s narration `(voice, speaker)`. The voice is that of the
        quotation's assigned character, else its proposed speaker, else the narration voice; the
        speaker is that character's name, or None. A line assigned to `cast.NARRATOR` is
        `narration`."""
        line = cast.current(assigned, quotation_id, said_in)
        if line is None:
            found = cast.by_name(self.stored, _proposed(speakers, quotation_id))
        elif line.get("character") == cast.NARRATOR:
            return narration
        else:
            found = cast.character(self.stored, line.get("character"))
        return self._character_voice(found, paragraph) or narration[0], _name(found)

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


def _stretches(speakers):
    """The narrator stretches of a speakers file object, in book order."""
    return sorted((n for n in speakers["narrators"]
                   if isinstance(n, dict) and isinstance(n.get("from"), (str, type(None)))),
                  key=lambda n: n.get("from") or "")


def _told_in_first_person(stretches, parsed):
    """`stretches`, in book order, with the name set to None on each one whose narration has no I, me,
    my, mine or myself. A stretch runs from its `from` up to the next one's. `parsed` is
    `{paragraph id: quotes.Parsed}`."""
    starts = [stretch.get("from") or "" for stretch in stretches]
    result = []
    for stretch, start, end in zip(stretches, starts, starts[1:] + [None]):
        told = any(_FIRST_PERSON.search(span.text)
                   for paragraph_id, found in parsed.items()
                   if start <= paragraph_id and (end is None or paragraph_id < end)
                   for spans in found.sentences for span in spans if span.kind == "narration")
        result.append(stretch if told else {**stretch, "name": None})
    return result


class Teller(NamedTuple):
    resumes: str  # the chain head before this one
    source: str  # the quotation whose speaker this one takes


def _resumed(paragraphs, parsed, speakers, assigned, stored):
    """`{chain head: Teller}` for each chain head of one chapter that is read as the speaker of the
    chain head before it. `parsed` is `{paragraph id: quotes.Parsed}`, `stored` the cast or None."""
    continued = quotes.continuations(paragraphs)
    heads = [h for h in dict.fromkeys(region.head for region in quotes.carried(paragraphs).values())
             if h is not None and h not in continued]
    framing = set()  # the proposed speakers of the quotations that are neither a head nor a continuation
    for found in parsed.values():
        for q in found.quotations:
            name = _proposed(speakers, q.id)
            if name is not None and q.id not in continued and q.id not in heads:
                framing.add(cast.speaker_key(stored, name))
    index = {p["id"]: i for i, p in enumerate(paragraphs)}
    result = {}
    for earlier, head in zip(heads, heads[1:]):
        i = index[_paragraph_id(head)]
        if cast.current(assigned, head, paragraphs[i]) is not None or _narration(parsed[paragraphs[i]["id"]]):
            continue
        name = _proposed(speakers, head)
        if name is not None:
            before = _narration(parsed[paragraphs[i - 1]["id"]])
            if (cast.speaker_key(stored, name) in framing
                    or any(_names(before, n) for n in cast.names_of(stored, name))):
                continue
        result[head] = Teller(earlier, result[earlier].source if earlier in result else earlier)
    return result


def _narration(parsed):
    """The paragraph's narration that holds a letter or digit."""
    return " ".join(span.text for spans in parsed.sentences for span in spans
                    if span.kind == "narration" and any(char.isalnum() for char in span.text))


def _names(text, name):
    """True when a capitalized word of `name`, of three letters or more, is a whole word of `text`."""
    return any(len(word) >= 3 and word[0].isupper() and re.search(rf"\b{word}\b", text)
               for word in re.findall(r"[^\W\d_]+", name))


def _paragraph_id(quotation_id):
    return quotation_id.rpartition(".")[0]


def _sources(paragraphs, assigned):
    """`{quotation id: the ID of the quotation whose speaker it takes}` for each continuation: the
    latest one so far in its chain with a current assignment, else the chain's head."""
    by_id = {p["id"]: p for p in paragraphs}
    latest = {}
    result = {}
    for quotation_id, head in quotes.continuations(paragraphs).items():
        if cast.current(assigned, quotation_id, by_id[_paragraph_id(quotation_id)]) is not None:
            latest[head] = quotation_id
        result[quotation_id] = latest.get(head, head)
    return result


def _proposed(speakers, quotation_id):
    """The speaker stage's name for the quotation, or None."""
    proposal = speakers["lines"].get(quotation_id)
    name = proposal.get("speaker") if isinstance(proposal, dict) else None
    return name if isinstance(name, str) else None


def _name(character):
    return character["name"] if character is not None else None


def _join(sentence, spans, voiced):
    """The sentence's parts from its spans and their `(voice, speaker)`. Neighboring spans in one
    voice join; a joined part's speaker is the one its spans share, else None."""
    runs = []
    for span, (voice, speaker) in zip(spans, voiced, strict=True):
        if runs and runs[-1][1]["narrator_hash"] == voice["narrator_hash"]:
            runs[-1][0] += span.text
            runs[-1][2].add(speaker)
        else:
            runs.append([span.text, voice, {speaker}])
    said = [next(iter(speakers)) if len(speakers) == 1 else None for _, _, speakers in runs]
    if len(runs) == 1:
        return [Part(sentence["id"], sentence["text"], sentence["sha256"], runs[0][1], said[0])]
    return [Part(f"{sentence['id']}.part{n}", text, book.sha256_text(text), voice, speaker)
            for n, ((text, voice, _), speaker) in enumerate(zip(runs, said, strict=True), 1)]
