import os
import tempfile
import unittest
from unittest import mock

from booknar import book, importer, sentences, textbook

GUTENBERG = """\
The Project Gutenberg eBook of The Night Watch

This ebook is for the use of anyone anywhere in the United States and
most other parts of the world at no cost.

Title: The Night Watch

Author: H. G. Wellstone

Release date: January 1, 1900 [eBook #9001]

*** START OF THE PROJECT GUTENBERG EBOOK THE NIGHT WATCH ***




THE NIGHT WATCH

by H. G. Wellstone


CONTENTS

I. The Lamp
II. The Shore


I.
THE LAMP.


The lamp was lit at dusk, as it had been
every night for forty years.

Mr. Hale climbed the stair slowly.


CHAPTER II.

THE SHORE.

Nothing moved on the shore. The tide was out.

*** END OF THE PROJECT GUTENBERG EBOOK THE NIGHT WATCH ***

Updated editions will replace the previous one.
"""

WITH_CONTENTS = """\
Title: The Long Chase

*** START OF THE PROJECT GUTENBERG EBOOK THE LONG CHASE ***

THE LONG CHASE

by A. Pursuer


CONTENTS

CHAPTER 1. Departure.

CHAPTER 2. The Harbour.

CHAPTER 3. The Chase.

AFTERCONTENTS

ETYMOLOGY.

The word is old.

EXTRACTS.

Many have written of it.


CHAPTER 1. Departure.

They left at dawn.


CHAPTER 2. The Harbour.

The harbour was quiet.

CHAPTER 3. The Chase.

The chase began.

*** END OF THE PROJECT GUTENBERG EBOOK THE LONG CHASE ***
"""


def read(text, default_title="Project Gutenberg #9001"):
    return textbook.read(text.encode("utf-8"), default_title)


def titles(data):
    return [c["title"] for c in data["chapters"]]


def paragraphs(chapter):
    return [" ".join(p) for p in chapter["paragraphs"]]


def parse(text, **options):
    return book.parse(text.encode("utf-8"), "Short Notes.txt", **options)


class Chapters(unittest.TestCase):
    def test_the_gutenberg_header_and_footer_are_dropped_and_roman_numerals_start_chapters(self):
        title, author, data = read(GUTENBERG)
        self.assertEqual((title, author), ("The Night Watch", "H. G. Wellstone"))
        self.assertEqual(titles(data), ["The Night Watch", "I. THE LAMP.", "CHAPTER II. THE SHORE."])
        self.assertEqual(paragraphs(data["chapters"][1]),
                         ["The lamp was lit at dusk, as it had been every night for forty years.",
                          "Mr. Hale climbed the stair slowly."])
        self.assertEqual(paragraphs(data["chapters"][2]), ["Nothing moved on the shore. The tide was out."])
        everything = " ".join(line for c in data["chapters"] for line in paragraphs(c))
        self.assertNotIn("Project Gutenberg", everything)
        self.assertNotIn("Updated editions", everything)

    def test_a_paragraph_is_split_into_its_sentences(self):
        _, _, data = read("One. Two.\n")
        self.assertEqual(data["chapters"][0]["paragraphs"], [["One.", "Two."]])

    def test_a_text_with_no_headings_is_one_chapter_named_for_the_file(self):
        title, author, data = read("First paragraph,\nwrapped.\n\nSecond paragraph.\n", "Short Notes")
        self.assertEqual((title, author), (None, None))
        self.assertEqual(titles(data), ["Short Notes"])
        self.assertEqual(paragraphs(data["chapters"][0]), ["First paragraph, wrapped.", "Second paragraph."])

    def test_a_text_with_no_blank_line_is_one_paragraph_per_line(self):
        for end_of_line in ("\n", "\r\n", "\r"):
            with self.subTest(repr(end_of_line)):
                lines = ("Chapter 1", "\u201cMay I?\u201d she asked.", "#", "He said no.", "")
                data = read(end_of_line.join(lines))[2]
                self.assertEqual(titles(data), ["Chapter 1"])
                self.assertEqual(paragraphs(data["chapters"][0]),
                                 ["\u201cMay I?\u201d she asked.", "#", "He said no."])

    def test_blank_lines_before_or_after_the_text_do_not_join_its_lines(self):
        text = "Chapter 1\nThe lamp was lit.\nIt burned all night."
        for before, after in (("\n", ""), ("", "\n\n"), ("\r\n \t\r\n", "\r\n\r\n  \r\n")):
            with self.subTest(before=before, after=after):
                data = read(before + text + after)[2]
                self.assertEqual(titles(data), ["Chapter 1"])
                self.assertEqual(paragraphs(data["chapters"][0]), ["The lamp was lit.", "It burned all night."])

    def test_a_hard_wrapped_text_with_a_blank_line_joins_its_lines(self):
        _, _, data = read("CHAPTER 1\n\nThe lamp was lit\nat dusk.\nIt burned\nall night.\n\n"
                          "CHAPTER 2\n\nThe tide\nwas out.\n")
        self.assertEqual(titles(data), ["CHAPTER 1", "CHAPTER 2"])
        self.assertEqual([paragraphs(c) for c in data["chapters"]],
                         [["The lamp was lit at dusk. It burned all night."], ["The tide was out."]])

    def test_a_wrapped_paragraph_ending_in_a_roman_numeral_is_not_a_heading(self):
        _, _, data = read("He was crowned as Henry\nVIII.\n\nThe end.\n")
        self.assertEqual(len(data["chapters"]), 1)
        self.assertEqual(paragraphs(data["chapters"][0]), ["He was crowned as Henry VIII.", "The end."])

    def test_a_text_with_no_paragraphs_gives_a_reason(self):
        with self.assertRaisesRegex(book.BookError, "no paragraphs"):
            parse("\n\n   \n", title="T", author="A")

    def test_feeding_one_line_at_a_time_gives_the_same_book_as_reading_it_whole(self):
        parser = textbook.Parser()
        pieces = []
        for line in GUTENBERG.split("\n"):
            pieces.extend(parser.feed(line))
        self.assertTrue(pieces)
        pieces.extend(parser.finish())
        self.assertEqual(textbook.assemble(parser, pieces, "Project Gutenberg #9001"), read(GUTENBERG))

    def test_a_gutenberg_paragraph_arrives_once_the_blank_line_after_it_is_fed(self):
        parser = textbook.Parser()
        for line in ("*** START OF THE PROJECT GUTENBERG EBOOK X ***", "CHAPTER 1", "", "It began."):
            self.assertEqual(parser.feed(line), [])
        self.assertEqual(parser.feed(""), [(textbook.CHAPTER, "CHAPTER 1"), (textbook.PARAGRAPH, "It began.")])

    def test_crlf_lines_and_a_byte_order_mark_are_read(self):
        data = "﻿CHAPTER 1\r\n\r\nIt began.\r\n".encode("utf-8")
        self.assertEqual(titles(textbook.read(data, "T")[2]), ["CHAPTER 1"])


class Limits(unittest.TestCase):
    def refused(self, limit, text, message):
        """The lines fed before a text is refused with `limit` patched to 2."""
        with mock.patch.object(sentences, limit, 2), \
                mock.patch.object(textbook.Parser, "feed", autospec=True, side_effect=textbook.Parser.feed) as feed:
            with self.assertRaisesRegex(book.BookError, f"Short Notes.txt: {message}"):
                parse(text, title="T", author="A")
        return feed.call_count

    def test_a_text_past_a_limit_is_refused(self):
        for limit, text, message in (
                ("MOST_PARAGRAPHS", "One.\n\nTwo.\n\nThree.\n", "chapter 1 has more than 2 paragraphs"),
                ("MOST_SENTENCES", "One. Two. Three.\n", "a paragraph in chapter 1 has more than 2 sentences"),
                ("MOST_BOOK_SENTENCES", "CHAPTER 1\n\nOne. Two.\n\nCHAPTER 2\n\nThree.\n",
                 "the book has more than 2 sentences")):
            with self.subTest(limit):
                self.refused(limit, text, message)

    def test_a_text_past_a_limit_is_not_read_further(self):
        text = "*** START OF X ***\n\nOne.\n\nTwo.\n\nThree.\n\n" + "More.\n\n" * 100
        self.assertEqual(self.refused("MOST_PARAGRAPHS", text, "chapter 1"), 8)

    def test_a_text_with_no_start_marker_is_split_no_further_than_the_limit(self):
        with mock.patch.object(sentences, "split", wraps=sentences.split) as split:
            self.refused("MOST_PARAGRAPHS", "One.\n\n" * 100, "chapter 1")
        self.assertEqual(split.call_count, 2)


class Characters(unittest.TestCase):
    def test_a_text_over_the_character_limit_is_refused_before_it_is_split(self):
        with mock.patch.object(sentences, "MOST_BOOK_CHARACTERS", 20), \
                mock.patch.object(sentences, "split", wraps=sentences.split) as split:
            with self.assertRaisesRegex(book.BookError, "Short Notes.txt: the text has more than 20 characters"):
                parse("One.\n\n" * 4, title="T", author="A")
        self.assertEqual(split.call_count, 0)

    def test_the_title_and_author_count_toward_the_character_limit(self):
        with mock.patch.object(sentences, "MOST_BOOK_CHARACTERS", 20):
            with self.assertRaisesRegex(book.BookError, "the book has more than 20 characters"):
                parse("Twelve here.\n", title="Titled", author="Author")

    def test_a_long_title_author_or_chapter_title_is_refused(self):
        cases = (("the title has", "Word.\n", {"title": "T" * 21, "author": "A"}),
                 ("the author has", "Word.\n", {"title": "T", "author": "A" * 21}),
                 ("the title has", f"Title: {'T' * 21}\n\n*** START OF X ***\n\nWord.\n", {"author": "A"}),
                 ("the title of chapter 1 has", "CHAPTER 1. A long way from home.\n\nWord.\n",
                  {"title": "T", "author": "A"}))
        for what, text, options in cases:
            with self.subTest(what), mock.patch.object(sentences, "MOST_TITLE_CHARACTERS", 20):
                with self.assertRaisesRegex(book.BookError, f"{what} more than 20 characters"):
                    parse(text, **options)

    def test_control_characters_become_spaces_and_tabs_and_line_ends_read_as_before(self):
        title, _, data = read("Title: A\x03B\n\n*** START OF X ***\n\nOne\ttwo\x01\x7f\x85\r\nthree.\rFour.\n")
        self.assertEqual(title, "A B")
        self.assertEqual(data["chapters"][0]["paragraphs"], [["One two three.", "Four."]])

    def test_words_with_only_a_control_character_between_them_stay_apart(self):
        for control in ("\x0c", "\x0b", "\x85"):
            with self.subTest(repr(control)):
                data = read(f"word{control}word\n")[2]
                self.assertEqual(data["chapters"][0]["paragraphs"], [["word word"]])

    def test_a_line_holding_only_a_form_feed_separates_two_paragraphs(self):
        data = read("One.\n\x0c\nTwo.\n")[2]
        self.assertEqual(data["chapters"][0]["paragraphs"], [["One."], ["Two."]])

    def test_a_refused_import_leaves_no_book_json(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "notes.txt")
            with open(path, "wb") as f:
                f.write(b"One.\n\nTwo.\n")
            for limit in ("MOST_BOOK_CHARACTERS", "MOST_TITLE_CHARACTERS"):
                made = os.path.join(folder, limit)
                with self.subTest(limit), mock.patch.object(sentences, limit, 2):
                    with self.assertRaisesRegex(book.BookError, "more than 2 characters"):
                        importer.import_file(path, made, title="Title", author="A")
                    self.assertFalse(os.path.exists(made))


class FrontMatter(unittest.TestCase):
    def test_a_contents_list_is_no_chapter_and_front_matter_is_one_chapter_named_for_the_book(self):
        for after_contents in ("Epilogue", "A plain line."):
            with self.subTest(after_contents):
                _, _, data = read(WITH_CONTENTS.replace("AFTERCONTENTS", after_contents))
                self.assertEqual(titles(data), ["The Long Chase", "CHAPTER 1. Departure.",
                                                "CHAPTER 2. The Harbour.", "CHAPTER 3. The Chase."])
                self.assertTrue(data["frontMatter"])
                self.assertIn("The word is old.", paragraphs(data["chapters"][0]))
                self.assertEqual(paragraphs(data["chapters"][1]), ["They left at dawn."])

    def test_a_book_that_opens_at_a_heading_has_no_front_matter(self):
        _, _, data = read("*** START OF THE PROJECT GUTENBERG EBOOK X ***\n\nCHAPTER I.\n\nOne.\n\n"
                          "CHAPTER II.\n\nTwo.\n")
        self.assertFalse(data["frontMatter"])
        self.assertEqual(len(data["chapters"]), 2)

    def test_chapters_after_a_contents_list_are_counted_without_the_front_matter(self):
        b = parse("Title: The Long Chase\r\n\r\n*** START OF THE PROJECT GUTENBERG EBOOK ***\r\n\r\n"
                  "CHAPTER 1. One.\r\n\r\nCHAPTER 2. Two.\r\n\r\nCHAPTER 3. Three.\r\n\r\nPreface.\r\n\r\n"
                  "CHAPTER 1. One.\r\n\r\nA tale.\r\n\r\nCHAPTER 2. Two.\r\n\r\nA song.\r\n\r\n"
                  "CHAPTER 3. Three.\r\n\r\nAn end.\r\n\r\n", author="A. Pursuer")
        self.assertEqual([c["front_matter"] for c in b["chapters"]], [True, False, False, False])

    def test_a_text_with_no_headings_is_not_front_matter(self):
        b = parse("Only this.\n", title="T", author="A")
        self.assertEqual([c["front_matter"] for c in b["chapters"]], [False])


class Metadata(unittest.TestCase):
    def test_title_and_author_come_from_the_header_and_the_source_is_the_file_name(self):
        b = parse(GUTENBERG)
        self.assertEqual((b["title"], b["author"], b["source"]),
                         ("The Night Watch", "H. G. Wellstone", "Short Notes.txt"))
        self.assertEqual(b["imported_from"]["layout"], "text")

    def test_given_options_replace_what_the_header_names(self):
        b = parse(GUTENBERG, title="Watch", author="Wellstone", source="Gutenberg #9001")
        self.assertEqual((b["title"], b["author"], b["source"]), ("Watch", "Wellstone", "Gutenberg #9001"))
        self.assertEqual(b["chapters"][0]["title"], "Watch")

    def test_a_missing_title_or_author_is_refused_naming_the_option(self):
        with self.assertRaisesRegex(book.BookError, "--title"):
            parse("Only this.\n", author="A")
        with self.assertRaisesRegex(book.BookError, "--author"):
            parse("Only this.\n", title="T")

    def test_a_json_file_needs_both_options(self):
        raw = b'{"chapters": [{"title": "t", "paragraphs": [["Word."]]}]}'
        with self.assertRaisesRegex(book.BookError, "--author"):
            book.parse(raw, "chapters.json", title="T")

    def test_another_extension_is_refused(self):
        with self.assertRaisesRegex(book.BookError, ".txt, .epub"):
            book.parse(b"x", "book.pdf", title="T", author="A")
