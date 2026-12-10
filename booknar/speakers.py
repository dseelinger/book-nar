"""The speaker stage: asks a language model who speaks each quotation of a chapter and who narrates
each stretch of it, and writes the chapter's `speakers/<chapter id>.json` (see `cast.py`).

A chapter is attributed alone, from its own text: no other chapter and no cast is in its prompt. Its
file records `input_sha`, the SHA-256 of the chapter's `sha256`, the model's name, revision and
quantization, and `PROMPT_VERSION`. A chapter is run when it has no file or its file's `chapter_sha`
is not the chapter's `sha256`. A file made from the current text with another model or prompt is
kept, reported as older, and run again only with `again`. A file whose `input_sha` is current is
never run again. The stage never writes `speakers/assigned.jsonl`.

A quotation the answer leaves out, or names under an ID the prompt did not give, gets speaker null.
An answer cut at the token limit is asked again, with the whole chapter, for the quotations not yet
answered, until an answer is not cut or answers nothing new. A chapter too long for the card's memory
is reported and left without a file, so it still waits for its speakers, and the run carries on.

One run at a time holds a book's `speakers/attributing.lock`. This module imports torch and
transformers only in `GemmaModel`.
"""

import hashlib
import json
import os
import re
import sys
import time
from typing import NamedTuple

from booknar import atomic, cast, gpu, narration, quotes

PROMPT_VERSION = 1
BACKEND = "transformers"
QUANTIZATION = "bnb-nf4"
LOCK = "attributing.lock"
INSTALLED = "installed.json"  # a model folder's record from `setup`: its repo and revision
NARRATOR_TOKENS = 1000
TOKENS_PER_QUOTATION = 40
MAX_NEW_TOKENS = 8192
UNKNOWN = {"", "unknown", "none", "null"}

INTRODUCTION = """Below is a chapter of a novel. Each paragraph starts with its ID in square brackets, \
like [{paragraph}]. Each quotation has its ID in square brackets just before it, like [{quotation}]“…”."""

FULL = """{introduction}

1. Narrators. Split the chapter into stretches by who narrates them. A new stretch starts where the \
narrator changes, such as a journal entry, diary or letter by another writer, or a character who starts \
telling a story in the first person. For each stretch give the ID of its first paragraph and the name of \
the character who narrates it (who "I" is). If the narrator is not a character in the story, write null.

2. Speakers. For every quotation ID, say who speaks it (or thinks it, if it is a thought). Use the \
character's name as the book gives it. If the book has not named the character yet, use the book's own \
words for them, for example "the waiter". If you cannot tell who speaks, write "unknown".

Answer with JSON only, in this form, with the narrators first and then one entry for every quotation ID, \
in order:
{{"narrators": [{{"from": "{paragraph}", "name": null}}], "lines": {example}}}

CHAPTER:

{text}"""

AGAIN = """{introduction}

For each of these quotation IDs, say who speaks it (or thinks it, if it is a thought): {ids}.

Use the character's name as the book gives it. If the book has not named the character yet, use the \
book's own words for them, for example "the waiter". If you cannot tell who speaks, write "unknown".

Answer with JSON only, in this form, one entry for each of those IDs, in order:
{{"lines": {example}}}

CHAPTER:

{text}"""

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


class Planned(NamedTuple):
    chapter: dict
    state: str  # "new": no current file; "older": made with another model or prompt; "current"


def lock_path(book_dir):
    return os.path.join(book_dir, cast.SPEAKERS, LOCK)


def _held_message(book_dir, who):
    return f"{book_dir} is being attributed by {who}; nothing started"


def holding(book_dir, wallclock=time.time):
    """Holds the book's speaker stage lock for the `with` block. Raises `narration.Held` while another
    handle holds it."""
    os.makedirs(os.path.join(book_dir, cast.SPEAKERS), exist_ok=True)
    return narration.locked(lock_path(book_dir), lambda who: _held_message(book_dir, who), wallclock)


def holder(book_dir, now=time.time):
    """The refusal message while another handle holds the book's speaker stage lock, else None."""
    return narration.lock_holder(lock_path(book_dir), lambda who: _held_message(book_dir, who), now)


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
    """SHA-256 of the chapter's `sha256`, the model's name, revision and quantization, and `PROMPT_VERSION`."""
    data = [chapter["sha256"], model["model"], model["revision"], model["quantization"], PROMPT_VERSION]
    return hashlib.sha256(json.dumps(data).encode("utf-8")).hexdigest()


def quotation_ids(chapter):
    """The IDs of the chapter's quotations, in book order."""
    return [q.id for p in chapter["paragraphs"] for q in quotes.parse(p).quotations]


def chapter_text(chapter):
    """The chapter as the prompt gives it: one paragraph a line, after a blank line, each starting with
    `[<paragraph id>]`, its sentences joined by spaces, and `[<quotation id>]` before each quotation's
    open quote mark."""
    out = []
    for p in chapter["paragraphs"]:
        marked = set()
        sentences = []
        for spans in quotes.parse(p).sentences:
            text = ""
            for span in spans:
                piece = span.text
                if span.quotation is not None and span.quotation not in marked:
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
    return "{" + ", ".join(f'"{i}": "…"' for i in shown) + "}"


def prompt(chapter, ids=None):
    """The prompt for the chapter. With `ids`, it asks again only for those quotations' speakers;
    without, for the narrators and every quotation's speaker."""
    every = quotation_ids(chapter)
    first = chapter["paragraphs"][0]["id"] if chapter["paragraphs"] else f"{chapter['id']}.p001"
    introduction = INTRODUCTION.format(paragraph=first, quotation=every[0] if every else f"{first}.q1")
    text = chapter_text(chapter)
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


def ask(model, chapter):
    """Asks `model` about the chapter. Returns `(lines, narrators, answers)`: every quotation ID mapped
    to a speaker or None, the narrator stretches, and the `Answer` of each ask."""
    ids = quotation_ids(chapter)
    paragraph_ids = [p["id"] for p in chapter["paragraphs"]]
    answer = model.answer(prompt(chapter), budget(len(ids)))
    answers = [answer]
    lines, narrators = parse(answer.text, ids, paragraph_ids)
    while answer.cut:
        remaining = [i for i in ids if i not in lines]
        if not remaining:
            break
        answer = model.answer(prompt(chapter, remaining), budget(len(remaining)))
        answers.append(answer)
        found, _ = parse(answer.text, remaining)
        if not found:
            break
        lines.update(found)
    return {i: lines.get(i) for i in ids}, narrators, answers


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


def attribute(book_dir, *, model_folder, open_model, elite_running, pause_requested=None, numbers=None,
              again=False, report=None, out=sys.stdout, clock=time.monotonic, wallclock=time.time):
    """Attributes the chosen chapters' quotations, those numbered or every chapter but front matter.
    Returns the number of chapters written.

    A book with speakers off is reported and left alone. `open_model()` is called only when there is
    a chapter to run; it returns an object with `answer(prompt, max_new_tokens)`, giving an `Answer`,
    and `memory()`. `elite_running()` and `pause_requested()` are checked before that and before each
    chapter, as `narration.narrate` checks them. `report(kind, text, record)` receives the `"plan"`
    message and a `"chapter"` message after each chapter is written; by default `text` is printed to
    `out`. A chapter's file is written whole when its answers are in, so a killed run loses at most
    the chapter in progress. A chapter whose ask raises `TooLong` gets a `"skipped"` message instead.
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
        if not todo:
            return 0
        narration.guard(elite_running, pause_requested)
        llm = open_model()
        made = 0
        for n, c in enumerate(todo, 1):
            narration.guard(elite_running, pause_requested)
            started = clock()
            try:
                lines, narrators, answers = ask(llm, c)
            except TooLong as e:
                report("skipped", f"{c['id']} {c['title']}  not attributed: {e}  run {n}/{len(todo)}",
                       {"chapter": c["id"], "title": c["title"], "reason": str(e), "run_done": n, "run_total": len(todo)})
                continue
            atomic.write_json(cast.speakers_path(book_dir, c["id"]),
                              record(c, model, lines, narrators, narration.utc_stamp(wallclock())))
            unknown = sum(name is None for name in lines.values())
            line = {"chapter": c["id"], "title": c["title"], "quotations": len(lines), "unattributed": unknown,
                    "narrators": len(narrators), "asks": len(answers), "cut": answers[-1].cut,
                    "prompt_tokens": answers[0].prompt_tokens, "output_tokens": sum(a.output_tokens for a in answers),
                    "seconds": round(clock() - started, 1), "run_done": n, "run_total": len(todo), **llm.memory()}
            peak = f"  peak {line['allocated_mb']:,} MB" if "allocated_mb" in line else ""
            report("chapter", f"{c['id']} {c['title']}  {_plural(len(lines), 'quotation')}, {unknown} unattributed, "
                              f"{_plural(len(narrators), 'narrator stretch')}  run {n}/{len(todo)}  "
                              f"{line['seconds']:.0f} s{peak}", line)
            made += 1
        return made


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

    def answer(self, prompt, max_new_tokens):
        """The model's greedy answer to `prompt`, with thinking off. Raises `TooLong` when it runs out
        of GPU memory."""
        torch = self._torch
        text = self._tokenizer.apply_chat_template([{"role": "user", "content": prompt}], tokenize=False,
                                                   add_generation_prompt=True, enable_thinking=False)
        inputs = self._tokenizer(text, return_tensors="pt", add_special_tokens=False).to("cuda:0")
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
    By default every quotation of the prompt is given to "Mr. Lorry". Records each prompt in `prompts`."""

    def __init__(self, respond=None):
        self.respond = respond or self._everyone
        self.prompts = []

    @staticmethod
    def _everyone(prompt, max_new_tokens):
        chapter = prompt.split("CHAPTER:", 1)[1]
        ids = list(dict.fromkeys(re.findall(r"\[(c\d+\.p\d+\.q\d+)\]", chapter)))
        return json.dumps({"narrators": [], "lines": {i: "Mr. Lorry" for i in ids}})

    def answer(self, prompt, max_new_tokens):
        self.prompts.append(prompt)
        result = self.respond(prompt, max_new_tokens)
        text, cut = result if isinstance(result, tuple) else (result, False)
        return Answer(text, cut)

    def memory(self):
        return {}
