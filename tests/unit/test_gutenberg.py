import csv
import gzip
import io
import json
import os
import tempfile
import unittest
import urllib.error
from unittest import mock

from booknar import gutenberg, jobs, upload, web
from tests.unit import test_epub
from tests.unit.test_web import FakeRunner, headers

COLUMNS = ["Text#", "Type", "Issued", "Title", "Language", "Authors", "Subjects", "LoCC", "Bookshelves"]
ROWS = [
    ["2701", "Text", "2001-07-01", "Moby Dick; Or, The Whale", "en", "Melville, Herman, 1819-1891", "", "", ""],
    ["5200", "Text", "2005-08-17", "Metamorphosis", "en", "Kafka, Franz, 1883-1924", "", "", ""],
    ["1342", "Text", "1998-06-01", "Pride and Prejudice", "en", "Austen, Jane, 1775-1817", "", "", ""],
    ["2000", "Text", "1999-12-01", "Don Quijote", "es", "Cervantes Saavedra, Miguel de, 1547-1616", "", "", ""],
    ["9000", "Sound", "2010-01-01", "Moby Dick, read aloud", "en", "Melville, Herman, 1819-1891", "", "", ""],
    ["9001", "Text", "2012-01-01", "Letters in two languages", "en; fr", "Anonymous", "", "", ""],
]

# The record of #5200, cut down to its rights line, which is Gutenberg's own text.
RDF_COPYRIGHT = b"""<?xml version="1.0" encoding="utf-8"?>
<rdf:RDF xmlns:pgterms="http://www.gutenberg.org/2009/pgterms/" xmlns:dcterms="http://purl.org/dc/terms/"
  xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <pgterms:ebook rdf:about="ebooks/5200">
    <dcterms:rights>Copyrighted. Read the copyright notice inside this book for details.</dcterms:rights>
    <dcterms:title>Metamorphosis</dcterms:title>
  </pgterms:ebook>
</rdf:RDF>
"""


def rdf(rights):
    return RDF_COPYRIGHT.replace(b"Copyrighted. Read the copyright notice inside this book for details.", rights)


def catalog(rows=ROWS):
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(COLUMNS)
    writer.writerows(rows)
    return gzip.compress(out.getvalue().encode("utf-8"))


class Fake:
    """Answers each URL from `pages`; a value that is an exception is raised."""

    def __init__(self, pages):
        self.pages = dict(pages)
        self.asked = []

    def __call__(self, url, limit):
        self.asked.append(url)
        page = self.pages.get(url)
        if isinstance(page, Exception):
            raise page
        if page is None:
            raise gutenberg.GutenbergError(f"no page {url}")
        return page[:limit + 1]


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.realpath(tmp.name)
        self.clock = 1_000_000.0
        self.fake = Fake({gutenberg.CATALOG_URL: catalog()})
        self.finder = gutenberg.Finder(self.root, fetch=self.fake, now=lambda: self.clock)

    def titles(self, **kw):
        return [b["title"] for b in self.finder.search(**kw)["books"]]

    def stored(self):
        return os.path.join(self.root, gutenberg.CATALOG_FILE)


class Search(Base):
    def test_a_search_matches_title_and_author_in_any_case(self):
        self.assertEqual(self.titles(query="MOBY"), ["Moby Dick; Or, The Whale"])
        self.assertEqual(self.titles(query="kafka"), ["Metamorphosis"])
        self.assertEqual(self.titles(query="herman whale"), ["Moby Dick; Or, The Whale"])

    def test_only_text_rows_are_found(self):
        self.assertNotIn("Moby Dick, read aloud", self.titles(query="moby"))

    def test_the_language_is_english_unless_changed(self):
        self.assertNotIn("Don Quijote", self.titles())
        self.assertEqual(self.titles(language="es"), ["Don Quijote"])
        self.assertIn("Letters in two languages", self.titles(language="fr"))
        self.assertIn("Don Quijote", self.titles(language="all"))

    def test_results_sort_by_title_author_or_newest_release(self):
        self.assertEqual(self.titles(sort="title"),
                         ["Letters in two languages", "Metamorphosis", "Moby Dick; Or, The Whale",
                          "Pride and Prejudice"])
        self.assertEqual(self.titles(sort="author"),
                         ["Letters in two languages", "Pride and Prejudice", "Metamorphosis",
                          "Moby Dick; Or, The Whale"])
        self.assertEqual(self.titles(sort="date"),
                         ["Letters in two languages", "Metamorphosis", "Moby Dick; Or, The Whale",
                          "Pride and Prejudice"])

    def test_a_result_shows_number_title_author_language_and_release_date(self):
        self.assertEqual(self.finder.search("kafka")["books"],
                         [{"number": 5200, "title": "Metamorphosis", "author": "Kafka, Franz, 1883-1924",
                           "language": "en", "issued": "2005-08-17"}])

    def test_an_unknown_sort_is_refused(self):
        with self.assertRaises(gutenberg.GutenbergError):
            self.finder.search(sort="popularity")

    def test_a_long_result_list_is_cut_and_its_total_given(self):
        rows = [[str(n), "Text", "2000-01-01", f"Book {n}", "en", "A", "", "", ""] for n in range(1, 251)]
        self.fake.pages[gutenberg.CATALOG_URL] = catalog(rows)
        found = self.finder.search("book")
        self.assertEqual((found["total"], len(found["books"])), (250, gutenberg.SHOWN))


class Catalog(Base):
    def test_the_catalog_is_downloaded_when_a_search_first_needs_it(self):
        self.assertFalse(os.path.exists(self.stored()))
        self.finder.search("moby")
        self.finder.search("kafka")
        self.assertEqual(self.fake.asked, [gutenberg.CATALOG_URL])
        self.assertEqual(os.listdir(self.root), [gutenberg.CATALOG_FILE])

    def test_a_catalog_older_than_seven_days_is_downloaded_again(self):
        self.finder.search("moby")
        old = os.stat(self.stored()).st_mtime
        self.clock = old + 7 * 86400 - 1
        self.finder.search("moby")
        self.assertEqual(len(self.fake.asked), 1)
        self.clock = old + 7 * 86400 + 1
        self.finder.search("moby")
        self.assertEqual(len(self.fake.asked), 2)

    def test_a_failed_refresh_uses_the_stored_copy_and_says_so(self):
        self.finder.search("moby")
        self.clock = os.stat(self.stored()).st_mtime + 9 * 86400
        self.fake.pages[gutenberg.CATALOG_URL] = gutenberg.GutenbergError("cannot reach gutenberg.org: down")
        found = self.finder.search("moby")
        self.assertEqual(found["total"], 1)
        self.assertIn("could not be refreshed", found["warning"])
        self.assertIn("cannot reach gutenberg.org", found["warning"])
        self.assertEqual(os.listdir(self.root), [gutenberg.CATALOG_FILE])

    def test_a_failed_refresh_is_not_tried_again_for_an_hour(self):
        self.finder.search("moby")
        self.clock = os.stat(self.stored()).st_mtime + 9 * 86400
        self.fake.pages[gutenberg.CATALOG_URL] = gutenberg.GutenbergError("down")
        self.finder.search("moby")
        self.finder.search("moby")
        self.assertEqual(len(self.fake.asked), 2)
        self.clock += 3601
        self.finder.search("moby")
        self.assertEqual(len(self.fake.asked), 3)

    def test_a_failed_first_download_is_an_error_and_leaves_no_file(self):
        self.fake.pages[gutenberg.CATALOG_URL] = gutenberg.GutenbergError("cannot reach gutenberg.org: down")
        with self.assertRaisesRegex(gutenberg.GutenbergError, "cannot be downloaded"):
            self.finder.search("moby")
        self.assertEqual(os.listdir(self.root), [])

    def test_a_download_that_is_not_the_catalog_never_replaces_the_stored_one(self):
        self.finder.search("moby")
        self.clock = os.stat(self.stored()).st_mtime + 9 * 86400
        with open(self.stored(), "rb") as f:
            before = f.read()
        for bad in (b"<html>busy</html>", catalog()[:-20], gzip.compress(b"a,b\n1,2\n")):
            self.fake.pages[gutenberg.CATALOG_URL] = bad
            self.finder._failed = None
            self.assertIn("could not be refreshed", self.finder.search("moby")["warning"])
        with open(self.stored(), "rb") as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(os.listdir(self.root), [gutenberg.CATALOG_FILE])


class Rights(unittest.TestCase):
    def test_only_the_exact_public_domain_text_passes(self):
        self.assertTrue(gutenberg.public_domain(rdf(b"Public domain in the USA.")))
        for rights in (b"Copyrighted. Read the copyright notice inside this book for details.",
                       b"Public domain in the USA", b"public domain in the usa.", b""):
            self.assertFalse(gutenberg.public_domain(rdf(rights)), rights)

    def test_a_record_that_is_not_xml_or_has_no_rights_fails(self):
        self.assertFalse(gutenberg.public_domain(b"not xml"))
        self.assertFalse(gutenberg.public_domain(b"<rdf:RDF xmlns:rdf='http://www.w3.org/1999/02/22-rdf-syntax-ns#'/>"))


class Add(Base):
    def setUp(self):
        super().setUp()
        self.epub = test_epub.one_page()
        self.fake.pages.update({
            gutenberg.RDF_URL.format(2701): rdf(b"Public domain in the USA."),
            gutenberg.EPUB_URL.format(2701): self.epub,
            gutenberg.RDF_URL.format(5200): RDF_COPYRIGHT,
            gutenberg.EPUB_URL.format(5200): self.epub,
        })

    def test_a_public_domain_book_becomes_a_book_whose_source_is_its_gutenberg_number(self):
        folder, b = self.finder.add(2701)
        self.assertEqual((folder, b["title"], b["source"]), ("the-night-watch", "The Night Watch",
                                                              "Project Gutenberg #2701"))
        with open(os.path.join(self.root, folder, "book.json"), "rb") as f:
            self.assertEqual(json.load(f)["source"], "Project Gutenberg #2701")

    def test_a_book_under_us_copyright_is_never_downloaded(self):
        with self.assertRaisesRegex(gutenberg.GutenbergError, "still under US copyright"):
            self.finder.add(5200)
        self.assertEqual(self.fake.asked, [gutenberg.RDF_URL.format(5200)])
        self.assertEqual(os.listdir(self.root), [])

    def test_an_epub_over_the_upload_limit_is_refused_and_leaves_nothing(self):
        self.fake.pages[gutenberg.EPUB_URL.format(2701)] = b"x" * (upload.MAX_BYTES[".epub"] + 1)
        with self.assertRaisesRegex(gutenberg.GutenbergError, "larger than 50 MB"):
            self.finder.add(2701)
        self.assertEqual(os.listdir(self.root), [])

    def test_a_file_that_is_not_an_epub_leaves_nothing(self):
        self.fake.pages[gutenberg.EPUB_URL.format(2701)] = b"<html>sorry</html>"
        with self.assertRaises(ValueError):
            self.finder.add(2701)
        self.assertEqual(os.listdir(self.root), [])

    def test_a_failed_download_leaves_nothing(self):
        self.fake.pages[gutenberg.EPUB_URL.format(2701)] = gutenberg.GutenbergError("cannot reach gutenberg.org")
        with self.assertRaises(gutenberg.GutenbergError):
            self.finder.add(2701)
        self.assertEqual(os.listdir(self.root), [])

    def test_a_number_that_is_not_a_positive_integer_is_refused(self):
        for number in ("2701", 0, -1, True, None, 2.5):
            with self.assertRaises(gutenberg.GutenbergError):
                self.finder.add(number)
        self.assertEqual(self.fake.asked, [])


class Response:
    def __init__(self, body, length=None):
        self.body = io.BytesIO(body)
        self.headers = {} if length is None else {"Content-Length": str(length)}

    def read(self, n):
        return self.body.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Fetch(unittest.TestCase):
    def test_the_request_names_book_nar(self):
        with mock.patch("urllib.request.urlopen", return_value=Response(b"abc")) as opened:
            self.assertEqual(gutenberg.fetch("https://www.gutenberg.org/x", 10), b"abc")
        self.assertTrue(opened.call_args[0][0].get_header("User-agent").startswith("book-nar"))

    def test_a_body_that_announces_more_than_the_limit_is_refused_unread(self):
        with mock.patch("urllib.request.urlopen", return_value=Response(b"abc", length=11)):
            with self.assertRaisesRegex(gutenberg.GutenbergError, "larger than"):
                gutenberg.fetch("https://www.gutenberg.org/x", 10)

    def test_a_body_with_no_length_is_read_one_byte_past_the_limit(self):
        with mock.patch("urllib.request.urlopen", return_value=Response(b"x" * 50)):
            self.assertEqual(len(gutenberg.fetch("https://www.gutenberg.org/x", 10)), 11)

    def test_a_network_failure_is_a_plain_message(self):
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("no route")):
            with self.assertRaisesRegex(gutenberg.GutenbergError, "cannot reach gutenberg.org: no route"):
                gutenberg.fetch("https://www.gutenberg.org/x", 10)


class Api(Base):
    def setUp(self):
        super().setUp()
        self.fake.pages[gutenberg.RDF_URL.format(2701)] = rdf(b"Public domain in the USA.")
        self.fake.pages[gutenberg.EPUB_URL.format(2701)] = test_epub.one_page()
        self.fake.pages[gutenberg.RDF_URL.format(5200)] = RDF_COPYRIGHT
        self.api = web.Api(FakeRunner(jobs.Queue(self.root)), fetch=self.fake)

    def get(self, target):
        status, kind, reply, _ = self.api.handle("GET", target, headers(Host="127.0.0.1:8470"))
        return status, json.loads(reply) if kind == "application/json" else reply.decode()

    def post(self, body):
        fields = {"Host": "127.0.0.1:8470", "Origin": "http://127.0.0.1:8470", "Content-Type": "application/json"}
        status, kind, reply, _ = self.api.handle("POST", "/api/gutenberg/add", headers(**fields),
                                                 json.dumps(body).encode())
        return status, json.loads(reply) if kind == "application/json" else reply.decode()

    def test_the_search_answers_with_the_matches(self):
        status, found = self.get("/api/gutenberg?q=moby&language=en&sort=date")
        self.assertEqual((status, found["total"], found["books"][0]["number"]), (200, 1, 2701))

    def test_a_search_that_cannot_run_is_a_plain_refusal(self):
        self.assertEqual(self.get("/api/gutenberg?sort=popularity")[0], 400)
        self.fake.pages[gutenberg.CATALOG_URL] = gutenberg.GutenbergError("down")
        self.assertEqual(self.get("/api/gutenberg?q=moby")[0], 400)

    def test_adding_a_book_answers_with_its_chapters_as_an_upload_does(self):
        status, added = self.post({"number": 2701})
        self.assertEqual((status, added["book"], added["title"]), (201, "the-night-watch", "The Night Watch"))
        self.assertTrue(added["chapters"])

    def test_adding_a_copyrighted_book_says_so_and_adds_nothing(self):
        status, message = self.post({"number": 5200})
        self.assertEqual(status, 400)
        self.assertIn("still under US copyright", message)
        self.assertEqual(os.listdir(self.root), [])

    def test_adding_without_a_number_is_a_plain_refusal(self):
        self.assertEqual(self.post({"number": "2701"})[0], 400)


if __name__ == "__main__":
    unittest.main()
