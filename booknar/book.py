"""Imports a book into `<book>/book.json`: chapters, paragraphs and sentences with IDs and hashes.

IDs come from position. A chapter's number is its 0-based position (`c000` is the first); a
paragraph's and a sentence's are 1-based within their parent (`c019.p003.s001`). Each number has
three digits; a book with more than 999 of any part is refused.

Hashes are SHA-256 hex digests of UTF-8 text, never normalized. A sentence's text is as given; a
paragraph's text is its sentences joined by "\\n"; a chapter's text is its paragraphs' texts joined
by "\\n\\n". A chapter's title is not part of its text or its word count. Words are
`len(text.split())`.
"""

import hashlib
import json
import os

from booknar import atomic

FORMAT = "booknar-book"
VERSION = 1
LANGUAGE = "en"
FILE = "book.json"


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


def from_chapters_json(data, *, title, author, source, source_sha256):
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
        "imported_from": {"layout": "d47-chapters", "sha256": source_sha256},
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
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as e:
        raise BookError(f"{path}: not UTF-8 JSON: {e}") from e
    book = from_chapters_json(data, title=title, author=author, source=source,
                              source_sha256=hashlib.sha256(raw).hexdigest())
    atomic.write_json(os.path.join(book_dir, FILE), book)
    return book
