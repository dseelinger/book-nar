import io
import time
import unittest
import zipfile
from unittest import mock

from booknar import book, epub, sentences

CONTAINER = """<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>
"""

ENCRYPTION = """<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container"
    xmlns:enc="http://www.w3.org/2001/04/xmlenc#">
  <enc:EncryptedData><enc:EncryptionMethod Algorithm="ALGORITHM"/>
  <enc:CipherData><enc:CipherReference URI="OEBPS/one.xhtml"/></enc:CipherData></enc:EncryptedData>
</encryption>
"""


def package(manifest, spine):
    return f"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="id">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:title>The Night Watch</dc:title>
    <dc:creator>H. G. Wellstone</dc:creator>
  </metadata>
  <manifest>{manifest}</manifest>
  <spine>{spine}</spine>
</package>
"""


def page(body):
    return f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" "http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">
<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Page</title><style>p {{ margin: 0 }}</style></head>
<body>{body}</body></html>
"""


def item(ident, href):
    return f'<item id="{ident}" href="{href}" media-type="application/xhtml+xml"/>'


def make(entries, compression=zipfile.ZIP_DEFLATED):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression) as z:
        for path, text in {"mimetype": "application/epub+zip", "META-INF/container.xml": CONTAINER,
                           **entries}.items():
            z.writestr(path, text)
    return stream.getvalue()


def one_page(extra=None):
    return make({"OEBPS/content.opf": package(item("one", "one.xhtml"), '<itemref idref="one"/>'),
                 "OEBPS/one.xhtml": page("<p>Secret.</p>"), **(extra or {})})


class Spine(unittest.TestCase):
    def test_three_spine_items_are_three_chapters_in_spine_order(self):
        manifest = (item("one", "text/one.xhtml") + item("two", "text/two%20page.xhtml")
                    + item("three", "text/three.xhtml"))
        data = make({
            "OEBPS/content.opf": package(
                manifest, '<itemref idref="three"/><itemref idref="one"/><itemref idref="two"/>'),
            "OEBPS/text/one.xhtml": page("<h1>Chapter One</h1><h2>The Lamp</h2><p>The lamp was lit&nbsp;at dusk.</p>"
                                         "<p>Mr. Hale <em>climbed</em>\n the stair.</p>"),
            "OEBPS/text/two page.xhtml": page("<div><p>The tide was out.</p><h3>Later</h3><p>Night fell.</p></div>"),
            "OEBPS/text/three.xhtml": page("<h2>Preface</h2><p>Written at sea &amp; ashore.</p>"),
        })
        title, author, read = epub.read(data)
        self.assertEqual((title, author), ("The Night Watch", "H. G. Wellstone"))
        self.assertEqual([c["title"] for c in read["chapters"]], ["Preface", "Chapter One. The Lamp", "Chapter 3"])
        self.assertEqual([c["paragraphs"] for c in read["chapters"]], [
            [["Written at sea & ashore."]],
            [["The lamp was lit at dusk."], ["Mr. Hale climbed the stair."]],
            [["The tide was out."], ["Later"], ["Night fell."]],
        ])
        self.assertFalse(read["frontMatter"])

    def test_a_spine_with_no_text_gives_a_reason_not_an_empty_book(self):
        data = make({"OEBPS/content.opf": package(item("cover", "cover.xhtml"), '<itemref idref="cover"/>'),
                     "OEBPS/cover.xhtml": page('<div><img src="cover.jpg" alt=""/></div>')})
        with self.assertRaisesRegex(epub.EpubError, "no text"):
            epub.read(data)

    def test_an_imported_epub_takes_its_title_and_author_from_the_package(self):
        b = book.parse(one_page(), "night-watch.epub")
        self.assertEqual((b["title"], b["author"], b["source"], b["imported_from"]["layout"]),
                         ("The Night Watch", "H. G. Wellstone", "night-watch.epub", "epub"))


def spine(bodies, refs=None):
    """An EPUB with a page for each body, named in the spine in order, or as `refs` says."""
    names = [f"i{n}" for n in range(1, len(bodies) + 1)]
    manifest = "".join(item(name, f"{name}.xhtml") for name in names)
    itemrefs = "".join(f'<itemref idref="{name}"/>' for name in (names if refs is None else refs))
    return make({"OEBPS/content.opf": package(manifest, itemrefs),
                 **{f"OEBPS/{name}.xhtml": page(body) for name, body in zip(names, bodies)}})


class Gutenberg(unittest.TestCase):
    HEADER = "<h1>The Project Gutenberg eBook of The Night Watch</h1><p>Release date: May 1, 2001</p>"
    START = "<p>*** START OF THE PROJECT GUTENBERG EBOOK THE NIGHT WATCH ***</p>"
    END = "<p>*** END OF THE PROJECT GUTENBERG EBOOK THE NIGHT WATCH ***</p>"

    def bodies(self):
        return [self.HEADER + self.START + "<h2>Title Page</h2><p>By H. G. Wellstone.</p>",
                "<h2>Chapter 1</h2><p>It was night.</p>",
                self.END + "<p>Full license text.</p>"]

    def paragraphs(self, chapters):
        return [p[0] if isinstance(p, list) else p for c in chapters["chapters"] for p in c["paragraphs"]]

    def test_the_gutenberg_header_and_license_are_dropped_from_an_epub(self):
        _, _, chapters = epub.read(spine(self.bodies()))
        self.assertEqual([c["title"] for c in chapters["chapters"]], ["Title Page", "Chapter 1"])
        self.assertEqual(self.paragraphs(chapters), ["By H. G. Wellstone.", "It was night."])

    def test_spine_items_after_the_gutenberg_end_line_give_no_chapter(self):
        _, _, chapters = epub.read(spine(self.bodies() + ["<p>back</p>"]))
        self.assertEqual(len(chapters["chapters"]), 2)
        self.assertNotIn("back", self.paragraphs(chapters))

    def test_the_rest_of_the_gutenberg_header_item_is_front_matter(self):
        _, _, chapters = epub.read(spine(self.bodies()))
        self.assertTrue(chapters["frontMatter"])
        b = book.parse(spine(self.bodies()), "night-watch.epub")
        self.assertEqual(b["chapters"][0]["title"], "The Night Watch")

    def test_a_gutenberg_header_alone_in_its_item_leaves_no_front_matter(self):
        bodies = [self.HEADER + self.START, "<h2>Chapter 1</h2><p>It was night.</p>", self.END]
        _, _, chapters = epub.read(spine(bodies))
        self.assertFalse(chapters["frontMatter"])
        self.assertEqual([c["title"] for c in chapters["chapters"]], ["Chapter 1"])

    def test_an_epub_without_gutenberg_markers_reads_as_before(self):
        _, _, chapters = epub.read(spine(["<h2>One</h2><p>A.</p>", "<h2>Two</h2><p>B.</p>"]))
        self.assertFalse(chapters["frontMatter"])
        self.assertEqual(self.paragraphs(chapters), ["A.", "B."])

    def test_a_start_line_without_an_end_line_keeps_everything_after_it(self):
        _, _, chapters = epub.read(spine([self.HEADER + self.START + "<p>Title.</p>", "<p>Story.</p>"]))
        self.assertEqual(self.paragraphs(chapters), ["Title.", "Story."])


class Limits(unittest.TestCase):
    SIZE = len(page("<p>Word.</p>").encode())

    def test_spine_items_whose_total_passes_the_limit_refuse_the_book(self):
        with mock.patch.object(epub, "MOST_ENTRY_BYTES", 2000), \
                mock.patch.object(epub, "MOST_SPINE_BYTES", 3 * self.SIZE - 1):
            with self.assertRaisesRegex(epub.EpubError, f"more than {3 * self.SIZE - 1} bytes of markup"):
                epub.read(spine(["<p>Word.</p>"] * 3))

    def test_an_item_counts_again_each_time_the_spine_names_it(self):
        # The second body has no paragraphs, so reading it gives no chapter.
        for body in ("<p>Word.</p>", "<div>    </div>"):
            data = spine([body, "<p>Word.</p>"], ["i1"] * 4 + ["i2"])
            with self.subTest(body), mock.patch.object(epub, "MOST_SPINE_BYTES", 3 * self.SIZE):
                with self.assertRaisesRegex(epub.EpubError, "bytes of markup"):
                    epub.read(data)

    def test_an_epub_at_both_limits_reads_whole(self):
        with mock.patch.object(epub, "MOST_SPINE_BYTES", 3 * self.SIZE), \
                mock.patch.object(epub, "MOST_CHAPTERS", 3):
            self.assertEqual(len(epub.read(spine(["<p>Word.</p>"] * 3))[2]["chapters"]), 3)

    def test_a_thousand_chapters_are_read(self):
        b = book.parse(spine(["<p>Word.</p>"] * 1000), "long.epub")
        self.assertEqual((len(b["chapters"]), b["chapters"][-1]["id"]), (1000, "c999"))

    def test_the_chapter_after_the_thousandth_refuses_the_book_before_the_next_item_is_read(self):
        data = spine(["<p>Word.</p>"] * 1002)
        with mock.patch.object(epub, "_chapter", wraps=epub._chapter) as chapter:
            with self.assertRaisesRegex(epub.EpubError, "more than 1000 chapters"):
                epub.read(data)
        self.assertEqual(chapter.call_count, 1001)

    def test_a_book_past_a_sentence_or_paragraph_limit_is_refused_before_the_next_item_is_read(self):
        cases = (("MOST_SENTENCES", ["<p>One. Two. Three.</p>"], "paragraph in chapter 1 has more than 2 sentences"),
                 ("MOST_PARAGRAPHS", ["<p>One.</p>" * 3], "chapter 1 has more than 2 paragraphs"),
                 ("MOST_BOOK_SENTENCES", ["<p>One.</p>", "<p>Two. Three.</p>"], "more than 2 sentences"))
        for limit, bodies, message in cases:
            data = spine(bodies + ["<p>Unread.</p>"])
            with self.subTest(limit), mock.patch.object(sentences, limit, 2), \
                    mock.patch.object(epub, "_chapter", wraps=epub._chapter) as chapter:
                with self.assertRaisesRegex(epub.EpubError, message):
                    epub.read(data)
                self.assertEqual(chapter.call_count, len(bodies))

    def test_a_book_at_every_sentence_and_paragraph_limit_reads_whole(self):
        with mock.patch.object(sentences, "MOST_SENTENCES", 2), mock.patch.object(sentences, "MOST_PARAGRAPHS", 2), \
                mock.patch.object(sentences, "MOST_BOOK_SENTENCES", 4):
            read = epub.read(spine(["<p>One. Two.</p><p>Three.</p>", "<p>Four.</p>"]))[2]
        self.assertEqual([c["paragraphs"] for c in read["chapters"]], [[["One.", "Two."], ["Three."]], [["Four."]]])


class Time(unittest.TestCase):
    def test_unterminated_markup_is_read_in_time_proportional_to_its_size(self):
        cases = {unit: unit * (2 ** 20 // len(unit))
                 for unit in ("<", "<script>", "<body>", "<body ", "<script ", "<p ", "<h1 ", "<!--")}
        cases["<script ...>"] = "<script " * 2 ** 17 + ">"
        for name, markup in cases.items():
            with self.subTest(name):
                started = time.monotonic()
                list(epub._blocks(markup))
                self.assertLess(time.monotonic() - started, 5)

    def test_unclosed_elements_and_comments_hide_nothing_after_them(self):
        markup = "<script>one <style>x</style>two <!--y-->three <!-- four"
        self.assertEqual(list(epub._blocks(markup)), [(False, "one two three <!-- four")])

    def test_a_spine_of_ten_thousand_references_is_read(self):
        read = epub.read(spine(["<div></div>", "<p>Word.</p>"], ["i1"] * 9_999 + ["i2"]))[2]
        self.assertEqual([c["paragraphs"] for c in read["chapters"]], [[["Word."]]])

    def test_a_spine_of_more_than_ten_thousand_references_is_refused_before_any_item_is_read(self):
        data = spine(["<p>Word.</p>"], ["i1"] * 10_001)
        with mock.patch.object(epub, "_chapter", wraps=epub._chapter) as chapter:
            with self.assertRaisesRegex(epub.EpubError, "more than 10000 references"):
                epub.read(data)
        chapter.assert_not_called()

    def test_an_empty_entry_the_spine_names_again_is_read_once(self):
        data = make({"OEBPS/content.opf": package(item("empty", "empty.xhtml") + item("one", "one.xhtml"),
                                                  '<itemref idref="empty"/>' * 3 + '<itemref idref="one"/>'),
                     "OEBPS/empty.xhtml": "", "OEBPS/one.xhtml": page("<p>Word.</p>")})
        with mock.patch.object(epub, "_bytes", wraps=epub._bytes) as read:
            epub.read(data)
        names = [call.args[1].filename for call in read.call_args_list]
        self.assertEqual(names.count("OEBPS/empty.xhtml"), 1)

    def test_an_entry_named_in_another_case_is_found(self):
        data = make({"OEBPS/content.opf": package(item("one", "ONE.xhtml"), '<itemref idref="one"/>'),
                     "OEBPS/one.xhtml": page("<p>Word.</p>")})
        self.assertEqual(epub.read(data)[2]["chapters"][0]["paragraphs"], [["Word."]])


class Characters(unittest.TestCase):
    def test_an_entry_of_control_characters_reads_as_empty(self):
        read = epub.read(spine(["\x03" * 50, "<p>Word.</p>"]))[2]
        self.assertEqual([c["paragraphs"] for c in read["chapters"]], [[["Word."]]])
        with self.assertRaisesRegex(epub.EpubError, "no text"):
            epub.read(spine(["\x03" * 50] * 2))

    def test_raw_and_referenced_control_characters_start_no_heading_or_paragraph(self):
        read = epub.read(spine(["<p>One\x01two\x02three&#12;&#x81;&#1;.\tFour.</p>"]))[2]
        self.assertEqual(read["chapters"], [{"title": "Chapter 1", "paragraphs": [["One two three .", "Four."]]}])

    def test_words_with_only_a_control_character_between_them_stay_apart(self):
        for control in ("\x0c", "\x0b", "\x85"):
            with self.subTest(repr(control)):
                read = epub.read(spine([f"<p>word{control}word</p>"]))[2]
                self.assertEqual(read["chapters"][0]["paragraphs"], [["word word"]])

    def test_control_characters_in_the_package_title_become_spaces(self):
        text = package(item("one", "one.xhtml"), '<itemref idref="one"/>').replace("Night", "Night\x85&#x9f;")
        self.assertEqual(epub.read(one_page({"OEBPS/content.opf": text}))[0], "The Night Watch")

    def test_an_epub_over_the_character_limit_is_refused_before_the_next_item_is_read(self):
        # The last body's headings lead no paragraph, so it gives no chapter.
        for body in ("<p>Twelve here.</p>", "<h1>Twelve here.</h1><p>A.</p>", "<h1>Twelve here.</h1>"):
            data = spine([body, body, "<p>Unread.</p>"])
            with self.subTest(body), mock.patch.object(sentences, "MOST_BOOK_CHARACTERS", 20), \
                    mock.patch.object(epub, "_chapter", wraps=epub._chapter) as chapter:
                with self.assertRaisesRegex(epub.EpubError, "more than 20 characters"):
                    epub.read(data)
                self.assertEqual(chapter.call_count, 2)

    def test_a_chapter_title_made_of_long_headings_refuses_the_book(self):
        data = spine(["<h1>Twelve here.</h1><h2>Twelve more.</h2><p>Word.</p>"])
        with mock.patch.object(sentences, "MOST_TITLE_CHARACTERS", 20):
            with self.assertRaisesRegex(book.BookError, "the title of chapter 1 has more than 20 characters"):
                book.parse(data, "x.epub")

    def test_headings_past_the_title_limit_are_not_joined(self):
        data = spine(["<h1>abcde</h1>" * 100 + "<p>Word.</p>"])
        with mock.patch.object(sentences, "MOST_TITLE_CHARACTERS", 20):
            title = epub.read(data)[2]["chapters"][0]["title"]
        self.assertEqual(title, ". ".join(["abcde"] * 5))

    def test_a_long_package_title_or_author_is_refused(self):
        for what, old in (("title", "The Night Watch"), ("author", "H. G. Wellstone")):
            text = package(item("one", "one.xhtml"), '<itemref idref="one"/>').replace(old, "x" * 21)
            with self.subTest(what), mock.patch.object(sentences, "MOST_TITLE_CHARACTERS", 20):
                with self.assertRaisesRegex(book.BookError, f"the {what} has more than 20 characters"):
                    book.parse(one_page({"OEBPS/content.opf": text}), "x.epub")


class Xml(unittest.TestCase):
    def refuses(self, entries, message):
        with self.assertRaisesRegex(epub.EpubError, message):
            epub.read(one_page(entries))

    def opf(self, prolog="", metadata="", encoding="utf-8"):
        text = package(item("one", "one.xhtml"), '<itemref idref="one"/>')
        text = text.replace("<package ", prolog + "<package ").replace("</metadata>", metadata + "</metadata>")
        return {"OEBPS/content.opf": text.replace('encoding="utf-8"', f'encoding="{encoding}"').encode(encoding)}

    def test_a_package_above_the_xml_limit_is_refused(self):
        with mock.patch.object(epub, "MOST_XML_BYTES", 400):
            self.refuses({}, "content.opf is larger than 400 bytes")

    def test_a_package_that_declares_an_entity_is_refused_in_any_encoding(self):
        for encoding in ("utf-8", "utf-16"):
            with self.subTest(encoding):
                self.refuses(self.opf('<!DOCTYPE package [<!ENTITY a "aaaa">]>', encoding=encoding),
                             "content.opf declares an entity")

    def test_a_container_or_encryption_file_that_declares_an_entity_is_refused(self):
        declared = '<!DOCTYPE x [<!ENTITY a "aaaa">]>'
        for path, text in (("META-INF/container.xml", CONTAINER.replace("<container", declared + "<container")),
                           ("META-INF/encryption.xml", declared + ENCRYPTION)):
            with self.subTest(path):
                self.refuses({path: text}, f"{path} declares an entity")

    def test_a_package_that_declares_default_attributes_is_refused(self):
        self.refuses(self.opf('<!DOCTYPE package [<!ATTLIST item x CDATA "aaaa">]>'), "declares an attribute list")

    def test_a_package_with_a_long_namespace_name_is_refused(self):
        for declaration in ("xmlns:a", "xmlns"):
            with self.subTest(declaration):
                self.refuses(self.opf(metadata=f'<x {declaration}="{"a" * 257}"/>'), "namespace name")

    def test_a_package_with_a_doctype_that_declares_nothing_is_read(self):
        doctype = '<!DOCTYPE package PUBLIC "+//ISBN 0-9673008-1-9//DTD OEB 1.2 Package//EN" "oebpkg12.dtd">'
        self.assertEqual(epub.read(one_page(self.opf(doctype)))[0], "The Night Watch")


class Refusals(unittest.TestCase):
    def test_an_encrypted_epub_is_refused_as_protected(self):
        data = one_page({"META-INF/encryption.xml":
                         ENCRYPTION.replace("ALGORITHM", "http://www.w3.org/2001/04/xmlenc#aes128-cbc")})
        with self.assertRaisesRegex(epub.EpubError, "protected"):
            epub.read(data)

    def test_obfuscated_fonts_do_not_protect_the_text(self):
        data = one_page({"META-INF/encryption.xml":
                         ENCRYPTION.replace("ALGORITHM", "http://www.idpf.org/2008/embedding")})
        self.assertEqual(epub.read(data)[2]["chapters"][0]["paragraphs"], [["Secret."]])

    def test_a_file_that_is_not_a_zip_gives_a_reason(self):
        with self.assertRaisesRegex(epub.EpubError, "not a zip"):
            epub.read(b"plain text")

    def test_an_entry_above_the_size_limit_refuses_the_book(self):
        data = one_page({"OEBPS/one.xhtml": page("<p>" + "word " * 1000 + "</p>")})
        with mock.patch.object(epub, "MOST_ENTRY_BYTES", 2000):
            with self.assertRaisesRegex(epub.EpubError, "one.xhtml is larger"):
                epub.read(data)

    def test_an_entry_compressed_by_a_method_epub_does_not_allow_is_refused(self):
        entries = {"OEBPS/content.opf": package(item("one", "one.xhtml"), '<itemref idref="one"/>'),
                   "OEBPS/one.xhtml": page("<p>Secret.</p>")}
        for method in (zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA):
            with self.subTest(method), self.assertRaisesRegex(epub.EpubError, "compression EPUB does not allow"):
                epub.read(make(entries, method))

    def test_a_refused_epub_is_a_refused_book(self):
        with self.assertRaisesRegex(book.BookError, "not a zip"):
            book.parse(b"plain text", "x.epub")
