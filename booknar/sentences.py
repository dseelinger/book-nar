"""Splits an English paragraph into sentences, and bounds how much text a book may have."""

MOST_PARAGRAPHS = 999  # in a chapter
MOST_SENTENCES = 999  # in a paragraph
MOST_BOOK_SENTENCES = 500_000
MOST_BOOK_CHARACTERS = 20_000_000
MOST_TITLE_CHARACTERS = 1000  # of a title, an author or a chapter title
# Every control character (Cc) but tab, line feed and carriage return.
CONTROLS = dict.fromkeys((c for c in (*range(0x20), *range(0x7F, 0xA0)) if chr(c) not in "\t\n\r"), " ")

ABBREVIATIONS = frozenset((
    "mr", "mrs", "ms", "messrs", "dr", "st", "jr", "sr", "prof", "rev", "hon", "gen", "col", "capt", "lt",
    "sgt", "maj", "cmdr", "adm", "gov", "sen", "rep", "mt", "ft", "vol", "ch", "vs", "etc", "esq",
    "viz", "cf", "approx", "dept", "inc", "ltd",
))
TERMINATORS = ".!?"
CLOSERS = "\"')]”’»"
OPENERS = "\"'([“‘«"


class TooLong(ValueError):
    pass


def plain(text):
    """`text` with each character in `CONTROLS` replaced by a space."""
    return text.translate(CONTROLS)


class Tally:
    """Splits one book's paragraphs in order, raising `TooLong` at the first limit passed."""

    def __init__(self):
        self._sentences = 0
        self._characters = 0

    def count(self, text):
        """Counts `text`, a part of the book, toward `MOST_BOOK_CHARACTERS`."""
        self._characters += len(text)
        if self._characters > MOST_BOOK_CHARACTERS:
            raise TooLong(f"the book has more than {MOST_BOOK_CHARACTERS} characters")

    def add(self, paragraphs, text, chapter):
        """Appends the sentences of `text` to `paragraphs`, those of chapter number `chapter`."""
        if len(paragraphs) >= MOST_PARAGRAPHS:
            raise TooLong(f"chapter {chapter} has more than {MOST_PARAGRAPHS} paragraphs")
        self.count(text)
        found = split(text, MOST_SENTENCES + 1)
        if len(found) > MOST_SENTENCES:
            raise TooLong(f"a paragraph in chapter {chapter} has more than {MOST_SENTENCES} sentences")
        self._sentences += len(found)
        if self._sentences > MOST_BOOK_SENTENCES:
            raise TooLong(f"the book has more than {MOST_BOOK_SENTENCES} sentences")
        paragraphs.append(found)


def split(paragraph, most=None):
    """The sentences of `paragraph`. Titles such as "Mr." and initials such as "H. G." end none.

    With `most`, stops at that many sentences and leaves out the rest of the paragraph.
    """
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
            if len(sentences) == most:
                return sentences
            start = end
        i = end
    rest = text[start:].strip()
    if rest:
        sentences.append(rest)
    return sentences


def _starts_a_sentence(text, at):
    while at < len(text) and text[at].isspace():
        at += 1
    if at == len(text):
        return False
    c = text[at]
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
