import collections
import io
import json
import os
import re
import tempfile
import unittest
import wave
from unittest import mock

from booknar import atomic, book, clips, engine, home, narration, narrator
from booknar.guard import EliteRunning

FRONT = {"index": 0, "title": "Front", "paragraphs": [["Title page words."]]}


def chapter(index, title, sentences_per_paragraph):
    return {"index": index, "title": title,
            "paragraphs": [[f"{title} paragraph {p} sentence {s} has words." for s in range(1, n + 1)]
                           for p, n in enumerate(sentences_per_paragraph, 1)]}


class Killed(BaseException):
    """Stands in for the process being killed."""


class Midway(engine.FakeEngine):
    """Calls `during()` once, at the start of its second batch."""

    def __init__(self, during=None, **kw):
        super().__init__(**kw)
        self.during = during

    def generate(self, texts, seed, voices):
        if self.during and len(self.calls) == 1:
            self.during()
        return super().generate(texts, seed, voices)


class Clock:
    def __init__(self, step=1.0):
        self.t = 0.0
        self.step = step

    def __call__(self):
        self.t += self.step
        return self.t


class Narration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.book_dir = os.path.join(self.tmp.name, "book")
        self.chapters = [FRONT, chapter(1, "One", [3, 2]), chapter(2, "Two", [4])]
        self.write_book()
        self.wav = os.path.join(self.tmp.name, "n.wav")
        self.write_narrator(b"RIFF\x04\x00\x00\x00WAVEfirst", "The reference words.")

    def write_book(self):
        b = book.from_chapters_json({"frontMatter": True, "chapters": self.chapters},
                                    title="T", author="A", source="S", source_sha256="0" * 64)
        atomic.write_json(os.path.join(self.book_dir, book.FILE), b)
        home.ensure(self.book_dir)

    def write_narrator(self, data, ref_text):
        with open(self.wav, "wb") as f:
            f.write(data)
        narrator.import_voice(self.book_dir, self.wav, ref_text=ref_text, description="d", seed=7, model="m")

    def run_narrate(self, during=None, **kw):
        self.engine = Midway(during, sample_rate=8000)
        self.opened = 0
        self.out = io.StringIO()

        def open_engine():
            self.opened += 1
            return self.engine

        kw.setdefault("elite_running", lambda: False)
        made = narration.narrate(self.book_dir, open_engine=open_engine, writer=clips.WavWriter(),
                                 out=self.out, clock=Clock(), wallclock=lambda: 1_800_000_000.0, **kw)
        return made

    def generated(self):
        return [t for texts, _ in self.engine.calls for t in texts]

    def done_ids(self, cid):
        return sorted(narration.read_done(os.path.join(narration.work_dir(self.book_dir), cid, "done.jsonl")))

    def sentence_ids(self, cid):
        n = int(cid[1:])
        return [s["id"] for p in narration.load_book(self.book_dir)["chapters"][n]["paragraphs"]
                for s in p["sentences"]]

    def test_a_run_writes_a_clip_and_a_done_line_for_every_sentence_but_front_matter(self):
        made = self.run_narrate(batch=2)
        self.assertEqual(made, 9)
        self.assertEqual(self.done_ids("c001"), self.sentence_ids("c001"))
        self.assertEqual(self.done_ids("c002"), self.sentence_ids("c002"))
        self.assertFalse(os.path.exists(os.path.join(narration.work_dir(self.book_dir), "c000")))
        done = narration.read_done(os.path.join(narration.work_dir(self.book_dir), "c001", "done.jsonl"))
        record = done["c001.p001.s002"]
        self.assertEqual(set(record), {"id", "text_sha", "narrator_sha", "samples", "sample_rate", "seed",
                                       "batch", "made_at"})
        with wave.open(os.path.join(narration.work_dir(self.book_dir), "c001", "c001.p001.s002.wav")) as w:
            self.assertEqual((w.getnframes(), w.getframerate(), w.getnchannels()),
                             (record["samples"], 8000, 1))
        self.assertEqual(record["samples"], round(7 * 0.01 * 8000))

    def test_batches_stay_in_one_chapter_and_are_seeded_by_the_book_order_index_of_their_first_sentence(self):
        self.run_narrate(batch=2)
        # Book order: c000.s001 is 0, c001 holds 1..5, c002 holds 6..9.
        self.assertEqual([(len(texts), seed) for texts, seed in self.engine.calls],
                         [(2, 1235), (2, 1237), (1, 1239), (2, 1240), (2, 1242)])

    def test_front_matter_is_narrated_when_named(self):
        self.run_narrate(numbers={0, 2}, batch=8)
        self.assertEqual(self.generated()[0], "Title page words.")
        self.assertEqual(self.done_ids("c000"), ["c000.p001.s001"])
        self.assertEqual(self.done_ids("c001"), [])

    def test_a_run_stopped_after_k_batches_keeps_them_and_the_rerun_makes_only_the_rest(self):
        checks = iter([False, False, False, True])  # before load, batch 1, batch 2, batch 3
        with self.assertRaises(EliteRunning):
            self.run_narrate(batch=2, elite_running=lambda: next(checks))
        first = self.generated()
        self.assertEqual(len(first), 4)
        self.assertEqual(self.done_ids("c001"), self.sentence_ids("c001")[:4])
        self.assertEqual(self.done_ids("c002"), [])

        self.run_narrate(batch=2)
        texts = [s for c in self.chapters[1:] for p in c["paragraphs"] for s in p]
        self.assertEqual(self.generated(), texts[4:])
        self.assertEqual(self.run_narrate(batch=2), 0)
        self.assertEqual(self.opened, 0)

    def test_a_pause_keeps_the_finished_batches_and_the_rerun_makes_only_the_rest(self):
        checks = iter([False, False, False, True])  # before load, batch 1, batch 2, batch 3
        with self.assertRaises(narration.Paused):
            self.run_narrate(batch=2, pause_requested=lambda: next(checks))
        self.assertEqual(len(self.generated()), 4)
        self.assertEqual(self.done_ids("c001"), self.sentence_ids("c001")[:4])

        self.run_narrate(batch=2)
        texts = [s for c in self.chapters[1:] for p in c["paragraphs"] for s in p]
        self.assertEqual(self.generated(), texts[4:])

    def test_a_pause_asked_before_the_model_loads_loads_no_model(self):
        with self.assertRaises(narration.Paused):
            self.run_narrate(batch=2, pause_requested=lambda: True)
        self.assertEqual((self.opened, self.generated()), (0, []))

    def test_a_kill_between_a_clip_rename_and_its_done_line_leaves_only_finished_sentences(self):
        real_append = narration.JsonLines.append
        calls = []

        def append(log, record):
            if log.path.endswith("done.jsonl"):
                calls.append(record["id"])
                if len(calls) == 3:
                    raise Killed()
            real_append(log, record)

        with mock.patch.object(narration.JsonLines, "append", append), self.assertRaises(Killed):
            self.run_narrate(batch=2)
        ids = self.sentence_ids("c001")
        self.assertTrue(os.path.isfile(os.path.join(narration.work_dir(self.book_dir), "c001", ids[2] + ".wav")))
        self.assertEqual(self.done_ids("c001"), ids[:2])

        self.run_narrate(batch=2)
        texts = [s for c in self.chapters[1:] for p in c["paragraphs"] for s in p]
        self.assertEqual(self.generated(), texts[2:])
        self.assertEqual(self.done_ids("c001"), ids)

    def test_a_torn_last_done_line_regenerates_only_its_sentence(self):
        self.run_narrate(numbers={1}, batch=8)
        path = os.path.join(narration.work_dir(self.book_dir), "c001", "done.jsonl")
        with open(path, "rb") as f:
            lines = f.read().split(b"\n")[:-1]
        torn = lines[-1][:20]
        with open(path, "wb") as f:
            f.write(b"\n".join(lines[:-1]) + b"\n" + torn)

        self.run_narrate(numbers={1}, batch=8)
        self.assertEqual(self.generated(), [self.chapters[1]["paragraphs"][1][1]])
        with open(path, "rb") as f:
            after = f.read().split(b"\n")
        self.assertEqual(after[-3:], [torn, after[-2], b""])
        self.assertEqual(json.loads(after[-2])["id"], "c001.p002.s002")
        self.assertEqual(self.run_narrate(numbers={1}, batch=8), 0)

    def test_a_whole_last_done_line_without_its_newline_stays_done(self):
        self.run_narrate(numbers={1}, batch=8)
        path = os.path.join(narration.work_dir(self.book_dir), "c001", "done.jsonl")
        with open(path, "rb") as f:
            data = f.read()
        with open(path, "wb") as f:
            f.write(data[:-1])
        os.remove(os.path.join(narration.work_dir(self.book_dir), "c001", "c001.p001.s001.wav"))

        self.run_narrate(numbers={1}, batch=8)
        self.assertEqual(self.generated(), [self.chapters[1]["paragraphs"][0][0]])
        self.assertEqual(self.run_narrate(numbers={1}, batch=8), 0)
        self.assertEqual(self.done_ids("c001"), self.sentence_ids("c001"))

    def test_changing_one_sentence_regenerates_that_sentence_only(self):
        self.run_narrate(batch=8)
        self.chapters[2]["paragraphs"][0][2] = "A changed sentence."
        self.write_book()
        self.run_narrate(batch=8)
        self.assertEqual(self.generated(), ["A changed sentence."])

    def test_changing_the_narrator_regenerates_every_sentence(self):
        self.run_narrate(batch=8)
        self.write_narrator(b"RIFF\x04\x00\x00\x00WAVEsecond", "The reference words.")
        self.assertEqual(self.run_narrate(batch=8), 9)

    def test_a_clip_with_no_done_line_is_pending(self):
        self.run_narrate(numbers={2}, batch=8)
        os.remove(os.path.join(narration.work_dir(self.book_dir), "c002", "done.jsonl"))
        self.assertEqual(self.run_narrate(numbers={2}, batch=8), 4)

    def test_a_done_line_with_no_clip_is_pending(self):
        self.run_narrate(numbers={2}, batch=8)
        os.remove(os.path.join(narration.work_dir(self.book_dir), "c002", "c002.p001.s004.wav"))
        self.assertEqual(self.run_narrate(numbers={2}, batch=8), 1)

    def test_with_nothing_pending_no_engine_is_opened(self):
        self.run_narrate(batch=8)
        self.assertEqual(self.run_narrate(batch=8, elite_running=lambda: True), 0)
        self.assertEqual(self.opened, 0)

    def test_elite_running_before_the_load_opens_no_engine_and_writes_nothing(self):
        with self.assertRaises(EliteRunning):
            self.run_narrate(batch=8, elite_running=lambda: True)
        self.assertEqual(self.opened, 0)
        self.assertEqual(os.listdir(home.folder(self.book_dir)), [narration.LOCK])
        self.assertFalse(os.path.exists(narration.runs_dir(self.book_dir)))

    def test_a_limit_caps_the_sentences_generated(self):
        self.assertEqual(self.run_narrate(batch=2, limit=3), 3)
        self.assertEqual(self.done_ids("c001"), self.sentence_ids("c001")[:3])

    def test_a_narrator_clip_that_does_not_match_its_hash_is_refused(self):
        with open(os.path.join(self.book_dir, "narrator", "narrator.wav"), "ab") as f:
            f.write(b"x")
        with self.assertRaisesRegex(narration.NarrationError, "does not match"):
            self.run_narrate(batch=8)

    def test_each_batch_prints_a_progress_line_and_appends_a_runs_line(self):
        self.run_narrate(numbers={1}, batch=2)
        lines = self.out.getvalue().splitlines()
        self.assertEqual(lines[0], "0/5 sentences done; 5 to narrate, 35 words")
        self.assertRegex(lines[1], r"^c001 One  chapter 2/5  run 2/5  [0-9.]+x real time  "
                                   r"[0-9.]+ words/s  ETA \d\d:\d\d$")
        runs = os.listdir(narration.runs_dir(self.book_dir))
        self.assertEqual(runs, ["20270115T080000Z.jsonl"])
        with open(os.path.join(narration.runs_dir(self.book_dir), runs[0]), encoding="utf-8") as f:
            records = [json.loads(line) for line in f]
        self.assertEqual([r["run_done"] for r in records], [2, 4, 5])
        self.assertEqual(records[-1]["remaining_words"], 0)
        self.assertEqual(records[0]["words_per_second"], round(14 / 3, 2))  # the fake clock ticks once a call

    def test_the_engines_memory_figures_are_recorded_in_each_runs_line(self):
        figures = iter([{"allocated_mb": 5360, "reserved_mb": 6100, "gpu_used_mb": 9000},
                        {"allocated_mb": 5400, "reserved_mb": 6100, "gpu_used_mb": 9010}, {}])
        with mock.patch.object(engine.FakeEngine, "memory", lambda self: next(figures)):
            self.run_narrate(numbers={1}, batch=2)
        runs = narration.runs_dir(self.book_dir)
        with open(os.path.join(runs, os.listdir(runs)[0]), encoding="utf-8") as f:
            records = [json.loads(line) for line in f]
        self.assertEqual([r.get("allocated_mb") for r in records], [5360, 5400, None])
        self.assertEqual(records[0]["reserved_mb"], 6100)
        self.assertEqual(records[1]["gpu_used_mb"], 9010)

    def narrate_inside(self, book_dir):
        """Narrates `book_dir` from inside a running `narrate`: `(made or the Held raised, engines opened)`."""
        opened = []

        def open_engine():
            opened.append(1)
            return engine.FakeEngine(sample_rate=8000)

        try:
            made = narration.narrate(book_dir, open_engine=open_engine, writer=clips.WavWriter(),
                                     elite_running=lambda: False, out=io.StringIO())
        except narration.Held as e:
            return e, opened
        return made, opened

    def done_lines(self, cid):
        with open(os.path.join(narration.work_dir(self.book_dir), cid, "done.jsonl"), encoding="utf-8") as f:
            return collections.Counter(json.loads(line)["id"] for line in f if line.strip())

    def test_a_second_narrate_of_a_book_being_narrated_is_refused_naming_the_holder_and_opens_no_engine(self):
        seen = []
        self.assertEqual(self.run_narrate(batch=2, during=lambda: seen.append(self.narrate_inside(self.book_dir))), 9)
        [(refusal, opened)] = seen
        self.assertIsInstance(refusal, narration.Held)
        self.assertRegex(str(refusal), rf"^{re.escape(self.book_dir)} is being narrated by process {os.getpid()}, "
                                       r"since (\w\w\w )?\d\d:\d\d; nothing started$")
        self.assertEqual(opened, [])
        for cid in ("c001", "c002"):
            self.assertEqual(self.done_lines(cid), collections.Counter(self.sentence_ids(cid)))

    def test_a_narrate_that_paused_met_elite_or_was_killed_leaves_the_book_free_for_the_next(self):
        def kill():
            raise Killed()

        for raised, kw in ((narration.Paused, {"pause_requested": lambda: True}),
                           (EliteRunning, {"elite_running": lambda: True}),
                           (Killed, {"during": kill})):
            with self.subTest(raised.__name__):
                with self.assertRaises(raised):
                    self.run_narrate(batch=2, **kw)
                self.assertIsNone(narration.holder(self.book_dir))
                self.assertEqual(self.run_narrate(batch=2, limit=1), 1)

    def test_two_books_are_narrated_at_once(self):
        other = os.path.join(self.tmp.name, "other")
        b = book.from_chapters_json({"frontMatter": True, "chapters": self.chapters},
                                    title="T", author="A", source="S", source_sha256="0" * 64)
        atomic.write_json(os.path.join(other, book.FILE), b)
        home.ensure(other)
        narrator.import_voice(other, self.wav, ref_text="The reference words.", description="d", seed=7, model="m")
        seen = []
        self.assertEqual(self.run_narrate(batch=2, during=lambda: seen.append(self.narrate_inside(other))), 9)
        self.assertEqual(seen, [(9, [1])])

    def test_holder_names_the_process_only_while_the_book_is_held_and_creates_nothing(self):
        self.assertIsNone(narration.holder(self.book_dir))
        self.assertFalse(os.path.exists(narration.work_dir(self.book_dir)))
        seen = []
        self.run_narrate(batch=2, during=lambda: seen.append(narration.holder(self.book_dir)))
        self.assertIn(f"by process {os.getpid()}, since ", seen[0])
        self.assertIsNone(narration.holder(self.book_dir))

    def with_chapter_one(self, paragraphs):
        self.chapters = [FRONT, {"index": 1, "title": "One", "paragraphs": paragraphs}]
        self.write_book()

    def test_a_wordless_sentence_is_not_sent_to_the_model_and_its_clip_is_a_short_silence(self):
        self.with_chapter_one([["Before the line."], ["————————"], ["After the line.", "* * *", "Last words."]])
        self.assertEqual(self.run_narrate(batch=8), 5)
        self.assertEqual(self.engine.calls, [(["Before the line.", "After the line.", "Last words."], 1235)])
        done = narration.read_done(os.path.join(narration.work_dir(self.book_dir), "c001", "done.jsonl"))
        self.assertEqual(sorted(done), self.sentence_ids("c001"))
        for sid in ("c001.p002.s001", "c001.p003.s002"):
            self.assertEqual((done[sid]["silent"], done[sid]["samples"], done[sid]["sample_rate"], done[sid]["batch"]),
                             (True, round(narration.WORDLESS_S * 8000), 8000, 0))
            with wave.open(os.path.join(narration.work_dir(self.book_dir), "c001", f"{sid}.wav")) as w:
                self.assertEqual((w.getnframes(), w.getframerate()), (round(narration.WORDLESS_S * 8000), 8000))
        self.assertNotIn("silent", done["c001.p003.s001"])
        self.assertEqual(done["c001.p003.s001"]["samples"], round(3 * 0.01 * 8000))

    def test_a_batch_of_only_wordless_sentences_calls_no_model_once_a_clip_gives_the_rate(self):
        self.with_chapter_one([["Before the line."], ["————————"], ["After the line."]])
        self.assertEqual(self.run_narrate(batch=1), 3)
        self.assertEqual(self.generated(), ["Before the line.", "After the line."])
        self.assertEqual(self.done_ids("c001"), self.sentence_ids("c001"))

    def test_a_wordless_batch_stays_pending_until_a_clip_gives_the_rate_and_the_rerun_makes_it(self):
        self.with_chapter_one([["————————"], ["After the line."]])
        self.assertEqual(self.run_narrate(batch=1), 1)
        self.assertEqual(self.done_ids("c001"), ["c001.p002.s001"])
        self.assertEqual(self.run_narrate(batch=1), 1)
        self.assertEqual(self.engine.calls, [])
        self.assertEqual(self.done_ids("c001"), self.sentence_ids("c001"))


class Chapters(unittest.TestCase):
    def test_numbers_and_ranges_are_parsed(self):
        self.assertEqual(narration.parse_chapters("19"), {19})
        self.assertEqual(narration.parse_chapters("1,3-5"), {1, 3, 4, 5})

    def test_a_bad_chapter_spec_is_refused(self):
        for spec in ("x", "5-3", "1,,2"):
            with self.assertRaises(narration.NarrationError):
                narration.parse_chapters(spec)


class Fallback(unittest.TestCase):
    def test_out_of_memory_falls_back_to_one_sentence_at_a_time(self):
        class OutOfMemory(Exception):
            pass

        calls, recovered = [], []

        def call(texts):
            calls.append(list(texts))
            if len(texts) > 1:
                raise OutOfMemory()
            return [t.upper() for t in texts]

        result = engine.in_batch_or_singly(["a", "b", "c"], call, OutOfMemory, lambda: recovered.append(1))
        self.assertEqual(result, (["A", "B", "C"], 1))
        self.assertEqual(calls, [["a", "b", "c"], ["a"], ["b"], ["c"]])
        self.assertEqual(recovered, [1])

    def test_a_batch_that_fits_is_one_call(self):
        result = engine.in_batch_or_singly(["a", "b"], lambda t: list(t), MemoryError, lambda: None)
        self.assertEqual(result, (["a", "b"], 2))


class Clips(unittest.TestCase):
    def test_a_wav_clip_is_peak_limited_to_0_99(self):
        f = io.BytesIO()
        clips.WavWriter().write(f, [0.0, 2.0, -1.0], 8000)
        f.seek(0)
        with wave.open(f) as w:
            frames = w.readframes(w.getnframes())
        samples = [int.from_bytes(frames[i:i + 2], "little", signed=True) for i in range(0, len(frames), 2)]
        self.assertEqual(samples, [0, round(0.99 * 32767), round(-0.495 * 32767)])

    def test_a_quiet_wav_clip_is_not_scaled(self):
        f = io.BytesIO()
        clips.WavWriter().write(f, [0.5], 8000)
        f.seek(0)
        with wave.open(f) as w:
            self.assertEqual(int.from_bytes(w.readframes(1), "little", signed=True), round(0.5 * 32767))


if __name__ == "__main__":
    unittest.main()
