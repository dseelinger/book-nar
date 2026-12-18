"""Imports a book into `<book>/book.json`: chapters, paragraphs and sentences with IDs and hashes.

An import writes `book.json` and nothing else; finished clips and done lines are left as they are.

IDs come from position. A chapter's number is its 0-based position (`c000` is the first); a
paragraph's and a sentence's are 1-based within their parent (`c019.p003.s001`). Each number has
three digits; a book with more than 999 of any part is refused.

Hashes are SHA-256 hex digests of UTF-8 text, never normalized. A sentence's text is as given; a
paragraph's text is its sentences joined by "\\n"; a chapter's text is its paragraphs' texts joined
by "\\n\\n". A chapter's title is not part of its text or its word count. Words are
`len(text.split())`.

`parse` refuses a title, author or chapter title of more than `sentences.MOST_TITLE_CHARACTERS`
characters, and a book whose title, author, chapter titles and sentences have more than
`sentences.MOST_BOOK_CHARACTERS`.
"""

import hashlib
import json
import os

from booknar import atomic, docx, epub, sentences, textbook

FORMAT = "booknar-book"
VERSION = 1
LANGUAGE = "en"
FILE = "book.json"
DOC_REFUSED = "a .doc file cannot be read; save it as .docx in Word"


class BookError(ValueError):
    pass


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def word_count(text):
    return len(text.split())


def number(prefix, n):
    if not 0 <= n <= 999:
        raise BookError(f"{prefix}{n}: IDs have three digits; more than 999 is not supported")
    return f"{prefix}{n:03d}"


def from_chapters_json(data, *, title, author, source, source_sha256, layout="d47-chapters"):
    """The book.json object for the d47 spike's chapters.json layout.

    `{"frontMatter": bool, "chapters": [{"index", "title", "words", "paragraphs": [[sentence]]}]}`;
    when `frontMatter` is true, the first chapter is front matter.
    """
    if not isinstance(data, dict) or not isinstance(data.get("chapters"), list):
        raise BookError("expected an object with a 'chapters' list")
    front = data.get("frontMatter") is True
    chapters = []
    for position, chapter in enumerate(data["chapters"]):
        cid = number("c", position)
        if not isinstance(chapter, dict):
            raise BookError(f"{cid}: a chapter is an object")
        if chapter.get("index", position) != position:
            raise BookError(f"{cid}: index {chapter['index']} does not match its position {position}")
        if not isinstance(chapter.get("title"), str):
            raise BookError(f"{cid}: no title")
        texts = chapter.get("paragraphs")
        if not isinstance(texts, list):
            raise BookError(f"{cid}: no paragraphs list")
        paragraphs = [_paragraph(f"{cid}.{number('p', n)}", sentences)
                      for n, sentences in enumerate(texts, 1)]
        words = sum(p["words"] for p in paragraphs)
        if chapter.get("words", words) != words:
            raise BookError(f"{cid}: the source counts {chapter['words']} words, its sentences have {words}")
        chapters.append({
            "id": cid,
            "title": chapter["title"],
            "front_matter": front and position == 0,
            "words": words,
            "sha256": sha256_text("\n\n".join("\n".join(s) for s in texts)),
            "paragraphs": paragraphs,
        })
    return {
        "format": FORMAT,
        "version": VERSION,
        "title": title,
        "author": author,
        "source": source,
        "language": LANGUAGE,
        "imported_from": {"layout": layout, "sha256": source_sha256},
        "chapters": chapters,
    }


def _paragraph(pid, sentences):
    if not isinstance(sentences, list) or not sentences:
        raise BookError(f"{pid}: a paragraph is a non-empty list of sentences")
    items = []
    for n, text in enumerate(sentences, 1):
        sid = f"{pid}.{number('s', n)}"
        if not isinstance(text, str) or not text.strip():
            raise BookError(f"{sid}: a sentence is non-empty text")
        if "\n" in text:
            raise BookError(f"{sid}: a sentence contains a line break")
        items.append({"id": sid, "text": text, "words": word_count(text), "sha256": sha256_text(text)})
    return {
        "id": pid,
        "words": sum(s["words"] for s in items),
        "sha256": sha256_text("\n".join(sentences)),
        "sentences": items,
    }


def import_chapters_json(path, book_dir, *, title, author, source):
    """Reads a chapters.json file and writes `<book_dir>/book.json`; returns the book object."""
    with open(path, "rb") as f:
        raw = f.read()
    book = parse(raw, path, title=title, author=author, source=source)
    atomic.write_json(os.path.join(book_dir, FILE), book)
    return book


def parse(raw, path, *, title=None, author=None, source=None):
    """The book.json object for the bytes of a `.txt`, `.epub`, `.docx` or `.json` file, read by
    `path`'s extension.

    A title or author not given is the one the file names; with neither, the book is refused. A
    `.json` file names neither, and a `.docx` no author. `source` defaults to the file's name.
    """
    name = os.path.basename(path)
    stem, extension = os.path.splitext(name)
    extension = extension.lower()
    if extension == ".json":
        layout, file_title, file_author = "d47-chapters", None, None
        try:
            data = json.loads(raw.decode("utf-8-sig"))
        except (UnicodeDecodeError, ValueError) as e:
            raise BookError(f"{path}: not UTF-8 JSON: {e}") from e
    elif extension == ".txt":
        layout = "text"
        try:
            file_title, file_author, data = textbook.read(raw, title or stem)
        except sentences.TooLong as e:
            raise BookError(f"{path}: {e}") from e
        if not data["chapters"]:
            raise BookError(f"{path}: the text has no paragraphs to read")
    elif extension == ".epub":
        layout = "epub"
        try:
            file_title, file_author, data = epub.read(raw)
        except epub.EpubError as e:
            raise BookError(f"{path}: {e}") from e
    elif extension == ".docx":
        layout = "docx"
        try:
            file_title, file_author, data = docx.read(raw)
        except docx.DocxError as e:
            raise BookError(f"{path}: {e}") from e
    elif extension == ".doc":
        raise BookError(f"{path}: {DOC_REFUSED}")
    else:
        raise BookError(f"{path}: import reads .txt, .epub, .docx and .json files")
    for option, value in (("--title", title or file_title), ("--author", author or file_author)):
        if not value:
            raise BookError(f"{path}: the file names no {option[2:]}; give {option}")
    if layout in ("text", "docx", "epub") and data["frontMatter"]:
        data["chapters"][0]["title"] = title or file_title
        # A file with no headings is the book itself, which narration must not skip.
        data["frontMatter"] = len(data["chapters"]) > 1
    book = from_chapters_json(data, title=title or file_title, author=author or file_author,
                              source=source or name, source_sha256=hashlib.sha256(raw).hexdigest(),
                              layout=layout)
    _check_length(book, path)
    return book


def _check_length(book, path):
    titles = [("the title", book["title"]), ("the author", book["author"])]
    titles += [(f"the title of chapter {n}", c["title"]) for n, c in enumerate(book["chapters"], 1)]
    for what, text in titles:
        if len(text) > sentences.MOST_TITLE_CHARACTERS:
            raise BookError(f"{path}: {what} has more than {sentences.MOST_TITLE_CHARACTERS} characters")
    characters = sum(len(text) for _, text in titles) + sum(
        len(s["text"]) for c in book["chapters"] for p in c["paragraphs"] for s in p["sentences"])
    if characters > sentences.MOST_BOOK_CHARACTERS:
        raise BookError(f"{path}: the book has more than {sentences.MOST_BOOK_CHARACTERS} characters")
