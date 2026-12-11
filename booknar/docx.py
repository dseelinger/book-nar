"""Reads a Word `.docx`.

Tracked changes are read as if accepted. Table cells are read as paragraphs, in document order.
Comments, footnotes, endnotes, headers, footers, text boxes and tables of contents are not read.

The first of these rules that finds a heading is used for the whole document: a paragraph with
outline level 1 or 2; a paragraph in a chapter style (see `_chapter_styles`); the `textbook.Parser`
line rule, each paragraph being one line. Under the first two rules, consecutive headings make one
chapter title.
"""

import collections
import io
import re
import zipfile
import zlib
from xml.etree import ElementTree
from xml.parsers import expat

from booknar import epub, sentences, textbook

DOCUMENT = "word/document.xml"
STYLES = "word/styles.xml"
CORE = "docProps/core.xml"
# `w:outlineLvl` counts from 0.
HEADING_LEVELS = (0, 1)
TOC_STYLE = re.compile(r"toc [1-9]", re.IGNORECASE)
TOC_GALLERY = "Table of Contents"
BLOCKS = frozenset(("tbl", "tr", "tc", "sdt", "sdtContent", "customXml", "smartTag", "ins", "moveTo"))
INLINE = frozenset(("r", "ins", "moveTo", "hyperlink", "smartTag", "customXml", "fldSimple", "sdt", "sdtContent",
                    "dir", "bdo"))
PAGE = "\x01"
LINE = "\x02"
CHARACTERS = {"tab": " ", "noBreakHyphen": "-", "cr": LINE}
WHITESPACE = re.compile(r"\s+")

Style = collections.namedtuple("Style", "name based_on level")
# `lines` is the text split at every break. `heading` is the text after the last page break, and
# `before` the text of each page ahead of it.
Paragraph = collections.namedtuple("Paragraph", "style level lines before heading")


class DocxError(ValueError):
    pass


def read(data):
    """`(title, None, chapters)` for the bytes of a `.docx`; a title the document does not name is
    None. No author is read: `dc:creator` is the account that made the file.

    `chapters` is the `{"frontMatter", "chapters"}` object `book.from_chapters_json` takes, with a
    front matter chapter for the paragraphs before the first heading. Raises `DocxError` for a file
    that is not a Word document, has no text, passes a limit of `sentences.Tally`, or has an entry
    above `epub.MOST_ENTRY_BYTES`.
    """
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise DocxError("the file is damaged or password-protected: it is not a zip archive") from e
    try:
        with archive:
            return _read(archive)
    except (sentences.TooLong, epub.EpubError) as e:
        raise DocxError(str(e)) from e
    except (ElementTree.ParseError, expat.ExpatError, zipfile.BadZipFile, zlib.error, NotImplementedError,
            RuntimeError, EOFError, LookupError) as e:
        raise DocxError(f"the Word document is damaged: {e}") from e


def _read(archive):
    document = _xml(archive, DOCUMENT)
    if document is None:
        raise DocxError("the file is not a Word document")
    styles, default = _styles(_xml(archive, STYLES))
    paragraphs = list(_paragraphs(document, styles, default))
    for pieces in (_by_level, _by_style, _by_line):
        found = pieces(paragraphs)
        if found is not None:
            break
    _, _, chapters = textbook.assemble(textbook.Parser(), found, "Chapter 1")
    if not chapters["chapters"]:
        raise DocxError("the Word document has no text to read")
    return _title(_xml(archive, CORE)), None, chapters


def _by_level(paragraphs):
    if any(p.level in HEADING_LEVELS for p in paragraphs):
        return _pieces(paragraphs, lambda p: p.level in HEADING_LEVELS)
    return None


def _by_style(paragraphs):
    styles = _chapter_styles(paragraphs)
    return _pieces(paragraphs, lambda p: p.style in styles) if styles else None


def _by_line(paragraphs):
    parser = textbook.Parser(lines_are_paragraphs=True)
    for p in paragraphs:
        for line in [*p.before, p.heading] if textbook._is_heading([p.heading]) else p.lines:
            yield from parser.feed(line)
    yield from parser.finish()


def _chapter_styles(paragraphs):
    """The styles of the short paragraphs that read "Chapter N", and the one style that follows
    every such paragraph, when there is one. The most used style is never one of them."""
    if not paragraphs:
        return set()
    body = collections.Counter(p.style for p in paragraphs).most_common(1)[0][0]
    numbered = [n for n, p in enumerate(paragraphs)
                if p.style != body and len(p.heading) <= textbook.MOST_HEADING_CHARACTERS
                and textbook.CHAPTER_LINE.match(p.heading)]
    styles = {paragraphs[n].style for n in numbered}
    if numbered and numbered[-1] + 1 < len(paragraphs):
        after = {paragraphs[n + 1].style for n in numbered}
        if len(after) == 1:
            styles |= after - {body}
    return styles


def _pieces(paragraphs, is_heading):
    """`textbook.assemble`'s pieces. A heading with no paragraph after it gives no piece."""
    headings = []
    for p in paragraphs:
        heading = is_heading(p)
        for text in p.before if heading else p.lines:
            if headings:
                yield textbook.CHAPTER, epub.joined_title(headings)
                headings = []
            yield textbook.PARAGRAPH, text
        if heading:
            headings.append(p.heading)


def _paragraphs(document, styles, default):
    """The document's `Paragraph`s that have text, a table of contents left out. A paragraph whose
    paragraph mark is deleted joins the next one, which keeps its own style."""
    body = _child(document, "body")
    carried = ""
    for element in () if body is None else _blocks(body):
        properties = _child(element, "pPr")
        style = _value(properties, "pStyle") or default
        if style in styles and TOC_STYLE.fullmatch(styles[style].name):
            continue
        text = carried + "".join(_text(element))
        mark = None if properties is None else _child(properties, "rPr")
        if mark is not None and (_child(mark, "del") is not None or _child(mark, "moveFrom") is not None):
            carried = text
            continue
        carried = ""
        level = _level(_value(properties, "outlineLvl"))
        if level is None:
            level = _style_level(styles, style)
        yield from _paragraph(style, level, text)
    yield from _paragraph(default, None, carried)


def _paragraph(style, level, text):
    """The `Paragraph` for `text`, or nothing when it is blank."""
    pages = [kept for page in text.split(PAGE) if (kept := [t for t in map(_clean, page.split(LINE)) if t])]
    if pages:
        joined = [" ".join(page) for page in pages]
        yield Paragraph(style, level, [t for page in pages for t in page], joined[:-1], joined[-1])


def _clean(text):
    return WHITESPACE.sub(" ", text).strip()


def _blocks(element):
    """The `w:p` elements under `element`, in order, outside any table of contents."""
    for child in element:
        name = epub._local(child)
        if name == "p":
            yield child
        elif name in BLOCKS and not (name == "sdt" and _is_contents(child)):
            yield from _blocks(child)


def _is_contents(sdt):
    return any(epub._local(e) == "docPartGallery" and _attribute(e, "val") == TOC_GALLERY
               for child in sdt if epub._local(child) == "sdtPr" for e in child.iter())


def _text(element):
    """The strings of a paragraph's text and breaks. Deleted and moved-from text, field codes and
    drawings are in elements this does not enter."""
    for child in element:
        name = epub._local(child)
        if name == "t":
            yield sentences.plain(child.text or "")
        elif name == "br":
            yield PAGE if _attribute(child, "type") == "page" else LINE
        elif name in CHARACTERS:
            yield CHARACTERS[name]
        elif name in INLINE:
            yield from _text(child)


def _styles(root):
    """`({style id: Style}, the default paragraph style's id)` for `styles.xml`."""
    styles, default = {}, None
    for element in () if root is None else root:
        if epub._local(element) != "style" or _attribute(element, "type") != "paragraph":
            continue
        ident = _attribute(element, "styleId")
        styles[ident] = Style(_value(element, "name") or "", _value(element, "basedOn"),
                              _level(_value(_child(element, "pPr"), "outlineLvl")))
        if _attribute(element, "default") in ("1", "true", "on"):
            default = ident
    return styles, default


def _style_level(styles, ident):
    """The outline level of the style, else of the nearest style it is based on that has one."""
    seen = set()
    while ident in styles and ident not in seen:
        seen.add(ident)
        if styles[ident].level is not None:
            return styles[ident].level
        ident = styles[ident].based_on
    return None


def _level(value):
    return int(value) if value is not None and value.isdecimal() else None


def _title(core):
    values = () if core is None else (_clean(sentences.plain("".join(e.itertext())))
                                      for e in core if epub._local(e) == "title")
    return next((v for v in values if v), None)


def _child(element, name):
    return next((e for e in element if epub._local(e) == name), None)


def _attribute(element, name):
    """The attribute called `name` in any namespace, or None."""
    return next((v for k, v in element.attrib.items() if k.rsplit("}", 1)[-1] == name), None)


def _value(element, name):
    """The `w:val` of the first `name` child of `element`, or None."""
    child = None if element is None else _child(element, name)
    return None if child is None else _attribute(child, "val")


def _xml(archive, path):
    """The root of the entry `path`, or None when the archive has none."""
    try:
        entry = archive.getinfo(path)
    except KeyError:
        return None
    if entry.compress_type not in epub.COMPRESSIONS:
        raise DocxError(f"{path} uses a compression Word does not use")
    with archive.open(entry) as f:
        data = f.read(epub.MOST_ENTRY_BYTES + 1)
    if entry.file_size > epub.MOST_ENTRY_BYTES or len(data) > epub.MOST_ENTRY_BYTES:
        raise DocxError(f"{path} is larger than {epub.MOST_ENTRY_BYTES} bytes")
    epub._check_xml(data, path)
    return ElementTree.fromstring(data)
