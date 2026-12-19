"""Encodes fake-engine FLAC clips with the real ffmpeg and checks the decoded length against the manifest."""

import os
import subprocess
import tempfile
import unittest

from booknar import atomic, book, clips, encode, engine, export, home, manifest, narration, narrator

RATE = 24000


class FfmpegEncode(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.book_dir = os.path.join(self.tmp.name, "O'Brien book")
        chapters = [{"index": 0, "title": "One",
                     "paragraphs": [["First sentence of the chapter.", "A second, longer sentence follows it here."],
                                    ["A new paragraph."]]}]
        b = book.from_chapters_json({"frontMatter": False, "chapters": chapters}, title="T", author="A",
                                    source="S", source_sha256="0" * 64)
        atomic.write_json(os.path.join(self.book_dir, book.FILE), b)
        home.ensure(self.book_dir)
        wav = os.path.join(self.tmp.name, "n.wav")
        with open(wav, "wb") as f:
            f.write(b"RIFF\x04\x00\x00\x00WAVE")
        narrator.import_voice(self.book_dir, wav, ref_text="Hi.", description="d", seed=1, model="m")
        narration.narrate(self.book_dir, writer=clips.FlacWriter(), elite_running=lambda: False,
                          open_engine=lambda: engine.FakeEngine(sample_rate=RATE, seconds_per_word=0.2),
                          report=lambda *a: None)

    def test_a_chapter_decodes_to_its_clips_plus_gaps_and_the_manifest_ends_there(self):
        [(chapter, lay)] = encode.update(self.book_dir)
        path = os.path.join(self.book_dir, "audio", "000.opus")
        code, size, err = encode.run_ffmpeg(["-i", path, "-f", "s16le", "-ac", "1", "-ar", str(RATE), "pipe:1"])
        self.assertEqual(code, 0, err)
        decoded_s = size / 2 / RATE
        clip_samples = round(0.2 * RATE) * (5 + 7 + 3)
        self.assertEqual(lay["samples"], clip_samples + round(0.3 * RATE) + round(0.8 * RATE))
        self.assertAlmostEqual(decoded_s, lay["samples"] / RATE, delta=0.1)
        m = manifest.write(self.book_dir, model="Base")
        self.assertTrue(m["chapters"][0]["complete"])
        self.assertAlmostEqual(m["chapters"][0]["paragraphs"][-1]["sentences"][-1]["end_s"], decoded_s, delta=0.1)
        self.assertEqual(encode.update(self.book_dir), [])

    def test_a_chapter_exports_as_an_mp3_that_decodes_to_its_duration_with_id3v2_3_tags(self):
        encode.update(self.book_dir)
        m = manifest.write(self.book_dir, model="Base")
        written, skipped = export.export(self.book_dir)
        self.assertEqual((written, skipped), ([os.path.join(self.book_dir, "mp3", "000.mp3")], 0))
        with open(written[0], "rb") as f:
            data = f.read()
        self.assertEqual(data[:4], b"ID3\x03")
        for text in (b"One", b"T", b"A", b"1/1"):
            self.assertIn(text, data[:200])
        code, size, err = encode.run_ffmpeg(["-i", written[0], "-f", "s16le", "-ac", "1", "-ar", "24000", "pipe:1"])
        self.assertEqual(code, 0, err)
        self.assertAlmostEqual(size / 2 / 24000, m["chapters"][0]["duration_s"], delta=0.1)
        code, _, err = encode.run_ffmpeg(["-i", written[0], "-f", "null", "-"])
        self.assertEqual(code, 0, err)


class FfmpegWholeBook(unittest.TestCase):
    def test_a_book_of_two_chapters_exports_as_one_mp3_with_chapter_titles_and_starts(self):
        with tempfile.TemporaryDirectory() as tmp:
            book_dir = os.path.join(tmp, "two chapters")
            chapters = [{"index": 0, "title": "A=B; C#D", "paragraphs": [["First sentence of the chapter."]]},
                        {"index": 1, "title": "Two", "paragraphs": [["Second chapter, one sentence."]]}]
            b = book.from_chapters_json({"frontMatter": False, "chapters": chapters}, title="T", author="A",
                                        source="S", source_sha256="0" * 64)
            atomic.write_json(os.path.join(book_dir, book.FILE), b)
            home.ensure(book_dir)
            wav = os.path.join(tmp, "n.wav")
            with open(wav, "wb") as f:
                f.write(b"RIFF\x04\x00\x00\x00WAVE")
            narrator.import_voice(book_dir, wav, ref_text="Hi.", description="d", seed=1, model="m")
            narration.narrate(book_dir, writer=clips.FlacWriter(), elite_running=lambda: False,
                              open_engine=lambda: engine.FakeEngine(sample_rate=RATE, seconds_per_word=0.2),
                              report=lambda *a: None)
            encode.update(book_dir)
            m = manifest.write(book_dir, model="Base")
            durations = [c["duration_s"] for c in m["chapters"]]
            path = export.export_whole(book_dir)
            self.assertEqual(path, os.path.join(book_dir, "mp3", "two chapters.mp3"))
            code, size, err = encode.run_ffmpeg(["-i", path, "-f", "s16le", "-ac", "1", "-ar", "24000", "pipe:1"])
            self.assertEqual(code, 0, err)
            self.assertAlmostEqual(size / 2 / 24000, sum(durations) + export.GAP_S, delta=0.1)
            out = subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-i", path, "-f", "ffmetadata", "-"],
                                 capture_output=True, check=True).stdout.decode("utf-8")
            starts = [int(line[6:]) for line in out.splitlines() if line.startswith("START=")]
            after = out[out.index("[CHAPTER]"):].splitlines()
            titles = [line[6:] for line in after if line.startswith("title=")]
            self.assertEqual(len(starts), 2)
            self.assertEqual(starts[0], 0)
            self.assertAlmostEqual(starts[1] / 1000, durations[0] + export.GAP_S, delta=0.1)
            self.assertEqual(titles, ["A\\=B\\; C\\#D", "Two"])


if __name__ == "__main__":
    unittest.main()
