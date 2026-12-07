import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

from booknar import atomic, book, clips, engine, narrator, worker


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
        wav = os.path.join(self.tmp.name, "n.wav")
        with open(wav, "wb") as f:
            f.write(b"RIFF\x04\x00\x00\x00WAVE")
        narrator.import_voice(self.book_dir, wav, ref_text="Hi.", description="d", seed=7, model="m")

    def run_worker(self, elite_checks):
        checks = iter(elite_checks)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("booknar.guard.elite_running", lambda: next(checks)), \
                mock.patch.object(engine.QwenEngine, "load", lambda wav, ref_text, model_path: engine.FakeEngine()), \
                mock.patch.object(clips, "FlacWriter", clips.WavWriter), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = worker.main(["--book", self.book_dir, "--batch", "2", "--model", "m"])
        return code, [json.loads(line) for line in out.getvalue().splitlines()], err.getvalue()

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
        done = os.listdir(os.path.join(self.book_dir, "work", "c000"))
        self.assertEqual(sorted(f for f in done if f.endswith(".wav")), ["c000.p001.s001.wav", "c000.p001.s002.wav"])

    def test_a_refused_book_exits_one_with_a_message(self):
        os.remove(os.path.join(self.book_dir, book.FILE))
        code, messages, err = self.run_worker([False])
        self.assertEqual((code, messages), (1, []))
        self.assertIn("import the book first", err)


if __name__ == "__main__":
    unittest.main()
