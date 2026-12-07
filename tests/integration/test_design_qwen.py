"""Designs one narrator candidate with the Qwen3-TTS VoiceDesign model on the GPU."""

import os
import tempfile
import unittest

from booknar import book, design, engine, gpu, guard

SPIKE = r"C:\dev\d47\spikes\2806"
CHAPTERS = os.path.join(SPIKE, "chapters.json")
DESCRIPTION = ("A warm, mature male narrator in his fifties, low to mid pitch, reading an old sea story aloud for "
               "an audiobook, at a measured, steady pace, clear and expressive, never theatrical.")
LINE = "The stars were bright tonight, and the long road home ran on beneath them, quiet and cold."


class QwenDesign(unittest.TestCase):
    def setUp(self):
        if guard.elite_running():
            self.skipTest(f"{guard.ELITE} is running")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.book_dir = os.path.join(self.tmp.name, "moby-dick")
        book.import_chapters_json(CHAPTERS, self.book_dir, title="Moby-Dick; or, The Whale",
                                  author="Herman Melville", source="Project Gutenberg #2701")

    def test_one_candidate_is_a_24_khz_mono_wav_longer_than_a_second_within_the_design_memory_figure(self):
        import soundfile as sf
        reports = []
        made = design.design(self.book_dir, open_designer=lambda: engine.QwenDesigner.load(engine.DESIGN_MODEL),
                             description=DESCRIPTION, ref_text=LINE, language="English", seeds=[7],
                             model=design.model_name(engine.DESIGN_MODEL), elite_running=guard.elite_running,
                             report=lambda kind, text, record: reports.append((kind, record)))
        self.assertEqual(made, 1)
        record = design.read(self.book_dir, 7)
        self.assertEqual(record["model"], engine.DESIGN_MODEL_NAME)
        info = sf.info(design.wav_path(self.book_dir, 7))
        self.assertEqual((info.format, info.samplerate, info.channels), ("WAV", 24000, 1))
        self.assertEqual(info.frames, record["samples"])
        self.assertGreater(info.frames / info.samplerate, 1.0)
        memory = reports[-1][1]
        print(f"\ncandidate 7: {info.frames / info.samplerate:.2f} s; peak allocated {memory['allocated_mb']:,} MB, "
              f"reserved {memory['reserved_mb']:,} MB")
        # gpu.REQUIRED_FREE_MB is the peak allocated plus 1,000 MB for the CUDA context.
        self.assertLessEqual(memory["allocated_mb"] + 1000, gpu.DESIGN_FREE_MB)


if __name__ == "__main__":
    unittest.main()
