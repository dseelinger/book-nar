"""Which of the names the speaker stage proposed mean one person, and `speakers/groups.json`.

Each chapter is attributed alone, so one person can have several names: a fuller or shorter form of
the name, or words used before the book gives it. Once no chapter waits for its speakers, a speakers
run asks the model once which names mean one person (see `speakers.attribute`). The answer only
proposes: the Speakers page asks about each name, and only the maintainer's answers change the cast.

The prompt is built from the chapters' current `speakers/` files and the book's text, never from the
cast. Each name proposed for a line is given with its number of lines, its chapters and a passage
around its first line, most lines first, as many as keep the prompt within the window by the model's
count. A label (`cast.is_label`) with lines in more than one chapter is left out: it can mean
different people in different chapters.

`groups.json` holds the groups, each a list of names as the speakers files spell them, with
`names_sha`, the SHA-256 of the names the prompt was built from, `input_sha`, that of `names_sha`, the
model's name, revision and quantization, `PROMPT_VERSION` and the window, the model, `prompt_version`,
`made_at`, `asked` (the names in the prompt) and `left_out` (those that did not fit). A file whose
`names_sha` is not the current one is out of date. One made with another model or prompt is kept, as
a chapter's speakers file is.

`proposals` applies the cast, its removed names and its refusals when the page's data is made, so an
answer never makes the file out of date.
"""

import hashlib
import json
import os
import re
from collections import Counter
from typing import NamedTuple

from booknar import cast, narration

FILE = "groups.json"
FORMAT = "booknar-groups"
VERSION = 1
PROMPT_VERSION = 1
PASSAGE_CHARACTERS = 300  # of the paragraph that holds a name's first line
BEFORE_CHARACTERS = 200  # of the end of the paragraph before it
BASE_TOKENS = 200
TOKENS_PER_NAME = 12
MAX_NEW_TOKENS = 2048
STAND_IN = "a name"  # each name in the prompt's example answer

PROMPT = """Below are the speakers of the lines of {title} by {author}. A reader named them one chapter \
at a time, so one person can have several names: a fuller or a shorter form of the name, a title, or words \
used before the book gives the name, such as "Mr. Brown", "Mr. James Brown" and "the old gentleman". Each \
name below has its number of lines, the chapters they are in, and the passage where its first line is.

Find the names that mean the same person. Put names in one group only when the names and the passages show \
that they are one person. A name that no other name below means is in no group. Write each name exactly as \
it is given below.

Answer with JSON only, in this form, one list for each person who has more than one name:
{{"groups": [["{stand_in}", "{stand_in}"]]}}

NAMES:

{names}"""

_STRING = r'"(?:[^"\\]|\\.)*"'
_GROUPS = re.compile(r'"groups"\s*:\s*\[')
_LIST = re.compile(r"\[\s*(" + _STRING + r"(?:\s*,\s*" + _STRING + r")*)\s*,?\s*\]")


class Name(NamedTuple):
    name: str  # as the speakers files spell it most often
    lines: int  # the lines proposed under it
    chapters: list  # the numbers of the chapters those lines are in
    first: str  # the ID of the first of them


def path(book_dir):
    return os.path.join(book_dir, cast.SPEAKERS, FILE)


def _order(quotation_id):
    paragraph, _, q = quotation_id.rpartition(".")
    return paragraph, int(q[1:]) if q[1:].isdigit() else 0


def names(book_dir, b=None):
    """A `Name` for each name the chapters' current speakers files propose for a line, matched by
    `cast.name_key`, most lines first. A label with lines in more than one chapter is left out."""
    b = b or narration.load_book(book_dir)
    found = {}
    for number, c in enumerate(b["chapters"]):
        record = cast.read_speakers(book_dir, c)
        if record is None:
            continue
        for quotation_id in sorted(record["lines"], key=_order):
            proposal = record["lines"][quotation_id]
            name = proposal.get("speaker") if isinstance(proposal, dict) else None
            if not isinstance(name, str) or not name.strip():
                continue
            entry = found.setdefault(cast.name_key(name), {"spellings": Counter(), "lines": 0, "chapters": set(),
                                                            "first": quotation_id})
            entry["spellings"][name] += 1
            entry["lines"] += 1
            entry["chapters"].add(number)
    result = [Name(e["spellings"].most_common(1)[0][0], e["lines"], sorted(e["chapters"]), e["first"])
              for e in found.values()]
    result = [n for n in result if not (cast.is_label(n.name) and len(n.chapters) > 1)]
    return sorted(result, key=lambda n: (-n.lines, cast.name_key(n.name)))


def names_sha(found):
    """SHA-256 of `names`' result."""
    return hashlib.sha256(json.dumps([list(n) for n in found]).encode("utf-8")).hexdigest()


def input_sha(sha, model, window_tokens):
    """SHA-256 of `names_sha`, the model's name, revision and quantization, `PROMPT_VERSION` and the
    window."""
    data = [sha, model["model"], model["revision"], model["quantization"], PROMPT_VERSION, window_tokens]
    return hashlib.sha256(json.dumps(data).encode("utf-8")).hexdigest()


def read(book_dir):
    """`groups.json`'s object, or None when there is none that can be read."""
    try:
        with open(path(book_dir), encoding="utf-8") as f:
            record = json.load(f)
    except (OSError, ValueError):
        return None
    if not (isinstance(record, dict) and record.get("format") == FORMAT and record.get("version") == VERSION
            and isinstance(record.get("names_sha"), str) and isinstance(record.get("groups"), list)
            and all(isinstance(g, list) and all(isinstance(n, str) for n in g) for g in record["groups"])):
        return None
    return record


def state(record, sha, input_sha_now):
    """"new" when `record`, a `read` result, is missing or was made from other names, "older" when
    made from them with another model, prompt or window, else "current"."""
    if record is None or record["names_sha"] != sha:
        return "new"
    return "current" if record.get("input_sha") == input_sha_now else "older"


def wanted(book_dir, b=None):
    """True when the book's proposals have at least two names and `groups.json` was not made from them."""
    found = names(book_dir, b)
    return len(found) >= 2 and state(read(book_dir), names_sha(found), None) == "new"


def _cut(text, room, end=False):
    """`text` on one line, at most `room` characters of its start, or of its end when `end`, cut at a
    space."""
    text = " ".join(text.split())
    if len(text) <= room:
        return text
    if end:
        kept = text[-room:]
        return "…" + (kept[kept.find(" ") + 1:] if " " in kept else kept)
    kept = text[:room]
    return (kept[:kept.rfind(" ")] if " " in kept else kept) + "…"


def _plain(paragraph):
    return " ".join(s["text"] for s in paragraph["sentences"])


def passages(b, found):
    """The passage of each of `found`: the end of the paragraph before its first line's paragraph,
    then the start of that paragraph."""
    wanted_ids = {n.first.rpartition(".")[0] for n in found}
    text = {}
    for c in b["chapters"]:
        before = None
        for p in c["paragraphs"]:
            if p["id"] in wanted_ids:
                own = _cut(_plain(p), PASSAGE_CHARACTERS)
                text[p["id"]] = own if before is None else f"{_cut(_plain(before), BEFORE_CHARACTERS, True)} {own}"
            before = p
    return [text.get(n.first.rpartition(".")[0], "") for n in found]


def _chapters(numbers):
    shown = [str(n) for n in numbers]
    return shown[0] if len(shown) == 1 else f"{', '.join(shown[:-1])} and {shown[-1]}"


def prompt(b, found, texts):
    """The prompt for `found`, `texts` being their `passages`."""
    entries = [f'"{n.name}": {n.lines} line{"" if n.lines == 1 else "s"}, in chapter{"" if len(n.chapters) == 1 else "s"} '
               f"{_chapters(n.chapters)}. Passage: {t}" for n, t in zip(found, texts)]
    return PROMPT.format(title=b["title"], author=b["author"], stand_in=STAND_IN, names="\n\n".join(entries))


def fit(b, found, tokens, window_tokens):
    """`(prompt, asked)`: the prompt for the first `asked` of `found`, the most whose prompt is at most
    `window_tokens` by `tokens(prompt)`. `asked` is 0 when not even the first fits."""
    texts = passages(b, found)
    low, high = 0, len(found)  # the first `low` fit; more than `high` do not
    while low < high:
        middle = (low + high + 1) // 2
        if tokens(prompt(b, found[:middle], texts[:middle])) <= window_tokens:
            low = middle
        else:
            high = middle - 1
    return prompt(b, found[:low], texts[:low]), low


def budget(asked):
    """The token limit of an answer about `asked` names."""
    return min(BASE_TOKENS + TOKENS_PER_NAME * asked, MAX_NEW_TOKENS)


def _closing(text, at):
    """The index just past the bracket that closes the one at `text[at]`, else the end of `text`."""
    depth = 0
    for match in re.finditer(_STRING + r"|[\[\]]", text[at:]):
        token = match.group()
        if token == "[":
            depth += 1
        elif token == "]":
            depth -= 1
            if not depth:
                return at + match.end()
    return len(text)


def parse(text, asked):
    """The groups in an answer, each a list of at least two of `asked`, the names in the prompt, as
    `asked` spells them; None when the answer has no `"groups"`. A name that is not in `asked`, or is
    in an earlier group, is dropped."""
    start = _GROUPS.search(text)
    if start is None:
        return None
    spelled = {cast.name_key(n): n for n in asked}
    taken = set()
    groups = []
    for found in _LIST.finditer(text, start.end(), _closing(text, start.end() - 1)):
        group = []
        for token in re.findall(_STRING, found.group(1)):
            try:
                name = json.loads(token)
            except ValueError:
                continue
            key = cast.name_key(name) if isinstance(name, str) else None
            if key in spelled and key not in taken and spelled[key] not in group:
                group.append(spelled[key])
        if len(group) >= 2:
            taken.update(cast.name_key(n) for n in group)
            groups.append(group)
    return groups


def record(found, asked, groups, model, sha, made_at, window_tokens):
    """`groups.json`'s object."""
    return {"format": FORMAT, "version": VERSION, "names_sha": sha, "input_sha": input_sha(sha, model, window_tokens),
            **model, "prompt_version": PROMPT_VERSION, "made_at": made_at, "asked": asked,
            "left_out": len(found) - asked, "groups": groups}


def proposals(stored, groups, rows):
    """The groups the page asks about, `stored` being the cast or None, `groups` those of `groups.json`
    and `rows` `casting.view`'s cast rows.

    A group is `{"main", "character", "lines", "names"}`: the group's character, else its name with a
    capital letter that has the most lines. Each of `names` is `{"name", "lines", "chapters", "label"}`,
    a name that no character has, with lines still proposed under it, and that was not refused for the
    main name or any other name of its character. A label with lines in more than one chapter, a
    removed name and a name not in `rows` are left out. A group with two characters, or with neither
    a character nor such a name, or with no name to ask about, is left out."""
    named = {cast.name_key(r["name"]): r for r in rows if r["id"] is None}
    lines = {r["id"]: r["lines"] for r in rows if r["id"] is not None}
    result = []
    for group in groups:
        characters = list(dict.fromkeys(c["id"] for c in (cast.by_name(stored, n) for n in group) if c))
        if len(characters) > 1:
            continue
        unmapped = list({id(r): r for r in (named.get(cast.name_key(n)) for n in group)
                         if r is not None}.values())
        if characters:
            found = cast.character(stored, characters[0])
            main = {"main": found["name"], "character": found["id"], "lines": lines.get(found["id"], 0)}
            main_names = [found["name"], *found["aliases"]]
        else:
            proper = [r for r in unmapped if not cast.is_label(r["name"])]
            if not proper:
                continue
            top = max(proper, key=lambda r: r["lines"])
            main = {"main": top["name"], "character": None, "lines": top["lines"]}
            main_names = [top["name"]]
        main_keys = {cast.name_key(n) for n in main_names}
        asked = [{"name": r["name"], "lines": r["lines"], "chapters": r["chapters"], "label": cast.is_label(r["name"])}
                 for r in unmapped
                 if cast.name_key(r["name"]) not in main_keys and r["lines"] > 0
                 and not (cast.is_label(r["name"]) and len(r["chapters"]) > 1)
                 and not cast.is_refused(stored, main_names, r["name"])]
        if asked:
            result.append(dict(main, names=asked))
    return result
