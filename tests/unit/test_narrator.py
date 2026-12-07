import hashlib
import json
import os
import tempfile
import unittest
from unittest import mock

from booknar import atomic, narrator

REF = "The stars were bright tonight."
CLIP = b"RIFF\x04\x00\x00\x00WAVE"


class NarratorHash(unittest.TestCase):
    def test_the_narrator_hash_covers_the_wav_hash_a_newline_and_the_reference_text(self):
        self.assertEqual(narrator.narrator_hash("0" * 64, REF),
                         "2e95b532d8521f4103529b4d9deee86bd534867a655f1cc5303b20bc7fb53386")

    def test_a_different_reference_text_gives_a_different_narrator_hash(self):
        self.assertNotEqual(narrator.narrator_hash("0" * 64, REF), narrator.narrator_hash("0" * 64, REF + " "))


class ImportVoice(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.book_dir = os.path.join(self.tmp.name, "moby-dick")
        atomic.write_bytes(os.path.join(self.book_dir, "book.json"), b"{}\n")
        self.wav = os.path.join(self.tmp.name, "narrator.wav")
        with open(self.wav, "wb") as f:
            f.write(CLIP)

    def run_import(self, wav=None):
        return narrator.import_voice(self.book_dir, wav or self.wav, ref_text=REF, description="A warm narrator.",
                                     seed=7, model="Qwen3-TTS-12Hz-1.7B-VoiceDesign")

    def test_the_clip_is_copied_and_its_hash_and_fields_are_recorded(self):
        self.run_import()
        folder = os.path.join(self.book_dir, "narrator")
        with open(os.path.join(folder, "narrator.wav"), "rb") as f:
            self.assertEqual(f.read(), CLIP)
        with open(os.path.join(folder, "narrator.json"), encoding="utf-8") as f:
            record = json.load(f)
        wav_sha256 = "1fe5a351bf0314c8a1840b023fd1e4cab3f0f123468940c241bd7bf20e989ab8"
        self.assertEqual(record, {
            "format": "booknar-narrator",
            "version": 1,
            "wav": "narrator.wav",
            "wav_sha256": wav_sha256,
            "ref_text": REF,
            "description": "A warm narrator.",
            "seed": 7,
            "model": "Qwen3-TTS-12Hz-1.7B-VoiceDesign",
            "narrator_hash": narrator.narrator_hash(wav_sha256, REF),
        })
        self.assertEqual(hashlib.sha256(CLIP).hexdigest(), wav_sha256)

    def test_a_failed_json_write_leaves_the_previous_json_and_a_wav_whose_hash_no_longer_matches(self):
        self.run_import()
        folder = os.path.join(self.book_dir, "narrator")
        path = os.path.join(folder, "narrator.json")
        with open(path, "rb") as f:
            before = f.read()
        new_clip = CLIP + b"new"
        other = os.path.join(self.tmp.name, "other.wav")
        with open(other, "wb") as f:
            f.write(new_clip)
        real_replace = os.replace

        def replace(src, dst):
            if dst.endswith("narrator.json"):
                raise OSError("rename refused")
            real_replace(src, dst)

        with mock.patch("booknar.atomic.os.replace", side_effect=replace):
            with self.assertRaises(OSError):
                self.run_import(other)
        with open(path, "rb") as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(sorted(os.listdir(folder)), ["narrator.json", "narrator.wav"])
        with open(os.path.join(folder, "narrator.wav"), "rb") as f:
            self.assertEqual(f.read(), new_clip)
        self.assertNotEqual(json.loads(before)["wav_sha256"], hashlib.sha256(new_clip).hexdigest())

    def test_a_folder_without_book_json_is_refused(self):
        os.remove(os.path.join(self.book_dir, "book.json"))
        with self.assertRaises(narrator.NarratorError):
            self.run_import()
        self.assertFalse(os.path.exists(os.path.join(self.book_dir, "narrator")))

    def test_a_file_that_is_not_a_wav_is_refused(self):
        other = os.path.join(self.tmp.name, "clip.mp3")
        with open(other, "wb") as f:
            f.write(b"ID3\x04" + b"\x00" * 20)
        with self.assertRaises(narrator.NarratorError):
            self.run_import(other)
        self.assertFalse(os.path.exists(os.path.join(self.book_dir, "narrator")))


if __name__ == "__main__":
    unittest.main()
