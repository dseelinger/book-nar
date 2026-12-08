"""Reads an unprotected EPUB.

The package file named by `META-INF/container.xml` is read, then each spine item in order, its markup
reduced to paragraphs. A spine item's leading headings are its chapter's title; an item with no
paragraphs, such as a cover, gives no chapter.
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

MOST_ENTRY_BYTES = 32 * 1024 * 1024
MOST_SPINE_BYTES = 128 * 1024 * 1024
MOST_CHAPTERS = 1000
MOST_XML_BYTES = 2 * 1024 * 1024
MOST_NAMESPACE_CHARACTERS = 256
# The two methods EPUB allows. zipfile does not bound what the others decompress to.
COMPRESSIONS = frozenset((zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED))
CONTAINER = "META-INF/container.xml"
ENCRYPTION = "META-INF/encryption.xml"
FONT_OBFUSCATION = frozenset(("http://www.idpf.org/2008/embedding", "http://ns.adobe.com/pdf/enc#RC"))
MARKUP_TYPES = frozenset(("application/xhtml+xml", "text/html", "application/x-dtbook+xml"))

BODY = re.compile(r"<body\b[^>]*>(.*)</body\s*>", re.IGNORECASE | re.DOTALL)
HIDDEN = re.compile(r"<(script|style|head)\b[^>]*>.*?</\1\s*>|<!--.*?-->", re.IGNORECASE | re.DOTALL)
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
    `MOST_SPINE_BYTES` of markup in its spine, has more than `MOST_CHAPTERS` chapters, passes a limit
    of `sentences.Tally`, or has an XML file that is above `MOST_XML_BYTES`, declares an entity or an
    attribute list, or has a namespace name above `MOST_NAMESPACE_CHARACTERS`.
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
    encryption = _entry(archive, ENCRYPTION)
    if encryption and any(_local(e) == "EncryptionMethod" and e.get("Algorithm", "") not in FONT_OBFUSCATION
                          for e in _xml(archive, encryption).iter()):
        raise EpubError("the EPUB is protected, so its text cannot be read")
    container = _entry(archive, CONTAINER)
    rootfile = container and next((e for e in _xml(archive, container).iter() if _local(e) == "rootfile"), None)
    package_path = rootfile.get("full-path") if rootfile is not None else None
    package_entry = package_path and _entry(archive, package_path)
    if not package_entry:
        raise EpubError("the file is not an EPUB: it names no package file")

    package = _xml(archive, package_entry)
    folder = package_path[:package_path.rfind("/") + 1]
    manifest = {}
    for item in _children(package, "manifest", "item"):
        if item.get("id") is not None and item.get("href") is not None:
            manifest.setdefault(item.get("id"), item)

    chapters, spine_bytes, tally = [], 0, sentences.Tally()
    for itemref in _children(package, "spine", "itemref"):
        item = manifest.get(itemref.get("idref"))
        if itemref.get("linear", "").lower() == "no" or item is None or item.get("media-type") not in MARKUP_TYPES:
            continue
        entry = _entry(archive, _resolve(folder, item.get("href")))
        if entry:
            data = _bytes(archive, entry, MOST_ENTRY_BYTES)
            spine_bytes += len(data)
            if spine_bytes > MOST_SPINE_BYTES:
                raise EpubError(f"the EPUB's spine has more than {MOST_SPINE_BYTES} bytes of markup")
            chapter = _chapter(_decode(data), len(chapters) + 1, tally)
            if chapter:
                chapters.append(chapter)
                if len(chapters) > MOST_CHAPTERS:
                    raise EpubError(f"IDs have three digits; more than {MOST_CHAPTERS} chapters is not supported")
    if not chapters:
        raise EpubError("the EPUB's spine has no text to read")
    return (_metadata(package, "title"), _metadata(package, "creator"),
            {"frontMatter": False, "chapters": chapters})


def _chapter(markup, number, tally):
    headings, paragraphs, gathered = [], [], 0
    for heading, text in _blocks(markup):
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
    title = headings[0] if headings else f"Chapter {number}"
    for heading in headings[1:]:
        title += f" {heading}" if title[-1] in ".:!?" else f". {heading}"
    return {"title": title, "paragraphs": paragraphs}


def _blocks(markup):
    """The markup's block elements as `(is a heading, text)`."""
    found = BODY.search(markup)
    body = found.group(1) if found else markup
    body = HIDDEN.sub(" ", body)
    body = WHITESPACE.sub(" ", body)
    body = HEADING_OPEN.sub(BREAK + HEADING, body)
    body = BLOCK_TAG.sub(BREAK, body)
    body = TAG.sub("", body)
    for block in body.split(BREAK):
        # A character reference can name a control character.
        text = WHITESPACE.sub(" ", sentences.plain(html.unescape(block.replace(HEADING, "")))).strip()
        if text:
            yield HEADING in block, text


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


def _entry(archive, path):
    names = archive.namelist()
    if path not in names:
        wanted = path.lower()
        path = next((n for n in names if n.lower() == wanted), None)
    return None if path is None else archive.getinfo(path)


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
