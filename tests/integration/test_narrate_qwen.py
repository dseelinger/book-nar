"""Narrates three sentences of the spike's Moby-Dick chapter 19 with Qwen on the GPU."""

import os
import tempfile
import unittest

from booknar import book, clips, engine, guard, narration, narrator

SPIKE = r"C:\dev\d47\spikes\2806"
CHAPTERS = os.path.join(SPIKE, "chapters.json")
WAV = os.path.join(SPIKE, "out", "narrator.wav")
REF = "The stars were bright tonight, and the long road home ran on beneath them, quiet and cold."


class QwenNarration(unittest.TestCase):
    def setUp(self):
        if guard.elite_running():
            self.skipTest(f"{guard.ELITE} is running")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.book_dir = os.path.join(self.tmp.name, "moby-dick")
        book.import_chapters_json(CHAPTERS, self.book_dir, title="Moby-Dick; or, The Whale",
                                  author="Herman Melville", source="Project Gutenberg #2701")
        narrator.import_voice(self.book_dir, WAV, ref_text=REF, seed=7, model="Qwen3-TTS-12Hz-1.7B-VoiceDesign",
                              description="A warm, mature male narrator in his fifties.")

    def test_three_sentences_of_c019_at_batch_2_are_24_khz_mono_flac_of_the_recorded_length(self):
        import soundfile as sf
        made = narration.narrate(
            self.book_dir, numbers={19}, batch=2, limit=3, writer=clips.FlacWriter(),
            elite_running=guard.elite_running,
            open_engine=lambda wav, ref_text: engine.QwenEngine.load(wav, ref_text, model_path=engine.BASE_MODEL))
        self.assertEqual(made, 3)
        folder = os.path.join(self.book_dir, "work", "c019")
        done = narration.read_done(os.path.join(folder, "done.jsonl"))
        self.assertEqual(sorted(done), ["c019.p001.s001", "c019.p002.s001", "c019.p002.s002"])
        for sid, record in done.items():
            info = sf.info(os.path.join(folder, sid + ".flac"))
            self.assertEqual((info.format, info.samplerate, info.channels), ("FLAC", 24000, 1))
            self.assertEqual(info.frames, record["samples"])
            self.assertEqual(record["sample_rate"], 24000)
            self.assertGreater(record["samples"], 24000)
        # c019.p001.s001 is the book's sentence 1603.
        self.assertEqual([done[s]["seed"] for s in sorted(done)], [1234 + 1603, 1234 + 1603, 1234 + 1605])
        self.assertEqual([done[s]["batch"] for s in sorted(done)], [2, 2, 1])


if __name__ == "__main__":
    unittest.main()
