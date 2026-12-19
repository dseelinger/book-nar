"""The speaker stage: asks a language model who speaks each quotation of a chapter and who narrates
each stretch of it, and writes the chapter's `speakers/<chapter id>.json` (see `cast.py`).

A chapter is attributed alone, from its own text: no other chapter and no cast is in its prompt. Its
file records `input_sha`, the SHA-256 of the chapter's `sha256`, the model's name, revision and
quantization, `PROMPT_VERSION`, `WINDOW_TOKENS` and `CONTEXT_CHARACTERS`. A chapter is run when it
has no file or its file's `chapter_sha` is not the chapter's `sha256`. A file made from the current
text with another model or prompt is kept, reported as older, and run again only with `again`. A file
whose `input_sha` is current is never run again. The stage never writes `speakers/assigned.jsonl`.

A chapter whose prompt is at most `WINDOW_TOKENS` tokens, by the model's count, is asked whole. A
longer one is cut into windows of whole paragraphs, each asked only about its own quotations, with up
to `CONTEXT_CHARACTERS` characters of the paragraphs before it shown without IDs. A paragraph that is
over the limit by itself is a window of its own.

A quotation that continues one from an earlier paragraph (`quotes.continuations`) is not asked about.
A window that begins inside such a quotation is told who speaks it, when an earlier window said.

A quotation the answer leaves out, or names under an ID the prompt did not give, gets speaker null.
An answer cut at the token limit is asked again, with the same window, for the quotations not yet
answered, until an answer is not cut or answers nothing new. A re-ask lists no more quotations than
keep it within `WINDOW_TOKENS`; the rest are asked after it. A chapter with a window too long for the
card's memory is reported and left without a file, so it still waits for its speakers, and the run
carries on.

A run that leaves no chapter of the book waiting, front matter left out, then asks the model once which
of the names proposed mean one person, and writes `speakers/groups.json` (see `grouping.py`). It is
asked when the file was not made from the current speakers files, or was made with another model or
prompt and `again` is given; with fewer than two names the file is written without asking. An answer
that cannot be read, or a prompt too long for the card, is reported and leaves no file.

One run at a time holds `attributing.lock` in the book's state folder (see `home`). This module
imports torch and transformers only in `GemmaModel`.
"""

import hashlib
import json
import os
import re
import sys
import time
from typing import NamedTuple

from booknar import atomic, cast, gpu, grouping, home, narration, quotes

PROMPT_VERSION = 3
WINDOW_TOKENS = 9000  # the longest prompt, by the model's count, of a window of more than one paragraph
CONTEXT_CHARACTERS = 3000  # of the paragraphs shown ahead of a window
BACKEND = "transformers"
QUANTIZATION = "bnb-nf4"
LOCK = "attributing.lock"
INSTALLED = "installed.json"  # a model folder's record from `setup`: its repo and revision
NARRATOR_TOKENS = 1000
TOKENS_PER_QUOTATION = 40
MAX_NEW_TOKENS = 8192
STAND_IN = "speaker name"  # each speaker in the prompt's example answer
UNKNOWN = {"", "unknown", "none", "null", STAND_IN}

INTRODUCTION = """Below is a chapter of a novel. Each paragraph starts with its ID in square brackets, \
like [{paragraph}]. Each quotation has its ID in square brackets just before it, like [{quotation}]“…”. A \
quotation that runs over several paragraphs opens each of them with “ and has one ID, before its first \
paragraph."""

FULL = """{introduction}

1. Narrators. Split the chapter into stretches by who narrates them. Narration is the text outside \
quotation marks. A new stretch starts where the narrator changes, such as a journal entry, diary or \
letter by another writer, or a character who starts telling a story in the first person, outside \
quotation marks. For each stretch give the ID of its first paragraph and the name of \
the character who narrates it (who "I" is). If the narrator is not a character in the story, write null.

2. Speakers. For every quotation ID, say who speaks it (or thinks it, if it is a thought). Use the \
character's name as the book gives it. If the book has not named the character yet, use the book's own \
words for them, for example "the waiter". If you cannot tell who speaks, write "unknown". A story told \
inside quotation marks is spoken by its teller, not by the people in it.

Answer with JSON only, in this form, with the narrators first and then one entry for every quotation ID, \
in order:
{{"narrators": [{{"from": "{paragraph}", "name": null}}], "lines": {example}}}

CHAPTER:

{text}"""

CONTEXT = """The end of what came before, for context only. Do not answer for it:

{context}

The part to answer for:

{text}"""

AGAIN = """{introduction}

For each of these quotation IDs, say who speaks it (or thinks it, if it is a thought): {ids}.

Use the character's name as the book gives it. If the book has not named the character yet, use the \
book's own words for them, for example "the waiter". If you cannot tell who speaks, write "unknown". A \
story told inside quotation marks is spoken by its teller, not by the people in it.

Answer with JSON only, in this form, one entry for each of those IDs, in order:
{{"lines": {example}}}

CHAPTER:

{text}"""

BEGINS_INSIDE = "The part to answer for begins inside a quotation spoken by {name}."
_NAME_ROOM = " ".join([STAND_IN] * 6)  # stands for the teller's name while a window is measured

_STRING = r'"(?:[^"\\]|\\.)*"'
_LINE = re.compile(r'"(c\d+\.p\d+\.q\d+)"\s*:\s*(?:\{\s*"speaker"\s*:\s*)?(' + _STRING + r"|null)")
_FROM = re.compile(r'"from"\s*:\s*"(c\d+\.p\d+)"')
_NAME = re.compile(r'"name"\s*:\s*(' + _STRING + r"|null)")
_OBJECT = re.compile(r"\{[^{}]*\}")


class SpeakersError(ValueError):
    pass


class TooLong(SpeakersError):
    """The model ran out of GPU memory on a prompt."""


class Answer(NamedTuple):
    text: str
    cut: bool  # True when the answer stopped at the token limit
    prompt_tokens: int = 0
    output_tokens: int = 0


class Window(NamedTuple):
    chapter: dict  # the chapter, with only the paragraphs this window answers for
    context: list  # the paragraphs before them, shown without IDs
    continued: dict  # `quotes.continuations` of the whole chapter
    inside: str | None  # the quotation of an earlier window that the first paragraph continues


class Asked(NamedTuple):
    answer: Answer
    memory: dict  # the model's `memory()` after the answer


class Planned(NamedTuple):
    chapter: dict
    state: str  # "new": no current file; "older": made with another model or prompt; "current"


def _held_message(book_dir, who):
    return f"{book_dir} is being attributed by {who}; nothing started"


def holding(book_dir, wallclock=time.time):
    """Holds the book's speaker stage lock for the `with` block. Raises `narration.Held` while another
    handle holds it, and `narration.Refused` as `narration.check` does."""
    return narration.locked(narration.lock_path(book_dir, LOCK), lambda who: _held_message(book_dir, who), wallclock)


def holder(book_dir, now=time.time):
    """The refusal message while another handle holds the book's speaker stage lock, else None."""
    folder = home.folder(book_dir)
    return folder and narration.lock_holder(os.path.join(folder, LOCK), lambda who: _held_message(book_dir, who), now)


def blocked(book_dir):
    """Why a speakers run would not start now, as `home.refusal` or `holder` says, or None."""
    return home.refusal(book_dir) or holder(book_dir)


def identity(model_folder):
    """The model's `backend`, `model` (its folder name), `revision` (from the folder's `installed.json`,
    else None) and `quantization`."""
    revision = None
    try:
        with open(os.path.join(model_folder, INSTALLED), encoding="utf-8") as f:
            record = json.load(f)
        if isinstance(record, dict) and isinstance(record.get("revision"), str):
            revision = record["revision"]
    except (OSError, ValueError):
        pass
    return {"backend": BACKEND, "model": os.path.basename(os.path.normpath(model_folder)), "revision": revision,
            "quantization": QUANTIZATION}


def input_sha(chapter, model):
    """SHA-256 of the chapter's `sha256`, the model's name, revision and quantization, `PROMPT_VERSION`,
    `WINDOW_TOKENS` and `CONTEXT_CHARACTERS`."""
    data = [chapter["sha256"], model["model"], model["revision"], model["quantization"], PROMPT_VERSION,
            WINDOW_TOKENS, CONTEXT_CHARACTERS]
    return hashlib.sha256(json.dumps(data).encode("utf-8")).hexdigest()


def quotation_ids(chapter, continued=None):
    """The IDs of the quotations the model is asked about, in book order: every one that does not
    continue another. `continued` is `quotes.continuations` of the whole chapter, and must be given
    when `chapter` holds only some of its paragraphs."""
    if continued is None:
        continued = quotes.continuations(chapter["paragraphs"])
    return [q.id for p in chapter["paragraphs"] for q in quotes.parse(p).quotations if q.id not in continued]


def chapter_text(chapter, continued=None):
    """The chapter as the prompt gives it: one paragraph a line, after a blank line, each starting with
    `[<paragraph id>]`, its sentences joined by spaces, and `[<quotation id>]` before the open quote
    mark of each quotation of `quotation_ids`."""
    if continued is None:
        continued = quotes.continuations(chapter["paragraphs"])
    out = []
    for p in chapter["paragraphs"]:
        marked = set()
        sentences = []
        for spans in quotes.parse(p).sentences:
            text = ""
            for span in spans:
                piece = span.text
                if span.quotation is not None and span.quotation not in marked and span.quotation not in continued:
                    marked.add(span.quotation)
                    at = piece.find(quotes.OPEN)
                    if at < 0:
                        at = len(piece) - len(piece.lstrip())
                    piece = f"{piece[:at]}[{span.quotation}]{piece[at:]}"
                text += piece
            sentences.append(text)
        out.append(f"[{p['id']}] " + " ".join(sentences))
    return "\n\n".join(out)


def _example(ids):
    shown = ids[:2] or ["c000.p001.q1"]
    return "{" + ", ".join(f'"{i}": "{STAND_IN}"' for i in shown) + "}"


def _plain(paragraph):
    return " ".join(s["text"] for s in paragraph["sentences"])


def prompt(chapter, ids=None, context=(), continued=None, teller=None):
    """The prompt for the chapter. With `ids`, it asks again only for those quotations' speakers;
    without, for the narrators and every quotation's speaker. `context` paragraphs are shown ahead of
    the chapter's, as text with no IDs. `continued` is as in `quotation_ids`. `teller` is who speaks
    the quotation the chapter's first paragraph continues, and is said ahead of the context."""
    if continued is None:
        continued = quotes.continuations(chapter["paragraphs"])
    every = quotation_ids(chapter, continued)
    first = chapter["paragraphs"][0]["id"] if chapter["paragraphs"] else f"{chapter['id']}.p001"
    introduction = INTRODUCTION.format(paragraph=first, quotation=every[0] if every else f"{first}.q1")
    text = chapter_text(chapter, continued)
    if context:
        text = CONTEXT.format(context="\n\n".join(_plain(p) for p in context), text=text)
    if teller is not None:
        text = BEGINS_INSIDE.format(name=teller) + "\n\n" + text
    if ids is None:
        return FULL.format(introduction=introduction, paragraph=first, example=_example(every), text=text)
    return AGAIN.format(introduction=introduction, ids=", ".join(ids), example=_example(list(ids)), text=text)


def _name(token):
    if token == "null":
        return None
    try:
        name = json.loads(token)
    except ValueError:
        return None
    if not isinstance(name, str) or " ".join(name.split()).casefold() in UNKNOWN:
        return None
    return " ".join(name.split())


def parse(text, ids, paragraph_ids=()):
    """`(lines, narrators)` read from an answer, which may be cut short or not quite JSON.

    `lines` maps each ID of `ids` that the answer gives to its speaker's name, or None for "unknown";
    the first entry for an ID wins and an ID not in `ids` is ignored. `narrators` is the stretches
    whose first paragraph is in `paragraph_ids`, each `{"from", "name"}`, in book order.
    """
    wanted = set(ids)
    lines = {}
    for match in _LINE.finditer(text):
        qid = match.group(1)
        if qid in wanted and qid not in lines:
            lines[qid] = _name(match.group(2))
    known = set(paragraph_ids)
    stretches = {}
    for match in _OBJECT.finditer(text):
        start, name = _FROM.search(match.group()), _NAME.search(match.group())
        if start and name and start.group(1) in known and start.group(1) not in stretches:
            stretches[start.group(1)] = _name(name.group(1))
    return lines, [{"from": f, "name": stretches[f]} for f in sorted(stretches)]


def budget(quotations):
    """The token limit of an answer that gives the narrators and `quotations` speakers."""
    return min(NARRATOR_TOKENS + TOKENS_PER_QUOTATION * quotations, MAX_NEW_TOKENS)


def _context_before(paragraphs, start):
    """The paragraphs just before `paragraphs[start]`, whole, at most `CONTEXT_CHARACTERS` of text."""
    first, length = start, 0
    while first and length + len(_plain(paragraphs[first - 1])) <= CONTEXT_CHARACTERS:
        first -= 1
        length += len(_plain(paragraphs[first]))
    return paragraphs[first:start]


def windows(chapter, tokens, window_tokens=WINDOW_TOKENS):
    """The chapter's `Window`s, in book order: the whole chapter when `tokens(prompt)` is at most
    `window_tokens`, else runs of paragraphs, each taking its next paragraph while its prompt, context
    included, stays at most that. Every window has at least one paragraph."""
    paragraphs = chapter["paragraphs"]
    continued = quotes.continuations(paragraphs)
    if len(paragraphs) < 2 or tokens(prompt(chapter, continued=continued)) <= window_tokens:
        return [Window(chapter, [], continued, None)]
    regions = quotes.carried(paragraphs)
    result = []
    start = 0
    while start < len(paragraphs):
        context = _context_before(paragraphs, start)
        region = regions.get(paragraphs[start]["id"])
        inside = region.head if region else None
        teller = None if inside is None else _NAME_ROOM
        end = start + 1
        while end < len(paragraphs) and tokens(prompt(
                dict(chapter, paragraphs=paragraphs[start:end + 1]), context=context, continued=continued,
                teller=teller)) <= window_tokens:
            end += 1
        result.append(Window(dict(chapter, paragraphs=paragraphs[start:end]), context, continued, inside))
        start = end
    return result


def _ask_window(model, window, window_tokens, teller=None):
    """`(lines, narrators, asked)` of one window, `asked` being the `Asked` of each ask."""
    part, context, continued, _ = window
    ids = quotation_ids(part, continued)

    def text_for(asked_ids=None):
        return prompt(part, asked_ids, context, continued, teller)

    answer = model.answer(text_for(), budget(len(ids)))
    asked = [Asked(answer, model.memory())]
    lines, narrators = parse(answer.text, ids, [p["id"] for p in part["paragraphs"]])
    left_out = False  # whether the last re-ask had to leave quotations for the next one
    while answer.cut or left_out:
        remaining = [i for i in ids if i not in lines]
        if not remaining:
            break
        asking = list(remaining)
        # A window that is over the limit even for one quotation is re-asked for all of them.
        if model.tokens(text_for(remaining[:1])) <= window_tokens:
            while len(asking) > 1 and model.tokens(text_for(asking)) > window_tokens:
                asking.pop()
        left_out = len(asking) < len(remaining)
        answer = model.answer(text_for(asking), budget(len(asking)))
        asked.append(Asked(answer, model.memory()))
        found, _ = parse(answer.text, asking)
        if not found:
            break
        lines.update(found)
    return {i: lines.get(i) for i in ids}, narrators, asked


def ask(model, chapter, window_tokens=WINDOW_TOKENS):
    """Asks `model` about the chapter, window by window. Returns `(lines, narrators, asked)`: every
    ID of `quotation_ids` mapped to a speaker or None, the narrator stretches, and for each window the
    `Asked` of each of its asks."""
    lines, narrators, asked = {}, [], []
    for window in windows(chapter, model.tokens, window_tokens):
        found, stretches, of_window = _ask_window(model, window, window_tokens, lines.get(window.inside))
        lines.update(found)
        asked.append(of_window)
        for stretch in stretches:
            if not narrators or stretch["name"] != narrators[-1]["name"]:
                narrators.append(stretch)
    return lines, narrators, asked


def _stored(book_dir, chapter):
    """The chapter's speakers file object when it is a speakers file for this chapter that
    `cast.read_speakers` would read apart from its `chapter_sha`, else None."""
    try:
        with open(cast.speakers_path(book_dir, chapter["id"]), encoding="utf-8") as f:
            record = json.load(f)
    except (OSError, ValueError):
        return None
    if not (isinstance(record, dict) and record.get("format") == cast.SPEAKERS_FORMAT
            and record.get("version") == cast.SPEAKERS_VERSION and record.get("chapter") == chapter["id"]
            and isinstance(record.get("lines"), dict) and isinstance(record.get("narrators"), list)):
        return None
    return record


def plan(chapters, book_dir, model):
    """A `Planned` for each of `chapters`, in order."""
    result = []
    for c in chapters:
        stored = _stored(book_dir, c)
        if stored is None or stored.get("chapter_sha") != c["sha256"]:
            state = "new"
        elif stored.get("input_sha") != input_sha(c, model):
            state = "older"
        else:
            state = "current"
        result.append(Planned(c, state))
    return result


def record(chapter, model, lines, narrators, made_at):
    """The chapter's speakers file object."""
    return {"format": cast.SPEAKERS_FORMAT, "version": cast.SPEAKERS_VERSION, "chapter": chapter["id"],
            "chapter_sha": chapter["sha256"], "input_sha": input_sha(chapter, model), **model,
            "prompt_version": PROMPT_VERSION, "made_at": made_at,
            "lines": {qid: {"speaker": name} for qid, name in lines.items()}, "narrators": narrators}


def _plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def _chapter_line(chapter, lines, narrators, asked):
    """The `"chapter"` record's figures from the answers. Memory figures are the peaks over every ask,
    and `window_allocated_mb` lists each window's."""
    every = [a for window in asked for a in window]
    line = {"chapter": chapter["id"], "title": chapter["title"], "quotations": len(lines),
            "unattributed": sum(name is None for name in lines.values()), "narrators": len(narrators),
            "windows": len(asked), "asks": len(every), "cut": any(window[-1].answer.cut for window in asked),
            "prompt_tokens": max(a.answer.prompt_tokens for a in every),
            "output_tokens": sum(a.answer.output_tokens for a in every)}
    for key in every[0].memory:
        line[key] = max(a.memory[key] for a in every)
    if "allocated_mb" in line:
        line["window_allocated_mb"] = [max(a.memory["allocated_mb"] for a in window) for window in asked]
    return line


def attribute(book_dir, *, model_folder, open_model, elite_running, pause_requested=None, numbers=None,
              again=False, report=None, out=sys.stdout, clock=time.monotonic, wallclock=time.time,
              window_tokens=WINDOW_TOKENS):
    """Attributes the chosen chapters' quotations, those numbered or every chapter but front matter.
    Returns the number of chapters written.

    A book with speakers off is reported and left alone. `open_model()` is called only when there is
    a chapter to run; it returns an object with `answer(prompt, max_new_tokens)`, giving an `Answer`,
    `tokens(prompt)`, giving a prompt's token count, and `memory()`. A `window_tokens` other than the
    default is for tests: `input_sha` does not record it. `elite_running()` and `pause_requested()`
    are checked before that and before each chapter, as `narration.narrate` checks them.
    `report(kind, text, record)` receives the `"plan"` message, a `"chapter"` message after each
    chapter is written and a `"groups"` message when the names are grouped or cannot be; by default
    `text` is printed to `out`. A chapter's file is written whole when every window's answers are in,
    so a killed run loses at most the chapter in progress. A chapter with an ask that raises `TooLong`
    gets a `"skipped"` message instead. The names are grouped as the module says, with the model
    already loaded when a chapter was run, after the same checks as a chapter.
    """
    if report is None:
        def report(kind, text, record):
            print(text, file=out, flush=True)
    b = narration.load_book(book_dir)
    chapters = narration.select(b, numbers)
    try:
        stored = cast.read(book_dir)
    except cast.CastError as e:
        raise SpeakersError(str(e)) from None
    if not cast.is_on(stored):
        report("plan", "speakers are off for this book; nothing to attribute",
               {"run_done": 0, "run_total": 0, "off": True})
        return 0
    model = identity(model_folder)
    with holding(book_dir, wallclock):
        planned = plan(chapters, book_dir, model)
        todo = [p.chapter for p in planned if p.state == "new" or again and p.state == "older"]
        older = sum(p.state == "older" for p in planned)
        text = f"{_plural(len(todo), 'chapter')} to attribute with {model['model']}"
        if older and not again:
            text += f"; {_plural(older, 'chapter')} made with an older prompt or model kept (--again runs them)"
        report("plan", text, {"run_done": 0, "run_total": len(todo), "current": sum(p.state == "current" for p in planned),
                              "older": older, "again": again})
        llm = None

        def opened():
            nonlocal llm
            if llm is None:
                llm = open_model()
            return llm

        if todo:
            narration.guard(elite_running, pause_requested)
            opened()
        made = 0
        for n, c in enumerate(todo, 1):
            narration.guard(elite_running, pause_requested)
            started = clock()
            try:
                lines, narrators, asked = ask(llm, c, window_tokens)
            except TooLong as e:
                report("skipped", f"{c['id']} {c['title']}  not attributed: {e}  run {n}/{len(todo)}",
                       {"chapter": c["id"], "title": c["title"], "reason": str(e), "run_done": n, "run_total": len(todo)})
                continue
            narration.keep(book_dir)
            atomic.write_json(cast.speakers_path(book_dir, c["id"]),
                              record(c, model, lines, narrators, narration.utc_stamp(wallclock())))
            line = dict(_chapter_line(c, lines, narrators, asked), seconds=round(clock() - started, 1),
                        run_done=n, run_total=len(todo))
            peak = f"  peak {line['allocated_mb']:,} MB" if "allocated_mb" in line else ""
            cut_into = f"{line['windows']} windows, " if line["windows"] > 1 else ""
            report("chapter", f"{c['id']} {c['title']}  {_plural(len(lines), 'quotation')}, "
                              f"{line['unattributed']} unattributed, {cut_into}"
                              f"{_plural(len(narrators), 'narrator stretch')}  run {n}/{len(todo)}  "
                              f"{line['seconds']:.0f} s{peak}", line)
            made += 1
        if all(cast.read_speakers(book_dir, c) is not None for c in narration.select(b)):
            group(book_dir, b, model, opened, elite_running=elite_running, pause_requested=pause_requested,
                  again=again, report=report, window_tokens=window_tokens, clock=clock, wallclock=wallclock)
        return made


def group(book_dir, b, model, opened, *, elite_running, pause_requested, again, report, window_tokens,
          clock=time.monotonic, wallclock=time.time):
    """Writes the book's `groups.json` when the module docstring says it is asked. `opened()` returns
    the model, loading it on the first call. Returns True when it wrote the file."""
    found = grouping.names(book_dir, b)
    sha = grouping.names_sha(found)
    held = grouping.state(grouping.read(book_dir), sha, grouping.input_sha(sha, model, WINDOW_TOKENS))
    if held == "current" or held == "older" and not again:
        return False
    started = clock()
    groups, asked, line = [], len(found), {"names": len(found)}
    if len(found) >= 2:
        narration.guard(elite_running, pause_requested)
        llm = opened()
        text, asked = grouping.fit(b, found, llm.tokens, window_tokens)
        reason = None
        if asked < 2:
            reason = f"the prompt for two names is over {window_tokens:,} tokens"
        else:
            try:
                answer = llm.answer(text, grouping.budget(asked))
                groups = grouping.parse(answer.text, [n.name for n in found[:asked]])
                line.update(prompt_tokens=answer.prompt_tokens, output_tokens=answer.output_tokens, **llm.memory())
                if groups is None:
                    reason = f"cannot read the answer {answer.text[:200]!r}"
            except TooLong as e:
                reason = str(e)
        if reason is not None:
            report("groups", f"names not grouped: {reason}", dict(line, grouped=False, reason=reason))
            return False
    narration.keep(book_dir)
    atomic.write_json(grouping.path(book_dir), grouping.record(found, asked, groups, model, sha,
                                                               narration.utc_stamp(wallclock()), WINDOW_TOKENS))
    line.update(grouped=True, asked=asked, left_out=len(found) - asked, groups=len(groups),
                seconds=round(clock() - started, 1))
    left = f"; {_plural(line['left_out'], 'name')} did not fit" if line["left_out"] else ""
    report("groups", f"{_plural(asked, 'name')} grouped into {_plural(len(groups), 'group')}{left}  "
                     f"{line['seconds']:.0f} s", line)
    return True


class GemmaModel:
    """Gemma, quantized to NF4 on load. `cap` is `(cap MB, free MB, total MB)` as in `engine.QwenEngine`."""

    def __init__(self, model, tokenizer, torch, cap=None):
        self._model = model
        self._tokenizer = tokenizer
        self._torch = torch
        self.cap = cap
        eos = model.generation_config.eos_token_id
        self._eos = set(eos if isinstance(eos, list) else [] if eos is None else [eos])

    @classmethod
    def load(cls, model_folder):
        """Caps PyTorch as `engine.QwenEngine.load` does, then loads the model on `cuda:0`. Raises
        OSError when too little memory is free."""
        import torch
        import transformers
        import transformers.modeling_utils as loading

        # The loader's warm-up reserves memory for the unquantized size and runs out under the cap.
        loading.caching_allocator_warmup = lambda *args, **kwargs: None
        mb = 1 << 20
        free, total = (round(b / mb) for b in torch.cuda.mem_get_info(0))
        held = round(torch.cuda.memory_reserved(0) / mb)
        try:
            cap_mb, fraction = gpu.memory_cap(free, total, held_mb=held)
        except ValueError as e:
            raise OSError(str(e)) from None
        torch.cuda.set_per_process_memory_fraction(fraction, 0)
        quantization = transformers.BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4",
                                                       bnb_4bit_compute_dtype=torch.bfloat16)
        tokenizer = transformers.AutoTokenizer.from_pretrained(model_folder)
        model = transformers.AutoModelForCausalLM.from_pretrained(
            model_folder, device_map="cuda:0", dtype=torch.bfloat16, quantization_config=quantization)
        return cls(model, tokenizer, torch, cap=(cap_mb, free, total))

    def _encoded(self, prompt):
        text = self._tokenizer.apply_chat_template([{"role": "user", "content": prompt}], tokenize=False,
                                                   add_generation_prompt=True, enable_thinking=False)
        return self._tokenizer(text, return_tensors="pt", add_special_tokens=False)

    def tokens(self, prompt):
        """The number of tokens `answer` sends the model for `prompt`."""
        return int(self._encoded(prompt)["input_ids"].shape[1])

    def answer(self, prompt, max_new_tokens):
        """The model's greedy answer to `prompt`, with thinking off. Raises `TooLong` when it runs out
        of GPU memory."""
        torch = self._torch
        inputs = self._encoded(prompt).to("cuda:0")
        prompt_tokens = int(inputs["input_ids"].shape[1])
        torch.cuda.reset_peak_memory_stats()
        try:
            with torch.inference_mode():
                output = self._model.generate(**inputs, max_new_tokens=max_new_tokens, do_sample=False)
        except torch.OutOfMemoryError:
            output = inputs = None
            torch.cuda.empty_cache()
            raise TooLong(f"a {prompt_tokens:,}-token prompt does not fit in the GPU's memory") from None
        new = output[0, prompt_tokens:].tolist()
        cut = len(new) >= max_new_tokens and (not new or new[-1] not in self._eos)
        return Answer(self._tokenizer.decode(new, skip_special_tokens=True), cut, prompt_tokens, len(new))

    def memory(self):
        """PyTorch's peak allocated and reserved memory in MB since the last `answer` began."""
        mb = 1 << 20
        return {"allocated_mb": round(self._torch.cuda.max_memory_allocated() / mb),
                "reserved_mb": round(self._torch.cuda.max_memory_reserved() / mb)}


class FakeModel:
    """Answers from `respond(prompt, max_new_tokens)`, which returns the text, or a `(text, cut)` pair.
    By default every quotation of the prompt is given to "Mr. Lorry". Records each prompt in `prompts`.
    Counts a prompt's tokens with `count(prompt)`, by default a third of its characters."""

    def __init__(self, respond=None, count=None):
        self.respond = respond or self._everyone
        self.count = count or (lambda prompt: len(prompt) // 3)
        self.prompts = []

    def tokens(self, prompt):
        return self.count(prompt)

    @staticmethod
    def _everyone(prompt, max_new_tokens):
        chapter = prompt.split("CHAPTER:", 1)[1]
        ids = list(dict.fromkeys(re.findall(r"\[(c\d+\.p\d+\.q\d+)\]", chapter)))
        return json.dumps({"narrators": [], "lines": {i: "Mr. Lorry" for i in ids}})

    def answer(self, prompt, max_new_tokens):
        self.prompts.append(prompt)
        result = self.respond(prompt, max_new_tokens)
        text, cut = result if isinstance(result, tuple) else (result, False)
        return Answer(text, cut, self.tokens(prompt))

    def memory(self):
        return {}
