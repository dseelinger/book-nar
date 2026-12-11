import array
import os
import unittest

from booknar import engine, narration
from tests.unit.test_encode import RATE, Book, FlacNamedWav

SID = "c001.p001.s002"


class OutOfMemory(Exception):
    pass


class Cuda:
    def reset_peak_memory_stats(self):
        pass

    def empty_cache(self):
        pass


class Torch:
    OutOfMemoryError = OutOfMemory
    cuda = Cuda()

    def manual_seed(self, seed):
        pass


class Model:
    """Records each call as `(texts, max_new_tokens)`. A call for more than `fits` texts is out of memory."""

    def __init__(self, fits=8):
        self.fits = fits
        self.calls = []

    def generate_voice_clone(self, text, language, voice_clone_prompt, max_new_tokens):
        self.calls.append((list(text), max_new_tokens))
        if len(text) > self.fits:
            raise OutOfMemory()
        return [[0.0]] * len(text), 24000


class ModelCallLimit(unittest.TestCase):
    texts = ["one two", " ".join(["word"] * 26), "one"]

    def generate(self, fits=8):
        model = Model(fits)
        qwen = engine.QwenEngine(model, Torch())
        qwen._prompts = {"a": "prompt a"}
        g = qwen.generate(self.texts, 7, [engine.Voice("a", "a.wav", "A.")] * len(self.texts))
        return model.calls, g

    def test_a_batch_is_limited_by_its_longest_text(self):
        calls, g = self.generate()
        self.assertEqual(calls, [(self.texts, 525)])
        self.assertEqual(g.frames, [525, 525, 525])

    def test_each_text_retried_after_running_out_of_memory_is_limited_by_its_own_words(self):
        calls, g = self.generate(fits=1)
        self.assertEqual([limit for _, limit in calls], [525, 75, 525, 57])
        self.assertEqual(g.frames, [75, 525, 57])


class Runaway(engine.FakeEngine):
    """The clip of `text` is `short` samples under the limit of its call."""

    def __init__(self, text, short=0, **kw):
        super().__init__(**kw)
        self.text = text
        self.short = short

    def generate(self, texts, seed, voices):
        g = super().generate(texts, seed, voices)
        clips = [array.array("f", bytes(4 * (round(frames * self.sample_rate / 12.5) - self.short)))
                 if text == self.text else clip for text, clip, frames in zip(texts, g.clips, g.frames)]
        return g._replace(clips=clips)


class CappedClip(Book):
    def narrate(self, short=None):
        """Narrates chapter 1. With `short`, the clip of `SID` is that many samples under the limit."""
        text = None if short is None else self.sentence()["text"]
        self.engine = Runaway(text, short or 0, sample_rate=RATE)
        self.reports = []
        ticks = iter(range(1_800_000_000, 1_900_000_000))
        return narration.narrate(self.book_dir, numbers={1}, open_engine=lambda: self.engine, writer=FlacNamedWav(),
                                 elite_running=lambda: False, wallclock=lambda: next(ticks),
                                 report=lambda *a: self.reports.append(a))

    def sentence(self):
        return next(s for p in self.chapter("c001")["paragraphs"] for s in p["sentences"] if s["id"] == SID)

    def lines(self, name):
        return [r for r in narration.read_lines(self.path("work", "c001", name)) if r["id"] == SID]

    def capped(self):
        return [text for kind, text, _ in self.reports if kind == "capped"]

    def limit_s(self):
        """The limit of the one batch that holds every sentence of the chapter."""
        texts = [s["text"] for p in self.chapter("c001")["paragraphs"] for s in p["sentences"]]
        return engine.max_frames(texts) / engine.FRAME_RATE

    def test_a_clip_at_the_limit_is_recorded_and_flagged_and_the_batch_goes_on(self):
        made = self.narrate(short=0)
        self.assertEqual(made, 5)
        (done,), (redo,) = self.lines("done.jsonl"), self.lines("redo.jsonl")
        self.assertTrue(narration.outstanding(done, redo))
        self.assertEqual(self.capped(), [f"{SID}: reached the {self.limit_s():g} s limit; flagged"])
        self.assertTrue(os.path.isfile(self.path("work", "c001", f"{SID}.flac")))
        recorded = narration.read_done(self.path("work", "c001", "done.jsonl"))
        self.assertEqual(len(recorded), 5)
        self.assertEqual(len(narration.read_lines(self.path("work", "c001", "redo.jsonl"))), 1)

    def test_a_chapter_with_a_capped_clip_is_not_reported_as_finished(self):
        self.narrate(short=0)
        batch = [record for kind, _, record in self.reports if kind == "batch"][-1]
        self.assertEqual((batch["chapter_done"], batch["chapter_total"]), (4, 5))
        self.assertEqual(batch["run_done"], 4)

    def test_the_next_run_makes_a_capped_clip_again_alone_with_another_seed(self):
        self.narrate(short=0)
        first = self.lines("done.jsonl")[0]["seed"]
        self.assertEqual(self.narrate(), 1)
        self.assertEqual(self.engine.calls, [([self.sentence()["text"]], first + 1)])
        self.assertEqual(self.capped(), [])
        self.assertEqual(self.narrate(), 0)

    def test_a_clip_capped_again_is_flagged_again(self):
        self.narrate(short=0)
        self.narrate(short=0)
        done, redo = self.lines("done.jsonl")[-1], self.lines("redo.jsonl")[-1]
        self.assertTrue(narration.outstanding(done, redo))
        self.assertEqual(self.narrate(), 1)

    def test_a_clip_within_one_codec_frame_of_the_limit_is_flagged(self):
        self.narrate(short=round(RATE / engine.FRAME_RATE))
        self.assertEqual(len(self.lines("redo.jsonl")), 1)

    def test_a_clip_more_than_one_codec_frame_under_the_limit_is_not_flagged(self):
        self.narrate(short=round(RATE / engine.FRAME_RATE) + 1)
        self.assertEqual(self.lines("redo.jsonl"), [])
        self.assertEqual(self.capped(), [])


if __name__ == "__main__":
    unittest.main()
