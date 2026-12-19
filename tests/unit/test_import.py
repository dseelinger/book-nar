import contextlib
import io
import json
import os
import tempfile
import unittest

from booknar import book, cli, home, importer, narration

TEXT = """Title: T

Author: A

*** START OF THE PROJECT GUTENBERG EBOOK T ***

CHAPTER 1.

Kept here. Changed here. Gone here.

*** END OF THE PROJECT GUTENBERG EBOOK T ***
"""
NEW_TEXT = TEXT.replace("Changed here. Gone here.", "Altered here.")
NARRATOR = "n" * 64


class Import(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.book_dir = os.path.join(self.root, "book")
        self.settings = os.path.join(self.root, "settings.json")
        self.addCleanup(home.use, home.use(os.path.join(self.root, "state")))  # the settings' default
        self.source = self.write("t.txt", TEXT)

    def write(self, name, text):
        path = os.path.join(self.root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["--settings", self.settings, "import", *argv, "--book", self.book_dir])
        return code, out.getvalue(), err.getvalue()

    def contents(self):
        found = {}
        for folder, _, names in os.walk(self.book_dir):
            for name in names:
                if name != narration.LOCK:
                    with open(os.path.join(folder, name), "rb") as f:
                        found[os.path.relpath(os.path.join(folder, name), self.book_dir)] = f.read()
        return found

    def narrate_all(self):
        """A narrator, and a done line and clip for every sentence of the imported book."""
        self.write("book/narrator/narrator.json", json.dumps({"narrator_hash": NARRATOR}))
        for c in narration.load_book(self.book_dir)["chapters"]:
            folder = os.path.join(narration.work_dir(self.book_dir), c["id"])
            lines = []
            for p in c["paragraphs"]:
                for s in p["sentences"]:
                    self.write(os.path.join(folder, f"{s['id']}.flac"), "clip")
                    lines.append(json.dumps({"id": s["id"], "text_sha": s["sha256"], "narrator_sha": NARRATOR}))
            self.write(os.path.join(folder, "done.jsonl"), "\n".join(lines) + "\n")

    def test_a_second_import_into_a_folder_with_a_book_is_refused(self):
        self.assertEqual(self.run_cli(self.source)[0], 0)
        before = self.contents()
        code, _, err = self.run_cli(self.write("new.txt", NEW_TEXT))
        self.assertEqual(code, 1)
        self.assertIn("--replace", err)
        self.assertEqual(self.contents(), before)

    def test_replace_counts_ids_that_are_gone_and_texts_that_changed_separately(self):
        self.run_cli(self.source)
        self.narrate_all()
        before = self.contents()
        code, out, _ = self.run_cli(self.write("new.txt", NEW_TEXT), "--replace")
        self.assertEqual(code, 0)
        self.assertIn("2 done sentences will be generated again: 1 whose ID is gone, 1 whose text changed", out)
        after = self.contents()
        self.assertNotEqual(after.pop(book.FILE), before.pop(book.FILE))
        self.assertEqual(after, before)

    def test_only_done_sentences_are_counted(self):
        self.run_cli(self.source)
        self.narrate_all()
        os.remove(os.path.join(narration.work_dir(self.book_dir), "c000", "c000.p001.s002.flac"))
        _, again = importer.import_file(self.write("new.txt", NEW_TEXT), self.book_dir, replace=True)
        self.assertEqual(again, (1, 0))

    def test_nothing_is_counted_without_a_narrator(self):
        self.run_cli(self.source)
        _, again = importer.import_file(self.write("new.txt", NEW_TEXT), self.book_dir, replace=True)
        self.assertEqual(again, (0, 0))

    def test_replace_is_refused_while_the_book_is_being_narrated(self):
        self.run_cli(self.source)
        before = self.contents()
        with narration.holding(self.book_dir):
            code, _, err = self.run_cli(self.write("new.txt", NEW_TEXT), "--replace")
        self.assertEqual(code, 1)
        self.assertIn("being narrated", err)
        self.assertEqual(self.contents(), before)

    def test_a_refused_file_creates_no_book_folder(self):
        code, _, _ = self.run_cli(self.write("blank.txt", "\n"), "--title", "T", "--author", "A")
        self.assertEqual(code, 1)
        self.assertFalse(os.path.exists(self.book_dir))
