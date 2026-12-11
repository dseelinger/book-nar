"""Reads a plain-text book.

Paragraphs are separated by blank lines. In a text with no blank line between its first and last
lines of text, every line is a paragraph. A block whose first line is a chapter heading starts a
chapter, unless another heading follows it with no paragraph between: a run of headings is a contents
list and starts none. A Project Gutenberg license header and footer are dropped, and the header's
`Title:` and `Author:` lines are kept. `read` replaces each character in `sentences.CONTROLS` with a
space. A book that passes a limit of `sentences.Tally` raises `sentences.TooLong`.
"""

import itertools
import re

from booknar import sentences

CHAPTER = "chapter"
PARAGRAPH = "paragraph"
MOST_HEADING_LINES = 2
MOST_HEADING_CHARACTERS = 80

START_MARKER = re.compile(r"\s*\*{3}\s*START OF", re.IGNORECASE)
END_MARKER = re.compile(r"\s*\*{3}\s*END OF", re.IGNORECASE)
CHAPTER_LINE = re.compile(r"chapter\s+([ivxlcdm]+|\d+|[a-z]+(-[a-z]+)?)\b", re.IGNORECASE)
ROMAN_LINE = re.compile(r"[IVXLCDM]+\.?")
LINE_BREAK = re.compile(r"\r\n|\r|\n")
WHITESPACE = re.compile(r"\s+")


class Parser:
    """Takes a text one line at a time and gives `(CHAPTER or PARAGRAPH, text)` pieces.

    Lines before a `*** START OF` line are held until it arrives, so a text without one gives its
    pieces at `finish`. With `lines_are_paragraphs`, each non-blank line is a block of its own.
    """

    def __init__(self, lines_are_paragraphs=False):
        self._lines_are_paragraphs = lines_are_paragraphs
        self._held = []
        self._block = []
        self._started = False
        self._ended = False
        self._header = {}
        self._chapter = None
        self._takes_title = False
        self._in_contents = False
        self._finished = False

    @property
    def title(self):
        """The header's `Title:` line, once a `*** START OF` line has been read."""
        return self._header.get("Title:") if self._started else None

    @property
    def author(self):
        """The header's `Author:` line, once a `*** START OF` line has been read."""
        return self._header.get("Author:") if self._started else None

    def feed(self, line):
        """The pieces this line completes, in order."""
        self._check_open()
        pieces = []
        line = line.rstrip("\r").replace("﻿", "")
        if not self._started:
            if START_MARKER.match(line):
                self._held.clear()
                self._started = True
            else:
                self._held.append(line)
                for label in ("Title:", "Author:"):
                    value = line[len(label):].strip()
                    if value and line.lower().startswith(label.lower()):
                        self._header.setdefault(label, value)
        elif not self._ended:
            if END_MARKER.match(line):
                self._close(pieces)
                self._ended = True
            else:
                self._body(line, pieces)
        return pieces

    def finish(self):
        """The pieces the end of the text completes, made as they are taken. No line may be fed after
        it."""
        self._check_open()
        self._finished = True
        return self._rest()

    def _rest(self):
        pieces = []
        if not self._started:
            for line in self._held:
                self._body(line, pieces)
                yield from pieces
                pieces.clear()
            self._held.clear()
        self._close(pieces)
        yield from pieces

    def _check_open(self):
        if self._finished:
            raise RuntimeError("the text has been finished")

    def _body(self, line, pieces):
        if line.strip():
            self._block.append(line.strip())
            if self._lines_are_paragraphs:
                self._close(pieces)
        else:
            self._close(pieces)

    def _close(self, pieces):
        if not self._block:
            return
        lines, self._block = self._block, []
        text = WHITESPACE.sub(" ", " ".join(lines)).strip()
        if _is_heading(lines):
            if self._chapter is not None or self._in_contents:
                self._chapter = None
                self._takes_title = False
                self._in_contents = True
            else:
                self._chapter = text
                self._takes_title = len(lines) == 1
            return
        if self._chapter is not None and self._takes_title and len(lines) == 1 and _is_capitalized_title(text):
            self._chapter = f"{self._chapter} {text}"
            self._takes_title = False
            return
        self._in_contents = False
        if self._chapter is not None:
            pieces.append((CHAPTER, self._chapter))
            self._chapter = None
        pieces.append((PARAGRAPH, text))


def _is_heading(lines):
    return (len(lines) <= MOST_HEADING_LINES
            and all(len(line) <= MOST_HEADING_CHARACTERS for line in lines)
            and bool(CHAPTER_LINE.match(lines[0]) or ROMAN_LINE.fullmatch(lines[0])))


def _is_capitalized_title(text):
    return (len(text) <= MOST_HEADING_CHARACTERS and any(c.isalpha() for c in text)
            and not any(c.islower() for c in text))


def assemble(parser, pieces, default_title):
    """`(title, author, chapters)` from a finished parser's pieces; a title or author the text does
    not name is None.

    `chapters` is the `{"frontMatter", "chapters"}` object `book.from_chapters_json` takes, with no
    chapters when the text has no paragraphs. Paragraphs before the first chapter start make a front
    matter chapter named for the book, or `default_title` when the text names none.
    """
    chapters, tally = [], sentences.Tally()
    heading, paragraphs, front = None, [], False
    for kind, text in itertools.chain(pieces, [(CHAPTER, None)]):
        if kind == PARAGRAPH:
            tally.add(paragraphs, text, len(chapters) + 1)
            continue
        if paragraphs:
            front = front or heading is None
            title = heading or parser.title or default_title
            tally.count(title)
            chapters.append({"title": title, "paragraphs": paragraphs})
            paragraphs = []
        heading = text
    return parser.title, parser.author, {"frontMatter": front, "chapters": chapters}


def read(data, default_title):
    """`assemble` for the bytes of a UTF-8 text. A text of more than `sentences.MOST_BOOK_CHARACTERS`
    characters is refused whole."""
    encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    text = data.decode(encoding, errors="replace")
    if len(text) > sentences.MOST_BOOK_CHARACTERS:
        raise sentences.TooLong(f"the text has more than {sentences.MOST_BOOK_CHARACTERS} characters")
    text = sentences.plain(text)
    parser = Parser(lines_are_paragraphs=not _has_blank_line(text))
    return assemble(parser, _pieces(parser, text), default_title)


def _has_blank_line(text):
    """Whether a blank line lies between two lines of text; those before the first or after the last
    do not count."""
    return any(not line.strip() for line in LINE_BREAK.split(text.strip()))


def _pieces(parser, text):
    """The pieces of `text`, each line fed only once the pieces before it have been taken."""
    start = 0
    for found in LINE_BREAK.finditer(text):
        yield from parser.feed(text[start:found.start()])
        start = found.end()
    yield from parser.feed(text[start:])
    yield from parser.finish()
