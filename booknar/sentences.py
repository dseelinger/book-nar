"""Splits an English paragraph into sentences."""

ABBREVIATIONS = frozenset((
    "mr", "mrs", "ms", "messrs", "dr", "st", "jr", "sr", "prof", "rev", "hon", "gen", "col", "capt", "lt",
    "sgt", "maj", "cmdr", "adm", "gov", "sen", "rep", "mt", "ft", "vol", "ch", "vs", "etc", "esq",
    "viz", "cf", "approx", "dept", "inc", "ltd",
))
TERMINATORS = ".!?"
CLOSERS = "\"')]”’»"
OPENERS = "\"'([“‘«"


def split(paragraph):
    """The sentences of `paragraph`. Titles such as "Mr." and initials such as "H. G." end none."""
    text = paragraph.strip()
    sentences = []
    start = i = 0
    while i < len(text):
        if text[i] not in TERMINATORS:
            i += 1
            continue
        terminator, end = i, i + 1
        while end < len(text) and text[end] in TERMINATORS:
            end += 1
        while end < len(text) and text[end] in CLOSERS:
            end += 1
        if (end < len(text) and text[end].isspace() and _starts_a_sentence(text, end)
                and not (text[terminator] == "." and end == terminator + 1
                         and _ends_an_abbreviation(text, start, terminator))):
            sentences.append(text[start:end].strip())
            start = end
        i = end
    rest = text[start:].strip()
    if rest:
        sentences.append(rest)
    return sentences


def _starts_a_sentence(text, at):
    following = text[at:].lstrip()
    if not following:
        return False
    c = following[0]
    return c.isupper() or c.isdecimal() or c in OPENERS


def _ends_an_abbreviation(text, sentence_start, stop):
    """True when the word before the full stop at `stop` is an initial other than "I", a dotted
    abbreviation such as "e.g" or a known title."""
    start = stop
    while start > sentence_start and not text[start - 1].isspace() and text[start - 1] not in "(\"“":
        start -= 1
    word = text[start:stop]
    if len(word) == 1 and word.isupper() and word != "I":
        return True
    if "." in word and all(len(part) in (1, 2) and part.isalpha() for part in word.split(".")):
        return True
    return word.lower() in ABBREVIATIONS
