import io
import os
import tempfile
import unittest
import zipfile
from unittest import mock

from booknar import book, docx, importer

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
PAGE_BREAK = '<w:br w:type="page"/>'


def style(ident, name, *, level=None, based_on=None, default=False):
    based = f'<w:basedOn w:val="{based_on}"/>' if based_on else ""
    outline = "" if level is None else f'<w:pPr><w:outlineLvl w:val="{level}"/></w:pPr>'
    marked = ' w:default="1"' if default else ""
    return f'<w:style w:type="paragraph" w:styleId="{ident}"{marked}><w:name w:val="{name}"/>{based}{outline}</w:style>'


STYLES = (style("Normal", "Normal", default=True) + style("Heading1", "heading 1", level=0, based_on="Normal")
          + style("Heading2", "heading 2", level=1, based_on="Normal")
          + style("Heading3", "heading 3", level=2, based_on="Normal")
          + style("Part", "Part", based_on="Heading1") + style("TOCHeading", "TOC Heading", level=9, based_on="Heading1")
          + style("TOC1", "toc 1", based_on="Normal") + style("Number", "Chapter Number")
          + style("Name", "Chapter Name"))


def r(text):
    return f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r>'


def p(text="", style=None, *, inner=None, props="", mark=""):
    """A paragraph of `text`, or of the runs `inner`."""
    props = (f'<w:pStyle w:val="{style}"/>' if style else "") + props + (f"<w:rPr>{mark}</w:rPr>" if mark else "")
    return f"<w:p><w:pPr>{props}</w:pPr>{r(text) if inner is None else inner}</w:p>"


def make(body, *, title=None, creator=None, styles=STYLES, extra=None):
    """The bytes of a `.docx` with `body` in its document."""
    meta = (f"<dc:title>{title}</dc:title>" if title else "") + (f"<dc:creator>{creator}</dc:creator>" if creator else "")
    entries = {
        docx.DOCUMENT: f'<w:document xmlns:w="{W}"><w:body>{body}</w:body></w:document>',
        docx.STYLES: f'<w:styles xmlns:w="{W}">{styles}</w:styles>',
        docx.CORE: f'<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/'
                   f'core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/">{meta}</cp:coreProperties>',
        **(extra or {}),
    }
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as z:
        for path, text in entries.items():
            z.writestr(path, text)
    return stream.getvalue()


def chapters(body, **options):
    """`(title, paragraphs as text)` for each chapter of a document."""
    return [(c["title"], [" ".join(s) for s in c["paragraphs"]])
            for c in docx.read(make(body, **options))[2]["chapters"]]


def parse(body, **options):
    return book.parse(make(body, **options), "draft.docx", title="Draft", author="Me")


class Outline(unittest.TestCase):
    def test_heading_1_and_heading_2_each_start_a_chapter(self):
        body = p("One", "Heading1") + p("First.") + p("Two", "Heading2") + p("Later", "Heading3") + p("Second.")
        self.assertEqual(chapters(body), [("One", ["First."]), ("Two", ["Later", "Second."])])

    def test_a_heading_1_directly_above_a_heading_2_joins_it_in_one_title(self):
        body = p("Chapter 1", "Heading1") + p("") + p("The Arrival", "Heading2") + p("Word.")
        self.assertEqual(chapters(body), [("Chapter 1. The Arrival", ["Word."])])

    def test_a_style_based_on_heading_1_and_a_paragraph_level_start_chapters(self):
        body = (p("One", "Part") + p("First.") + p("Two", props='<w:outlineLvl w:val="1"/>') + p("Second.")
                + p("Contents", "TOCHeading"))
        self.assertEqual(chapters(body), [("One", ["First."]), ("Two", ["Second.", "Contents"])])

    def test_a_heading_with_no_paragraph_after_it_gives_no_chapter(self):
        body = p("One", "Heading1") + p("Word.") + p("The End", "Heading1")
        self.assertEqual(chapters(body), [("One", ["Word."])])

    def test_text_before_a_page_break_in_a_heading_is_a_paragraph_of_its_own(self):
        heading = p(style="Heading1", inner=r("Some text") + f"<w:r>{PAGE_BREAK}</w:r>" + r("Prologue"))
        body = p("Front.") + heading + p("Word.")
        self.assertEqual(chapters(body), [("Chapter 1", ["Front.", "Some text"]), ("Prologue", ["Word."])])

    def test_a_break_ends_a_paragraph_and_is_a_space_in_a_heading(self):
        broken = r("One") + "<w:r><w:br/></w:r>" + r("Two")
        body = p(style="Heading1", inner=broken + f"<w:r>{PAGE_BREAK}</w:r>") + p(inner=broken)
        self.assertEqual(chapters(body), [("One Two", ["One", "Two"])])


class ChapterStyles(unittest.TestCase):
    def test_a_number_style_and_a_title_style_give_the_chapters(self):
        body = (p("For my mother.") + p("Prologue", "Name") + p("Before.") + p("More before.")
                + p("Chapter 1", "Number") + p("") + p("The Arrival", "Name") + p("First.") + p("Chapter one of two.")
                + p("Chapter 2", "Number") + p("The Tide", "Name") + p("Second.")
                + p("Epilogue", "Number") + p("After.") + p("The End", "Number"))
        b = parse(body)
        self.assertEqual([(c["title"], c["front_matter"]) for c in b["chapters"]], [
            ("Draft", True), ("Prologue", False), ("Chapter 1. The Arrival", False), ("Chapter 2. The Tide", False),
            ("Epilogue", False)])
        self.assertEqual(b["chapters"][2]["paragraphs"][1]["sentences"][0]["text"], "Chapter one of two.")

    def test_with_every_paragraph_in_one_style_chapter_lines_start_chapters(self):
        broken = p(inner=r("Roses.") + "<w:r><w:br/></w:r>" + r("Violets."))
        body = p("Chapter 1") + broken + p("Chapter 2") + p("Second.")
        self.assertEqual(chapters(body), [("Chapter 1", ["Roses.", "Violets."]), ("Chapter 2", ["Second."])])

    def test_a_document_with_no_headings_is_one_chapter_that_is_not_front_matter(self):
        b = parse(p("One.") + p("Two."))
        self.assertEqual([(c["title"], c["front_matter"], c["words"]) for c in b["chapters"]], [("Draft", False, 2)])


class Text(unittest.TestCase):
    def read(self, body):
        return chapters(body)[0][1]

    def test_deleted_and_moved_from_text_are_not_read_and_inserted_and_moved_to_text_is(self):
        inner = (r("Kept") + '<w:del><w:r><w:delText> gone</w:delText></w:r></w:del>'
                 + f'<w:moveFrom>{r(" away")}</w:moveFrom>' + f'<w:ins>{r(" added")}</w:ins>'
                 + f'<w:moveTo>{r(" here.")}</w:moveTo>')
        self.assertEqual(self.read(p(inner=inner)), ["Kept added here."])

    def test_a_paragraph_whose_mark_is_deleted_joins_the_next_one(self):
        body = p("One ", "Heading1", mark="<w:del/>") + p("two.") + p("Three.", mark="<w:del/>")
        self.assertEqual(self.read(body), ["One two.", "Three."])

    def test_a_former_style_kept_by_a_tracked_change_is_not_used(self):
        changed = p("Word.", props='<w:pPrChange><w:pPr><w:pStyle w:val="Heading1"/></w:pPr></w:pPrChange>')
        self.assertEqual(chapters(changed), [("Chapter 1", ["Word."])])

    def test_field_codes_contents_text_boxes_and_footnotes_are_not_read(self):
        field = (r("Seen") + '<w:r><w:instrText> PAGE </w:instrText></w:r><w:r><w:footnoteReference w:id="1"/></w:r>'
                 + f'<w:r><w:drawing><w:txbxContent>{p("Boxed.")}</w:txbxContent></w:drawing></w:r>' + r("."))
        contents = ('<w:sdt><w:sdtPr><w:docPartObj><w:docPartGallery w:val="Table of Contents"/></w:docPartObj>'
                    f'</w:sdtPr><w:sdtContent>{p("Contents", "TOCHeading")}{p("Listed")}</w:sdtContent></w:sdt>')
        footnotes = f'<w:footnotes xmlns:w="{W}">{p("A note.")}</w:footnotes>'
        body = contents + p("Chapter 1 ..... 3", "TOC1") + p(inner=field)
        self.assertEqual(chapters(body, extra={"word/footnotes.xml": footnotes}), [("Chapter 1", ["Seen."])])

    def test_table_cells_links_tabs_and_hyphens_are_read(self):
        inner = (f'<w:hyperlink>{r("A")}</w:hyperlink><w:r><w:tab/><w:t>well</w:t><w:noBreakHyphen/>'
                 '<w:t>read cell.</w:t></w:r>')
        body = f"<w:tbl><w:tr><w:tc>{p(inner=inner)}</w:tc></w:tr></w:tbl><w:sdt><w:sdtContent>{p('Inside.')}" \
               "</w:sdtContent></w:sdt>"
        self.assertEqual(self.read(body), ["A well-read cell.", "Inside."])

    def test_a_document_over_two_megabytes_is_read(self):
        padding = f'<w:del><w:r><w:delText>{"x" * (3 * 1024 * 1024)}</w:delText></w:r></w:del>'
        self.assertEqual(self.read(p(inner=r("Word.") + padding)), ["Word."])


class Naming(unittest.TestCase):
    def test_the_title_is_the_document_property_and_the_creator_is_not_the_author(self):
        data = make(p("Word."), title="The Night Watch", creator="Office PC")
        with self.assertRaisesRegex(book.BookError, "the file names no author; give --author"):
            book.parse(data, "draft.docx")
        b = book.parse(data, "draft.docx", author="Me")
        self.assertEqual((b["title"], b["author"], b["imported_from"]["layout"]), ("The Night Watch", "Me", "docx"))


class Refusals(unittest.TestCase):
    def refused(self, data, name, message):
        with self.assertRaisesRegex(book.BookError, message):
            book.parse(data, name, title="T", author="A")

    def test_a_doc_file_says_to_save_it_as_docx(self):
        self.refused(b"old", "draft.doc", "save it as .docx in Word")

    def test_a_docx_that_is_not_a_zip_is_damaged_or_password_protected(self):
        self.refused(b"old", "draft.docx", "damaged or password-protected")

    def test_a_zip_without_a_document_or_a_document_without_text_is_refused(self):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as z:
            z.writestr("other.txt", "x")
        self.refused(stream.getvalue(), "draft.docx", "not a Word document")
        self.refused(make(p("")), "draft.docx", "no text to read")

    def test_a_docx_that_cannot_be_opened_says_to_close_it_in_word(self):
        with tempfile.TemporaryDirectory() as folder:
            with mock.patch("booknar.importer.open", create=True, side_effect=PermissionError(13, "denied")):
                with self.assertRaisesRegex(book.BookError, "open in Word, close it"):
                    importer.import_file(os.path.join(folder, "draft.docx"), folder)
                with self.assertRaises(PermissionError):
                    importer.import_file(os.path.join(folder, "draft.txt"), folder)
