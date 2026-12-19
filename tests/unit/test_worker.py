import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

from booknar import atomic, book, clips, engine, guard, home, narration, narrator, worker


class Worker(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.book_dir = os.path.join(self.tmp.name, "book")
        paragraphs = [[f"Sentence {i} has a few words." for i in range(1, 6)]]
        b = book.from_chapters_json({"frontMatter": False, "chapters": [{"index": 0, "title": "One",
                                                                         "paragraphs": paragraphs}]},
                                    title="T", author="A", source="S", source_sha256="0" * 64)
        atomic.write_json(os.path.join(self.book_dir, book.FILE), b)
        home.ensure(self.book_dir)
        wav = os.path.join(self.tmp.name, "n.wav")
        with open(wav, "wb") as f:
            f.write(b"RIFF\x04\x00\x00\x00WAVE")
        narrator.import_voice(self.book_dir, wav, ref_text="Hi.", description="d", seed=7, model="m")

    def run_worker(self, elite_checks, extra=(), fake=None, watched=None):
        checks = iter(elite_checks)

        def running(programs):
            if watched is not None:
                watched.append(programs)
            return [guard.ELITE] if next(checks) else []

        out, err = io.StringIO(), io.StringIO()
        fake = fake or engine.FakeEngine()
        with mock.patch("booknar.guard.running", running), \
                mock.patch.object(engine.QwenEngine, "load", lambda model_path: fake), \
                mock.patch.object(clips, "FlacWriter", clips.WavWriter), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = worker.main(["--state", home.state(), "--book", self.book_dir, "--batch", "2", "--model", "m", *extra])
        return code, [json.loads(line) for line in out.getvalue().splitlines()], err.getvalue()

    def test_a_pause_file_made_during_a_batch_ends_the_worker_with_code_4_after_that_batch(self):
        pause_file = os.path.join(self.tmp.name, "pause")

        class PausingEngine(engine.FakeEngine):
            def generate(self, texts, seed, voices):
                if not self.calls:
                    open(pause_file, "w").close()
                return super().generate(texts, seed, voices)

        code, messages, err = self.run_worker([False] * 4, extra=["--pause-file", pause_file], fake=PausingEngine())
        self.assertEqual(code, worker.PAUSED)
        self.assertEqual([m["booknar"] for m in messages], ["plan", "batch"])
        self.assertIn("paused", err)
        done = os.listdir(os.path.join(narration.work_dir(self.book_dir), "c000"))
        self.assertEqual(sorted(f for f in done if f.endswith(".wav")), ["c000.p001.s001.wav", "c000.p001.s002.wav"])

    def test_a_pause_file_that_is_never_made_changes_nothing(self):
        code, messages, _ = self.run_worker([False] * 4, extra=["--pause-file", os.path.join(self.tmp.name, "p")])
        self.assertEqual(code, 0)
        self.assertEqual(messages[-1]["made"], 5)

    def test_a_finished_run_prints_the_plan_each_batch_and_done_as_json_lines(self):
        code, messages, _ = self.run_worker([False] * 4)
        self.assertEqual(code, 0)
        self.assertEqual([m["booknar"] for m in messages], ["plan", "batch", "batch", "batch", "done"])
        self.assertEqual([m["record"]["sentences"] for m in messages[1:4]], [2, 2, 1])
        self.assertEqual(messages[-1]["made"], 5)
        self.assertRegex(messages[1]["text"], r"^c000 One  chapter 2/5  run 2/5  ")

    def test_elite_starting_mid_run_ends_the_worker_with_code_3_at_its_next_batch(self):
        code, messages, err = self.run_worker([False, False, True])  # before load, batch 1, batch 2
        self.assertEqual(code, 3)
        self.assertEqual([m["booknar"] for m in messages], ["plan", "batch"])
        self.assertIn("EliteDangerous64.exe is running", err)
        done = os.listdir(os.path.join(narration.work_dir(self.book_dir), "c000"))
        self.assertEqual(sorted(f for f in done if f.endswith(".wav")), ["c000.p001.s001.wav", "c000.p001.s002.wav"])

    def test_the_worker_watches_the_programs_it_is_given(self):
        watched = []
        self.run_worker([False] * 4, extra=["--guarded", '["OBS64.exe", "x.exe"]'], watched=watched)
        self.assertEqual(watched, [["OBS64.exe", "x.exe"]] * 4)

    def test_the_worker_watches_elite_when_given_no_list(self):
        watched = []
        self.run_worker([False] * 4, watched=watched)
        self.assertEqual(watched[0], [guard.ELITE])

    def test_an_engine_with_a_memory_cap_is_named_once_before_the_first_batch(self):
        fake = engine.FakeEngine()
        fake.cap = (13336, 14336, 16303)
        code, messages, _ = self.run_worker([False] * 4, fake=fake)
        self.assertEqual(code, 0)
        self.assertEqual([m["booknar"] for m in messages], ["plan", "memory", "batch", "batch", "batch", "done"])
        self.assertEqual(messages[1]["text"], "PyTorch capped at 13,336 MB: 14,336 MB of the GPU's 16,303 MB were free")
        self.assertEqual(messages[1]["record"], {"cap_mb": 13336, "free_mb": 14336, "total_mb": 16303})

    def test_too_little_free_memory_for_the_cap_exits_one_with_the_reason(self):
        def refuse(model_path):
            raise OSError("400 MB free on the GPU; narration leaves 1,000 MB of it to other programs and needs more")

        out, err = io.StringIO(), io.StringIO()
        with mock.patch("booknar.guard.running", lambda programs: []), \
                mock.patch.object(engine.QwenEngine, "load", refuse), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = worker.main(["--state", home.state(), "--book", self.book_dir, "--batch", "2", "--model", "m"])
        self.assertEqual(code, 1)
        self.assertIn("400 MB free on the GPU", err.getvalue())
        self.assertEqual([json.loads(line)["booknar"] for line in out.getvalue().splitlines()], ["plan"])

    def test_a_refused_book_exits_one_with_a_message(self):
        os.remove(os.path.join(self.book_dir, book.FILE))
        code, messages, err = self.run_worker([False])
        self.assertEqual((code, messages), (1, []))
        self.assertIn("import the book first", err)


if __name__ == "__main__":
    unittest.main()
