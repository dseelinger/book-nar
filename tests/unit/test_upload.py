import io
import json
import os
import tempfile
import unittest
import urllib.parse
import zipfile
from unittest import mock

from booknar import atomic, jobs, upload, web
from tests.unit import test_docx, test_epub
from tests.unit.test_web import FakeRunner, headers

TEXT = b"""Title: The Night Watch

Author: A. Writer

*** START OF THE PROJECT GUTENBERG EBOOK ***

CHAPTER 1.

One sentence here. Another one here.

CHAPTER 2.

A third sentence.

*** END OF THE PROJECT GUTENBERG EBOOK ***
"""


class AddBook(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.realpath(os.path.join(tmp.name, "books"))
        os.makedirs(self.root)
        self.api = web.Api(FakeRunner(jobs.Queue(self.root)))

    def add(self, body=TEXT, name="watch.txt", length=None, host="127.0.0.1:8470", origin="http://127.0.0.1:8470",
            content_type="application/octet-stream", **query):
        fields = {"Host": host}
        if origin:
            fields["Origin"] = origin
        if content_type:
            fields["Content-Type"] = content_type
        length = len(body) if length is None else length
        if length != "":
            fields["Content-Length"] = str(length)
        target = "/api/books?" + urllib.parse.urlencode(dict(query, name=name))
        status, kind, reply, _ = self.api.handle("POST", target, headers(**fields), io.BytesIO(body))
        return status, json.loads(reply) if kind == "application/json" else reply.decode()

    def book(self, folder):
        with open(os.path.join(self.root, folder, "book.json"), "rb") as f:
            return json.load(f)

    def test_a_text_file_becomes_a_book_in_a_folder_named_for_its_title(self):
        status, added = self.add()
        self.assertEqual((status, added["book"], added["title"], added["author"]),
                         (201, "the-night-watch", "The Night Watch", "A. Writer"))
        self.assertEqual([c["title"] for c in added["chapters"]], ["CHAPTER 1.", "CHAPTER 2."])
        self.assertEqual(added["words"], 9)
        self.assertEqual(self.book("the-night-watch")["source"], "watch.txt")
        self.assertEqual(os.listdir(self.root), ["the-night-watch"])
        self.assertEqual(sorted(os.listdir(os.path.join(self.root, "the-night-watch"))), ["book.json", "home.json"])

    def test_pasted_text_imports_as_the_same_file_does(self):
        self.add()
        status, added = self.add(name="pasted.txt", source="pasted text")
        self.assertEqual((status, added["book"]), (201, "the-night-watch-2"))
        file, pasted = self.book("the-night-watch"), self.book(added["book"])
        self.assertEqual(pasted.pop("source"), "pasted text")
        file.pop("source")
        self.assertEqual(pasted, file)

    def test_an_epub_becomes_a_book(self):
        status, added = self.add(test_epub.one_page(), name="watch.EPUB")
        self.assertEqual((status, added["book"], added["author"]), (201, "the-night-watch", "H. G. Wellstone"))
        self.assertEqual(self.book("the-night-watch")["imported_from"]["layout"], "epub")

    def test_a_word_document_becomes_a_book(self):
        data = test_docx.make(test_docx.p("Chapter 1") + test_docx.p("One sentence."))
        status, added = self.add(data, name="watch.DOCX", title="The Night Watch", author="A. Writer")
        self.assertEqual((status, added["book"], added["author"]), (201, "the-night-watch", "A. Writer"))
        self.assertEqual(self.book("the-night-watch")["imported_from"]["layout"], "docx")

    def test_a_given_title_and_author_name_the_book(self):
        status, added = self.add(b"Only a sentence.", title="Café: Alice's Day", author="Me")
        self.assertEqual((status, added["book"], added["title"], added["author"]),
                         (201, "cafe-alices-day", "Café: Alice's Day", "Me"))

    def test_an_existing_folder_gets_a_numbered_folder_and_keeps_its_book(self):
        path = os.path.join(self.root, "the-night-watch", "book.json")
        atomic.write_bytes(path, b"finished work")
        os.makedirs(os.path.join(self.root, "the-night-watch-2"))
        status, added = self.add()
        self.assertEqual((status, added["book"]), (201, "the-night-watch-3"))
        with open(path, "rb") as f:
            self.assertEqual(f.read(), b"finished work")
        self.assertEqual(os.listdir(os.path.join(self.root, "the-night-watch-2")), [])

    def test_a_body_above_the_limit_is_refused_before_it_is_read(self):
        for name, query, most in (("watch.txt", {}, 16), ("pasted.txt", {"source": "pasted text"}, 16),
                                  ("watch.epub", {}, 50), ("watch.docx", {}, 50)):
            status, message = self.add(name=name, length=most * 1024 * 1024 + 1, **query)
            self.assertEqual((status, message), (413, f"a book file may be at most {most} MB\n"), name)
        self.assertEqual(os.listdir(self.root), [])

    def test_an_epub_over_the_text_limit_is_accepted(self):
        size = 16 * 1024 * 1024 + 1

        def padded(length):
            return test_epub.make({
                "OEBPS/content.opf": test_epub.package(test_epub.item("one", "one.xhtml"), '<itemref idref="one"/>'),
                "OEBPS/one.xhtml": test_epub.page("<p>Word.</p>"), "OEBPS/picture": "x" * length}, zipfile.ZIP_STORED)

        body = padded(size - len(padded(0)))
        self.assertEqual(len(body), size)
        self.assertEqual(self.add(body, name="watch.epub")[0], 201)

    def test_a_request_from_elsewhere_is_refused_and_writes_nothing(self):
        for status, change in ((403, {"host": "evil.example:8470"}), (403, {"origin": "http://evil.example"}),
                               (403, {"origin": "null"}), (415, {"content_type": "text/plain"}),
                               (415, {"content_type": None}), (411, {"length": ""}), (400, {"length": "-1"}),
                               (400, {"length": "9" * 5000})):
            self.assertEqual(self.add(**change)[0], status, change)
        self.assertEqual(os.listdir(self.root), [])

    def test_a_folder_name_with_dots_or_separators_is_refused(self):
        for folder in ("..", "a..b", "../out", "..\\out", "a/b", "a\\b", "C:\\Books", ".hidden", "end.", "con",
                       "NUL.txt", "queue.json", "serving.lock"):
            status, message = self.add(folder=folder)
            self.assertEqual((status, "not a folder name" in message), (400, True), folder)
        self.assertEqual(os.listdir(self.root), [])
        self.assertEqual(os.listdir(os.path.dirname(self.root)), ["books"])

    def test_a_title_cannot_put_a_book_outside_the_books_folder(self):
        for title, folder in (("../..", "book"), ("..\\..\\out", "out"), ("a/b", "a-b"), ("CON", "con-book")):
            status, added = self.add(title=title)
            self.assertEqual((status, added["book"]), (201, folder), title)
        self.assertEqual(os.listdir(os.path.dirname(self.root)), ["books"])

    def test_a_refused_import_says_why_and_leaves_nothing(self):
        for body, name, said in ((b"No names here.", "pasted.txt", "pasted.txt: the file names no title; fill in Title"),
                                 (b"not a zip", "bad.epub", "bad.epub: the file is not an EPUB"),
                                 (b"", "empty.txt", "empty.txt: the text has no paragraphs"),
                                 (TEXT, "chapters.json", ".txt, .epub or .docx"),
                                 (TEXT, "", ".txt, .epub or .docx"),
                                 (b"old", "old.doc", "save it as .docx in Word")):
            status, message = self.add(body, name=name)
            self.assertEqual(status, 400, message)
            self.assertTrue(message.startswith(said) or said in message, message)
            self.assertNotIn(self.root, message)
        self.assertEqual(os.listdir(self.root), [])

    def test_a_failed_import_leaves_no_temporary_file(self):
        with mock.patch("booknar.importer.import_file", side_effect=OSError("disk full")):
            self.assertEqual(self.add(), (400, "disk full\n"))
        with mock.patch("booknar.importer.import_file", side_effect=RecursionError):
            with self.assertRaises(RecursionError):
                self.add()
        self.assertEqual(os.listdir(self.root), [])

    def test_an_upload_that_stops_early_leaves_nothing(self):
        status, message = self.add(length=len(TEXT) + 1)
        self.assertEqual((status, "stopped before" in message), (400, True))
        self.assertEqual(os.listdir(self.root), [])

    def test_the_body_is_read_in_pieces(self):
        sizes = []

        class Counting(io.BytesIO):
            def read(self, size=-1):
                sizes.append(size)
                return super().read(size)

        with mock.patch.object(upload, "CHUNK", 16):
            upload.add(self.root, Counting(TEXT), len(TEXT), "watch.txt")
        self.assertGreater(len(sizes), 1)
        self.assertLessEqual(max(sizes), 16)

    def test_the_sweep_removes_only_what_a_killed_upload_left(self):
        atomic.write_bytes(os.path.join(upload.staging(self.root, "aaaa"), "upload.txt"), TEXT)
        atomic.write_bytes(os.path.join(self.root, "moby-dick", "book.json"), b"{}")
        upload.sweep(self.root, "aaaa")
        self.assertEqual(os.listdir(self.root), ["moby-dick"])

    def test_the_sweep_leaves_another_pcs_staging_folder(self):
        other = upload.staging(self.root, "bbbb")
        upload.sweep(self.root, "aaaa")
        self.assertEqual(os.listdir(self.root), [os.path.basename(other)])


class Dispatch(unittest.TestCase):
    """The size limit each path gets before `Api.handle` is called."""

    def reply(self, method, path, length):
        seen = []
        api = mock.Mock()
        api.handle.side_effect = lambda *args, **kwargs: seen.append(args[3]) or web.text(200, "")
        handler = web.handler(api).__new__(web.handler(api))
        handler.path, handler.headers = path, headers(Content_Length=str(length))
        handler.rfile = io.BytesIO(b"x" * 8)
        status = []
        handler.reply = lambda *args: status.append(args[0])
        handler.dispatch(method)
        return status[0], seen[0] if seen else None, handler.rfile

    def test_only_the_upload_may_send_more_than_the_usual_limit(self):
        status, body, stream = self.reply("POST", "/api/books?name=a.txt", web.MAX_BODY + 1)
        self.assertEqual((status, body is stream, stream.tell()), (200, True, 0))
        for method, path in (("POST", "/api/queue"), ("POST", "/api/books-folder"), ("POST", "/api/books/x"),
                             ("DELETE", "/api/books"), ("GET", "/api/books")):
            self.assertEqual(self.reply(method, path, web.MAX_BODY + 1)[:2], (413, None), (method, path))
