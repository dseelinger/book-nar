"""Reads an unprotected EPUB.

The package file named by `META-INF/container.xml` is read, then each spine item in order, its markup
reduced to paragraphs. A spine item's leading headings are its chapter's title; an item with no
paragraphs, such as a cover, gives no chapter. A Project Gutenberg header and license are dropped:
everything up to the `*** START OF` paragraph, and the `*** END OF` paragraph and all after it. What
follows the START paragraph in its item is front matter.
"""

import html
import io
import re
import urllib.parse
import zipfile
import zlib
from xml.etree import ElementTree
from xml.parsers import expat

from booknar import sentences
from booknar.textbook import END_MARKER, START_MARKER

MOST_ENTRY_BYTES = 32 * 1024 * 1024
MOST_SPINE_BYTES = 128 * 1024 * 1024
MOST_CHAPTERS = 1000
MOST_ITEMREFS = 10_000
MOST_XML_BYTES = 2 * 1024 * 1024
MOST_NAMESPACE_CHARACTERS = 256
# The two methods EPUB allows. zipfile does not bound what the others decompress to.
COMPRESSIONS = frozenset((zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED))
CONTAINER = "META-INF/container.xml"
ENCRYPTION = "META-INF/encryption.xml"
FONT_OBFUSCATION = frozenset(("http://www.idpf.org/2008/embedding", "http://ns.adobe.com/pdf/enc#RC"))
MARKUP_TYPES = frozenset(("application/xhtml+xml", "text/html", "application/x-dtbook+xml"))

# A pattern ending in `[^>]*>` is run only up to the last ">"; past it, each "<" would scan to the end.
BODY_OPEN = re.compile(r"<body\b[^>]*>", re.IGNORECASE)
BODY_CLOSE = re.compile(r"</body\s*>", re.IGNORECASE)
HIDDEN_OPEN = re.compile(r"<(?:(script)|(style)|(head))\b|<!--", re.IGNORECASE)
# What ends a comment, then each element `HIDDEN_OPEN` captures, in its group order.
HIDDEN_CLOSE = tuple(re.compile(end, re.IGNORECASE)
                     for end in ("-->", r"</script\s*>", r"</style\s*>", r"</head\s*>"))
HEADING_OPEN = re.compile(r"<h[1-6]\b[^>]*>", re.IGNORECASE)
BLOCK_TAG = re.compile(r"</?(p|div|li|ul|ol|dl|dt|dd|blockquote|section|article|header|footer|aside|nav|figure"
                       r"|figcaption|table|tr|td|th|pre|h[1-6])\b[^>]*>|<(br|hr)\b[^>]*>", re.IGNORECASE)
TAG = re.compile(r"<[^>]*>")
WHITESPACE = re.compile(r"\s+")
BREAK = "\x02"
HEADING = "\x01"


class EpubError(ValueError):
    pass


def read(data):
    """`(title, author, chapters)` for the bytes of an EPUB; a title or author the package does not
    name is None.

    `chapters` is the `{"frontMatter", "chapters"}` object `book.from_chapters_json` takes. Raises
    `EpubError` for a file that is not an EPUB, is protected, has no text, has an entry above
    `MOST_ENTRY_BYTES` or compressed by a method outside `COMPRESSIONS`, has more than
    `MOST_SPINE_BYTES` of markup in its spine, has more than `MOST_ITEMREFS` spine references or
    `MOST_CHAPTERS` chapters, passes a limit of `sentences.Tally`, or has an XML file that is above
    `MOST_XML_BYTES`, declares an entity or an attribute list, or has a namespace name above
    `MOST_NAMESPACE_CHARACTERS`.
    """
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise EpubError("the file is not an EPUB: it is not a zip archive") from e
    try:
        with archive:
            return _read(archive)
    except sentences.TooLong as e:
        raise EpubError(str(e)) from e
    except (ElementTree.ParseError, expat.ExpatError) as e:
        raise EpubError(f"the EPUB's package could not be read: {e}") from e
    except (zipfile.BadZipFile, zlib.error, NotImplementedError, RuntimeError, EOFError, LookupError) as e:
        raise EpubError(f"the EPUB could not be read: {e}") from e


def _read(archive):
    folded = {}
    for name in archive.namelist():
        folded.setdefault(name.lower(), name)
    encryption = _entry(archive, folded, ENCRYPTION)
    if encryption and any(_local(e) == "EncryptionMethod" and e.get("Algorithm", "") not in FONT_OBFUSCATION
                          for e in _xml(archive, encryption).iter()):
        raise EpubError("the EPUB is protected, so its text cannot be read")
    container = _entry(archive, folded, CONTAINER)
    rootfile = container and next((e for e in _xml(archive, container).iter() if _local(e) == "rootfile"), None)
    package_path = rootfile.get("full-path") if rootfile is not None else None
    package_entry = package_path and _entry(archive, folded, package_path)
    if not package_entry:
        raise EpubError("the file is not an EPUB: it names no package file")

    package = _xml(archive, package_entry)
    folder = package_path[:package_path.rfind("/") + 1]
    manifest = {}
    for item in _children(package, "manifest", "item"):
        if item.get("id") is not None and item.get("href") is not None:
            manifest.setdefault(item.get("id"), item)

    itemrefs = _children(package, "spine", "itemref")
    if len(itemrefs) > MOST_ITEMREFS:
        raise EpubError(f"the EPUB's spine has more than {MOST_ITEMREFS} references")
    chapters, spine_bytes, tally, front = [], 0, sentences.Tally(), False
    marks = {"started": False, "ended": False}
    # A repeated reference resolves its href once. An entry smaller than its compressed size is also
    # read once, since reading it again costs time `MOST_SPINE_BYTES` does not count.
    entries, kept = {}, {}
    for itemref in itemrefs:
        idref = itemref.get("idref")
        item = manifest.get(idref)
        if itemref.get("linear", "").lower() == "no" or item is None or item.get("media-type") not in MARKUP_TYPES:
            continue
        if idref not in entries:
            entries[idref] = _entry(archive, folded, _resolve(folder, item.get("href")))
        entry = entries[idref]
        if entry:
            data = kept.get(entry.filename)
            if data is None:
                data = _bytes(archive, entry, MOST_ENTRY_BYTES)
                if len(data) < entry.compress_size:
                    kept[entry.filename] = data
            spine_bytes += len(data)
            if spine_bytes > MOST_SPINE_BYTES:
                raise EpubError(f"the EPUB's spine has more than {MOST_SPINE_BYTES} bytes of markup")
            was_started = marks["started"]
            chapter = _chapter(_decode(data), len(chapters) + 1, tally, marks)
            if marks["started"] and not was_started:
                chapters.clear()
                front = bool(chapter)
            if chapter:
                chapters.append(chapter)
                if len(chapters) > MOST_CHAPTERS:
                    raise EpubError(f"IDs have three digits; more than {MOST_CHAPTERS} chapters is not supported")
            if marks["ended"]:
                break
    if not chapters:
        raise EpubError("the EPUB's spine has no text to read")
    return (_metadata(package, "title"), _metadata(package, "creator"),
            {"frontMatter": front, "chapters": chapters})


def _chapter(markup, number, tally, marks):
    """The chapter of one item, or None. `marks` records whether a Gutenberg START or END paragraph has
    been seen; the START paragraph and what precedes it in the item are left out, and so is the END
    paragraph and what follows it."""
    headings, paragraphs, gathered = [], [], 0
    for heading, text in _blocks(markup):
        if marks["ended"]:
            break
        if not marks["started"] and START_MARKER.match(text):
            marks["started"] = True
            headings, paragraphs, gathered = [], [], 0
            continue
        if marks["started"] and END_MARKER.match(text):
            marks["ended"] = True
            break
        if heading and not paragraphs:
            tally.count(text)
            # Past the title limit the book is refused if this item has a paragraph, so join no more.
            if gathered <= sentences.MOST_TITLE_CHARACTERS:
                headings.append(text)
                gathered += len(text)
        else:
            tally.add(paragraphs, text, number)
    if not paragraphs:
        return None
    return {"title": joined_title(headings) if headings else f"Chapter {number}", "paragraphs": paragraphs}


def joined_title(headings):
    """One title from consecutive headings, such as "Chapter 1. The Arrival"."""
    title = headings[0]
    for heading in headings[1:]:
        title += f" {heading}" if title[-1] in ".:!?" else f". {heading}"
    return title


def _blocks(markup):
    """The markup's block elements as `(is a heading, text)`."""
    body = _hide(_body(markup))
    body = WHITESPACE.sub(" ", body)
    body = _sub_tags(HEADING_OPEN, BREAK + HEADING, body)
    body = _sub_tags(BLOCK_TAG, BREAK, body)
    body = _sub_tags(TAG, "", body)
    for block in body.split(BREAK):
        # A character reference can name a control character.
        text = WHITESPACE.sub(" ", sentences.plain(html.unescape(block.replace(HEADING, "")))).strip()
        if text:
            yield HEADING in block, text


def _body(markup):
    """What is between the first body tag and the last closing one, else all of `markup`."""
    opened = BODY_OPEN.search(markup, 0, markup.rfind(">") + 1)
    closed = None
    if opened:
        for closed in BODY_CLOSE.finditer(markup, opened.end()):
            pass
    return markup[opened.end():closed.start()] if closed else markup


def _hide(text):
    """`text` with each comment and each script, style or head element replaced by a space."""
    kept, done, at, tag_end, unclosed = [], 0, 0, -1, set()
    while found := HIDDEN_OPEN.search(text, at):
        at = found.start() + 1
        kind = found.lastindex or 0
        if kind and tag_end < found.end():
            tag_end = text.find(">", found.end())
            if tag_end < 0:
                break
        # No end was found for an earlier opener of this kind, so there is none for this one.
        if kind in unclosed:
            continue
        closed = HIDDEN_CLOSE[kind].search(text, tag_end + 1 if kind else found.end())
        if closed is None:
            unclosed.add(kind)
            continue
        kept += text[done:found.start()], " "
        done = at = closed.end()
    return "".join(kept) + text[done:]


def _sub_tags(pattern, replacement, text):
    end = text.rfind(">") + 1
    return pattern.sub(replacement, text[:end]) + text[end:]


def _local(element):
    return element.tag.rsplit("}", 1)[-1]


def _children(package, parent, child):
    """The `child` elements of the first `parent` element."""
    found = next((e for e in package.iter() if _local(e) == parent), None)
    return [] if found is None else [e for e in found if _local(e) == child]


def _metadata(package, name):
    values = (WHITESPACE.sub(" ", sentences.plain("".join(e.itertext()))).strip()
              for e in _children(package, "metadata", name))
    return next((v for v in values if v), None)


def _resolve(folder, href):
    """The archive path of `href`, which is relative to the package's folder."""
    path = urllib.parse.unquote(href.split("#")[0]).replace("\\", "/")
    parts = []
    for part in (path[1:] if path.startswith("/") else folder + path).split("/"):
        if part == "..":
            del parts[-1:]
        elif part not in (".", ""):
            parts.append(part)
    return "/".join(parts)


def _entry(archive, folded, path):
    """The entry named `path`, else the first whose name differs only in case, else None. `folded` maps
    each lowercased name to the first name that lowercases to it."""
    try:
        return archive.getinfo(path)
    except KeyError:
        name = folded.get(path.lower())
        return None if name is None else archive.getinfo(name)


def _bytes(archive, entry, most):
    if entry.compress_type not in COMPRESSIONS:
        raise EpubError(f"{entry.filename} uses a compression EPUB does not allow")
    with archive.open(entry) as f:
        data = f.read(most + 1)
    if entry.file_size > most or len(data) > most:
        raise EpubError(f"{entry.filename} is larger than {most} bytes")
    return data


def _decode(data):
    encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    return sentences.plain(data.decode(encoding, errors="replace"))


def _xml(archive, entry):
    data = _bytes(archive, entry, MOST_XML_BYTES)
    _check_xml(data, entry.filename)
    return ElementTree.fromstring(data)


def _check_xml(data, name):
    """Refuses what lets a small XML file build a large tree: entity declarations, default attribute
    values and long namespace names. The parser decodes the file first, so no encoding hides them."""
    def entity(*_):
        raise EpubError(f"{name} declares an entity")

    def attribute_list(*_):
        raise EpubError(f"{name} declares an attribute list")

    def element(_, attributes):
        for key, value in attributes.items():
            if (key == "xmlns" or key.startswith("xmlns:")) and len(value) > MOST_NAMESPACE_CHARACTERS:
                raise EpubError(f"{name} has a namespace name of more than {MOST_NAMESPACE_CHARACTERS} characters")

    # Without namespace processing, the parser itself expands no names.
    parser = expat.ParserCreate()
    parser.EntityDeclHandler = entity
    parser.AttlistDeclHandler = attribute_list
    parser.StartElementHandler = element
    parser.Parse(data, True)
