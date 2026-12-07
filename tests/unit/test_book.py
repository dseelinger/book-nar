import hashlib
import json
import os
import tempfile
import unittest

from booknar import book

SAMPLE = {
    "frontMatter": True,
    "chapters": [
        {"index": 0, "title": "Moby-Dick; or, The Whale", "words": 3,
         "paragraphs": [["Call me Ishmael."]]},
        {"index": 1, "title": "CHAPTER 133. THE CHASE—FIRST DAY.", "words": 10,
         "paragraphs": [["Call me Ishmael.", "Some years ago."], ["It is a way."]]},
    ],
}


def build(data=SAMPLE):
    return book.from_chapters_json(data, title="Moby-Dick", author="Herman Melville",
                                   source="Project Gutenberg #2701", source_sha256="0" * 64)


class Ids(unittest.TestCase):
    def test_chapter_ids_are_zero_based_positions_and_the_rest_are_one_based(self):
        b = build()
        self.assertEqual([c["id"] for c in b["chapters"]], ["c000", "c001"])
        c1 = b["chapters"][1]
        self.assertEqual([p["id"] for p in c1["paragraphs"]], ["c001.p001", "c001.p002"])
        self.assertEqual([s["id"] for s in c1["paragraphs"][0]["sentences"]],
                         ["c001.p001.s001", "c001.p001.s002"])
        self.assertEqual(c1["paragraphs"][1]["sentences"][0]["id"], "c001.p002.s001")

    def test_a_thousandth_paragraph_is_refused(self):
        data = {"chapters": [{"title": "t", "paragraphs": [["Word."]] * 1000}]}
        with self.assertRaises(book.BookError):
            build(data)

    def test_nine_hundred_ninety_nine_paragraphs_fit_in_three_digits(self):
        data = {"chapters": [{"title": "t", "paragraphs": [["Word."]] * 999}]}
        self.assertEqual(build(data)["chapters"][0]["paragraphs"][-1]["id"], "c000.p999")

    def test_an_index_that_disagrees_with_its_position_is_refused(self):
        data = {"chapters": [{"index": 1, "title": "t", "paragraphs": [["Word."]]}]}
        with self.assertRaises(book.BookError):
            build(data)


class FrontMatter(unittest.TestCase):
    def test_only_the_first_chapter_is_front_matter(self):
        self.assertEqual([c["front_matter"] for c in build()["chapters"]], [True, False])

    def test_no_chapter_is_front_matter_when_the_source_says_none(self):
        data = dict(SAMPLE, frontMatter=False)
        self.assertEqual([c["front_matter"] for c in build(data)["chapters"]], [False, False])


class Hashes(unittest.TestCase):
    def test_a_sentence_hash_is_the_sha256_of_its_exact_text(self):
        s = build()["chapters"][1]["paragraphs"][0]["sentences"][0]
        self.assertEqual(s["text"], "Call me Ishmael.")
        self.assertEqual(s["sha256"], "458f3ceeeec730139693560ecf66c9c22d9c7bc7dcb0599e8e10b667dfeac043")

    def test_a_paragraph_hash_covers_its_sentences_joined_by_newlines(self):
        p = build()["chapters"][1]["paragraphs"][0]
        self.assertEqual(p["sha256"], "3dc22fc3427de248bb237a2867388792f02bdbf019439d7d1990d0851ec7c1c8")

    def test_a_chapter_hash_covers_its_paragraphs_joined_by_blank_lines(self):
        c = build()["chapters"][1]
        self.assertEqual(c["sha256"], "d3424e76b47b741bdc664ea30013bc83ad3924d195fa1ea436989843e59d8d4a")

    def test_text_is_hashed_as_utf8_without_normalizing(self):
        self.assertNotEqual(book.sha256_text("THE CHASE—FIRST DAY"), book.sha256_text("THE CHASE-FIRST DAY"))
        self.assertNotEqual(book.sha256_text("Word."), book.sha256_text("Word. "))


class Words(unittest.TestCase):
    def test_words_are_counted_per_sentence_and_summed_upward(self):
        c = build()["chapters"][1]
        self.assertEqual([s["words"] for s in c["paragraphs"][0]["sentences"]], [3, 3])
        self.assertEqual([p["words"] for p in c["paragraphs"]], [6, 4])
        self.assertEqual(c["words"], 10)

    def test_a_source_word_count_that_disagrees_is_refused(self):
        data = {"chapters": [{"title": "t", "words": 5, "paragraphs": [["Two words."]]}]}
        with self.assertRaises(book.BookError):
            build(data)


class Malformed(unittest.TestCase):
    def test_empty_sentences_paragraphs_and_line_breaks_are_refused(self):
        for paragraphs in ([["  "]], [[]], [["One.\nTwo."]], [[3]]):
            with self.subTest(paragraphs=paragraphs), self.assertRaises(book.BookError):
                build({"chapters": [{"title": "t", "paragraphs": paragraphs}]})

    def test_a_chapter_that_is_not_an_object_is_refused(self):
        with self.assertRaises(book.BookError):
            build({"chapters": ["CHAPTER I."]})


class ImportFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.source = os.path.join(self.tmp.name, "chapters.json")
        with open(self.source, "w", encoding="utf-8") as f:
            json.dump(SAMPLE, f, ensure_ascii=False)
        self.book_dir = os.path.join(self.tmp.name, "books", "moby-dick")

    def run_import(self):
        book.import_chapters_json(self.source, self.book_dir, title="Moby-Dick", author="Herman Melville",
                                  source="Project Gutenberg #2701")
        with open(os.path.join(self.book_dir, "book.json"), "rb") as f:
            return f.read()

    def test_importing_twice_writes_identical_bytes(self):
        self.assertEqual(self.run_import(), self.run_import())

    def test_book_json_keeps_non_ascii_text_as_utf8_with_lf_endings(self):
        raw = self.run_import()
        self.assertIn("THE CHASE—FIRST DAY".encode("utf-8"), raw)
        self.assertNotIn(b"\r\n", raw)
        self.assertTrue(raw.endswith(b"}\n"))

    def test_book_json_records_metadata_language_and_the_source_hash(self):
        b = json.loads(self.run_import().decode("utf-8"))
        self.assertEqual((b["format"], b["version"], b["language"]), ("booknar-book", 1, "en"))
        self.assertEqual((b["title"], b["author"], b["source"]),
                         ("Moby-Dick", "Herman Melville", "Project Gutenberg #2701"))
        with open(self.source, "rb") as f:
            self.assertEqual(b["imported_from"]["sha256"], hashlib.sha256(f.read()).hexdigest())

    def test_a_file_that_is_not_json_is_refused_and_writes_nothing(self):
        with open(self.source, "w", encoding="utf-8") as f:
            f.write("{not json")
        with self.assertRaises(book.BookError):
            self.run_import()
        self.assertFalse(os.path.exists(self.book_dir))


if __name__ == "__main__":
    unittest.main()
