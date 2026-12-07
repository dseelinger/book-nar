"""Imports the d47 spike's Moby-Dick and narrator, read-only, into a temporary folder."""

import hashlib
import os
import tempfile
import unittest

from booknar import book, narrator

SPIKE = r"C:\dev\d47\spikes\2806"
CHAPTERS = os.path.join(SPIKE, "chapters.json")
WAV = os.path.join(SPIKE, "out", "narrator.wav")
REF = "The stars were bright tonight, and the long road home ran on beneath them, quiet and cold."


class SpikeImport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.book_dir = os.path.join(self.tmp.name, "moby-dick")

    def run_import(self):
        b = book.import_chapters_json(CHAPTERS, self.book_dir, title="Moby-Dick; or, The Whale",
                                      author="Herman Melville", source="Project Gutenberg #2701")
        with open(os.path.join(self.book_dir, "book.json"), "rb") as f:
            return b, f.read()

    def test_moby_dick_has_136_chapters_and_chapter_19_has_its_counts(self):
        b, _ = self.run_import()
        chapters = b["chapters"]
        self.assertEqual(len(chapters), 136)
        self.assertTrue(chapters[0]["front_matter"])
        self.assertFalse(any(c["front_matter"] for c in chapters[1:]))
        c19 = chapters[19]
        self.assertEqual((c19["id"], c19["title"]), ("c019", "CHAPTER XIX. THE PROPHET."))
        self.assertEqual(len(c19["paragraphs"]), 35)
        self.assertEqual(sum(len(p["sentences"]) for p in c19["paragraphs"]), 71)
        self.assertEqual(c19["words"], 1196)
        self.assertEqual(c19["paragraphs"][0]["sentences"][0]["id"], "c019.p001.s001")
        sentences = [s for c in chapters for p in c["paragraphs"] for s in p["sentences"]]
        self.assertEqual((len(sentences), sum(c["words"] for c in chapters)), (8781, 212050))

    def test_importing_twice_writes_identical_bytes(self):
        _, first = self.run_import()
        _, second = self.run_import()
        self.assertEqual(first, second)
        self.assertIn("THE CHASE—FIRST DAY".encode("utf-8"), first)

    def test_the_spike_narrator_records_the_exact_reference_text_and_wav_hash(self):
        self.run_import()
        record = narrator.import_voice(
            self.book_dir, WAV, ref_text=REF, seed=7, model="Qwen3-TTS-12Hz-1.7B-VoiceDesign",
            description="A warm, mature male narrator in his fifties.")
        with open(WAV, "rb") as f:
            wav_sha256 = hashlib.sha256(f.read()).hexdigest()
        self.assertEqual(record["ref_text"], REF)
        self.assertEqual(record["wav_sha256"], wav_sha256)
        with open(os.path.join(self.book_dir, "narrator", "narrator.wav"), "rb") as f:
            self.assertEqual(hashlib.sha256(f.read()).hexdigest(), wav_sha256)


if __name__ == "__main__":
    unittest.main()
