"""Describes voices: asks the language model how a character, or the book's narrator, sounds, and
writes `descriptions/<character id>.json`, or `descriptions/narrator.json` (see `cast.py`).

A character is asked about alone. Its prompt holds the paragraphs that name it, by any of its names,
and those it has a line in, at most `PASSAGE_CHARACTERS` characters of them, front matter left out.
The narrator's prompt holds whole paragraphs from up to `NARRATOR_CHAPTERS` chapters spread evenly
over the book, front matter left out, at most `PASSAGE_CHARACTERS` characters of them, and asks for one
voice that suits the book's tone from beginning to end.

The file records `input_sha`, the SHA-256 of the prompt, the model's name, revision and quantization
and the prompt's version (`PROMPT_VERSION`, or `NARRATOR_PROMPT_VERSION`). It also holds `ref_text`,
the line the samples read, so that a run started again designs them from the same words.

`describe` serves a voices job: a character is described when it has no file whose `input_sha` is
current, unless it has a voice or one of its seeds already has a sample. `describe_voice` serves a
design job with an empty description: it describes one speaker, voice or not, unless its file is
current or one of the job's seeds already has a sample, and fails when the answer cannot be used.
"""

import argparse
import hashlib
import json
import re
import sys
import time
from typing import NamedTuple

from booknar import atomic, book, cast, casting, design, narration, quotes, speakers

PROMPT_VERSION = 1
NARRATOR_PROMPT_VERSION = 1
PASSAGE_CHARACTERS = 24000  # of the book in one prompt
NARRATOR_CHAPTERS = 12  # the chapters the narrator's prompt takes passages from
NARRATOR_NAME = "the narrator"
LINE_CHARACTERS = 8000  # of those, for the paragraphs that hold a line but not a name
MAX_NEW_TOKENS = 400
STAND_IN = "the voice"  # the description in the prompt's example answer

PROMPT = """Below are passages from {title} by {author}. They name {name}{also}, or hold lines {name} speaks.

An actor will record {name}'s lines for an audiobook. Describe the voice the actor should use, in two or \
three plain sentences of at most 60 words in all. Give the sex, the age, the pitch, the accent, the pace and \
the manner of speaking.

Follow what the passages say or show about {name}. Where they say nothing, choose something that fits, and \
state it as plainly as the rest.

One recording of this voice is used for the whole book. Describe how {name} speaks most of the time, not how \
the voice changes from one moment to another.

Describe only what can be heard. Leave out the name, the occupation, the looks, the story and the other \
people in it.

Answer with JSON only, in this form:
{{"voice": "{stand_in}"}}

PASSAGES THAT NAME {upper}:

{named}

OTHER PASSAGES IN WHICH {upper} SPEAKS:

{spoken}"""

NARRATOR_PROMPT = """Below are passages from {title} by {author}, taken from chapters spread over the whole book.

An actor will read the whole book aloud as its narrator, for an audiobook. Describe the voice the actor \
should use, in two or three plain sentences of at most 60 words in all. Give the sex, the age, the pitch, \
the accent, the pace and the manner of speaking.

Choose one voice that suits the tone of the book from beginning to end. Where the passages do not settle \
something, choose what fits, and state it as plainly as the rest.

One recording of this voice is used for the whole book. Describe how the narrator speaks most of the \
time, not how the voice changes from one passage to another.

Describe only what can be heard. Leave out the names, the story and the people in it.

Answer with JSON only, in this form:
{{"voice": "{stand_in}"}}

PASSAGES:

{passages}"""

_VOICE = re.compile(r'"voice"\s*:\s*("(?:[^"\\]|\\.)*")', re.DOTALL)


class Passages(NamedTuple):
    named: list  # the text of each paragraph that names the character, in book order
    spoken: list  # that of each other paragraph the character has a line in
    lines: list  # each text a sample could read: each of the character's quotations, then its sentences


class Wanted(NamedTuple):
    character: dict  # its "id" and "name"; for the narrator, `cast.NARRATOR` and `NARRATOR_NAME`
    prompt: str
    ref_text: str | None  # None when the book has no line for the samples to read
    input_sha: str
    prompt_version: int = PROMPT_VERSION


def seed_map(text):
    """The JSON object `{character id: [seed, ...]}` of a worker's command line."""
    try:
        value = json.loads(text)
    except ValueError:
        value = None
    if not isinstance(value, dict) or not all(
            isinstance(seeds, list) and seeds and all(type(s) is int for s in seeds) for seeds in value.values()):
        raise argparse.ArgumentTypeError(f"{text!r} is not a JSON object of character IDs and their seeds")
    return value


def _pattern(names):
    """Matches any of `names` as whole words. A name with no capital letter matches in any case."""
    found = []
    for name in names:
        words = r"\s+".join(re.escape(word) for word in name.split())
        if words:
            found.append(f"(?i:{words})" if cast.is_label(name) else words)
    return re.compile(rf"(?<!\w)(?:{'|'.join(found)})(?!\w)")


def _clean(text):
    return " ".join(text.split()).strip(f" {quotes.OPEN}{quotes.CLOSE}")


def passages(book_dir, characters):
    """`{character id: Passages}` for each of `characters`, cast characters of the book."""
    found = casting.resolver(book_dir)
    patterns = {c["id"]: _pattern([c["name"], *c["aliases"]]) for c in characters}
    result = {c["id"]: Passages([], [], []) for c in characters}
    for chapter in narration.load_book(book_dir)["chapters"]:
        if chapter["front_matter"]:
            continue
        by_id = {line["id"]: line for line in found.lines(chapter)}
        for p in chapter["paragraphs"]:
            parsed = quotes.parse(p)
            text = " ".join(s["text"] for s in p["sentences"])
            said = {}  # character ID to the quotations of the paragraph it speaks
            for q in parsed.quotations:
                line = by_id[q.id]
                source = by_id[line["of"]] if line["state"] == "continues" else line
                said.setdefault(source.get("character"), []).append(q.id)
            for character_id, of in result.items():
                if patterns[character_id].search(text):
                    of.named.append(text)
                elif character_id in said:
                    of.spoken.append(text)
                for quotation_id in said.get(character_id, ()):
                    pieces = [_clean("".join(span.text for span in spans if span.quotation == quotation_id))
                              for spans in parsed.sentences]
                    pieces = [piece for piece in pieces if piece]
                    of.lines.extend([" ".join(pieces), *pieces])
    return result


def own_line(lines):
    """The first of `lines` with a number of words in `design.LINE_WORDS` that reads as whole
    sentences, else the first with such a number, else None."""
    fit = [t for t in lines if book.word_count(t) in design.LINE_WORDS and len(t) <= design.MAX_TEXT]
    return next((t for t in fit if t[0].isupper() and t[-1] in ".!?"), fit[0] if fit else None)


def _take(texts, room):
    """The paragraphs of `texts` that fit in `room` characters, taken in order, or the start of the
    first one when none does."""
    taken, left = [], room
    for text in texts:
        if len(text) <= left:
            taken.append(text)
            left -= len(text)
    return taken or [text[:room] for text in texts[:1]]


def prompt(b, character, found):
    """The prompt for `character`, `found` being its `Passages` in the book `b`."""
    spoken = _take(found.spoken, LINE_CHARACTERS)
    named = _take(found.named, PASSAGE_CHARACTERS - sum(map(len, spoken)))
    name = character["name"]
    others = [a for a in character["aliases"] if cast.name_key(a) != cast.name_key(name)]
    return PROMPT.format(title=b["title"], author=b["author"], name=name, upper=name.upper(), stand_in=STAND_IN,
                         also=f" (also called {', '.join(others)})" if others else "",
                         named="\n\n".join(named) or "(none)", spoken="\n\n".join(spoken) or "(none)")


def narrator_passages(b):
    """The paragraphs of the narrator's prompt for the book `b`: from each of up to `NARRATOR_CHAPTERS`
    chapters spread evenly over those that are not front matter, the first and last included, the whole
    paragraphs that fit in its even share of `PASSAGE_CHARACTERS`, in book order."""
    chapters = [c for c in b["chapters"] if not c["front_matter"]]
    count = min(NARRATOR_CHAPTERS, len(chapters))
    if count == 0:
        return []
    picked = [chapters[0]] if count == 1 else \
        [chapters[round(i * (len(chapters) - 1) / (count - 1))] for i in range(count)]
    room = PASSAGE_CHARACTERS // count
    return [text for c in picked
            for text in _take([" ".join(s["text"] for s in p["sentences"]) for p in c["paragraphs"]], room)]


def narrator_prompt(b):
    """The prompt for the narrator of the book `b`."""
    return NARRATOR_PROMPT.format(title=b["title"], author=b["author"], stand_in=STAND_IN,
                                  passages="\n\n".join(narrator_passages(b)) or "(none)")


def input_sha(text, model, version=PROMPT_VERSION):
    """SHA-256 of the prompt, the model's name, revision and quantization, and the prompt's version."""
    data = [text, model["model"], model["revision"], model["quantization"], version]
    return hashlib.sha256(json.dumps(data).encode("utf-8")).hexdigest()


def parse(text):
    """The description in an answer, on one line, or None when it has none that `design.check` accepts."""
    match = _VOICE.search(text)
    if match is None:
        return None
    try:
        description = " ".join(json.loads(match.group(1), strict=False).split())
    except ValueError:
        return None
    if not description or len(description) > design.MAX_TEXT or cast.name_key(description) == STAND_IN:
        return None
    return description


def _unvoiced(book_dir, seeds):
    """The cast's characters that `seeds` names and that have no voice, in its order."""
    stored = cast.read(book_dir)
    found = [cast.character(stored, character_id) for character_id in seeds] if stored else []
    return [c for c in found if c is not None and not c["voices"]]


def wanted(book_dir, seeds, model):
    """A `Wanted` for each character of `seeds`, `{character id: its samples' seeds}`, to be described
    with `model`, a `speakers.identity`."""
    asked = [c for c in _unvoiced(book_dir, seeds)
             if all(design.read(book_dir, seed) is None for seed in seeds[c["id"]])]
    if not asked:
        return []
    b = narration.load_book(book_dir)
    found = passages(book_dir, asked)
    offered = design.sample_lines(book_dir)
    result = []
    for character in asked:
        text = prompt(b, character, found[character["id"]])
        sha = input_sha(text, model)
        kept = cast.read_description(book_dir, character["id"])
        if kept is None or kept.get("input_sha") != sha:
            line = own_line(found[character["id"]].lines) or (offered[0]["text"] if offered else None)
            result.append(Wanted(character, text, line, sha))
    return result


def wanted_voice(book_dir, speaker, ref_text, seeds, model):
    """A `Wanted` for `speaker`, a cast ID or `cast.NARRATOR`, whose samples read `ref_text` with
    `seeds`, to be described with `model`, a `speakers.identity`; None when its description's
    `input_sha` is current, or it has a description and one of `seeds` already has a sample. Raises
    `cast.Unknown` when the cast has no such character."""
    b = narration.load_book(book_dir)
    if speaker == cast.NARRATOR:
        character, text, version = {"id": cast.NARRATOR, "name": NARRATOR_NAME}, narrator_prompt(b), \
            NARRATOR_PROMPT_VERSION
    else:
        stored = cast.read(book_dir)
        character = cast.character(stored, speaker) if stored else None
        if character is None:
            raise cast.Unknown(f"the cast has no character {speaker!r}")
        text, version = prompt(b, character, passages(book_dir, [character])[speaker]), PROMPT_VERSION
    sha = input_sha(text, model, version)
    kept = cast.read_description(book_dir, speaker)
    sampled = any(design.read(book_dir, seed) is not None for seed in seeds)
    if kept is not None and (kept.get("input_sha") == sha or sampled):
        return None
    return Wanted(character, text, ref_text, sha, version)


def samples(book_dir, seeds):
    """A `design.Samples` for each character of `seeds` that has a description and no voice."""
    result = []
    for c in _unvoiced(book_dir, seeds):
        record = cast.read_description(book_dir, c["id"])
        if record is not None:
            result.append(design.Samples(record["description"], record["ref_text"], seeds[c["id"]], c["id"]))
    return result


def describe(book_dir, seeds, *, model_folder, open_model, elite_running, pause_requested=None, report=None,
             out=sys.stdout, clock=time.monotonic, wallclock=time.time):
    """Writes the description of each of `wanted`'s characters. Returns the number written.

    `open_model()` is called only when there is one to write; it returns what `speakers.attribute`
    takes. `elite_running()` and `pause_requested()` are checked before that and before each
    character, as `narration.narrate` checks them. `report(kind, text, record)` receives a `"plan"`
    message, then for each character a `"description"` message, or a `"skipped"` one when its answer
    cannot be read, its prompt does not fit the card, or the book has no line for its samples; by
    default `text` is printed to `out`.
    """
    model = speakers.identity(model_folder)
    return len(_describe_all(book_dir, wanted(book_dir, seeds, model), model, open_model, elite_running,
                             pause_requested, report or _printer(out), clock, wallclock)[0])


def describe_voice(book_dir, speaker, ref_text, seeds, *, model_folder, open_model, elite_running,
                   pause_requested=None, report=None, out=sys.stdout, clock=time.monotonic, wallclock=time.time):
    """Writes the description of `speaker`, a cast ID or `cast.NARRATOR`, when `wanted_voice` wants
    one, as `describe` does. Returns 1 when it wrote it, 0 when there was none to write. Raises
    `speakers.SpeakersError` when the answer cannot be read or the prompt does not fit the card."""
    model = speakers.identity(model_folder)
    todo = [w for w in [wanted_voice(book_dir, speaker, ref_text, seeds, model)] if w is not None]
    made, reasons = _describe_all(book_dir, todo, model, open_model, elite_running, pause_requested,
                                  report or _printer(out), clock, wallclock)
    if reasons:
        raise speakers.SpeakersError(f"Gemma did not describe the voice: {reasons[0]}. Type a description of "
                                     f"the voice")
    return len(made)


def _printer(out):
    def report(kind, text, record):
        print(text, file=out, flush=True)
    return report


def _describe_all(book_dir, todo, model, open_model, elite_running, pause_requested, report, clock, wallclock):
    """Writes the description of each of `todo`, a list of `Wanted`. Returns `(the IDs written, the
    reason each other one was not)`."""
    total = len(todo)
    report("plan", f"{total} voice{'' if total == 1 else 's'} to describe with {model['model']}",
           {"run_done": 0, "run_total": total})
    made, reasons = [], []
    if not todo:
        return made, reasons
    narration.guard(elite_running, pause_requested)
    llm = open_model()
    for n, (character, text, ref_text, sha, version) in enumerate(todo, 1):
        narration.guard(elite_running, pause_requested)
        started = clock()
        line = {"character": character["id"], "name": character["name"], "run_done": n, "run_total": total}
        description, reason = None, "the book has no line of 10 to 20 words for the samples to read"
        if ref_text is not None:
            try:
                answer = llm.answer(text, MAX_NEW_TOKENS)
                description, reason = parse(answer.text), f"cannot read the answer {answer.text[:200]!r}"
            except speakers.TooLong as e:
                reason = str(e)
        if description is None:
            report("skipped", f"{character['name']}  not described: {reason}  run {n}/{total}",
                   dict(line, reason=reason))
            reasons.append(reason)
            continue
        narration.keep(book_dir)
        atomic.write_json(cast.description_path(book_dir, character["id"]), {
            "format": cast.DESCRIPTION_FORMAT, "version": cast.DESCRIPTION_VERSION, "character": character["id"],
            "name": character["name"], "description": description, "ref_text": ref_text, "input_sha": sha, **model,
            "prompt_version": version, "made_at": narration.utc_stamp(wallclock())})
        seconds = round(clock() - started, 1)
        report("description", f"{character['name']}: {description}  run {n}/{total}  {seconds:.0f} s",
               dict(line, description=description, ref_text=ref_text, seconds=seconds,
                    prompt_tokens=answer.prompt_tokens, output_tokens=answer.output_tokens, **llm.memory()))
        made.append(character["id"])
    return made, reasons
