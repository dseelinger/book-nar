"""Runs `narrate`'s supervisor on the GPU and starts a stand-in Elite Dangerous mid-run."""

import os
import shutil
import subprocess
import tempfile
import time
import unittest

from booknar import atomic, book, engine, gpu, guard, home, narration, narrator, supervisor

SPIKE = r"C:\dev\d47\spikes\2806"
WAV = os.path.join(SPIKE, "out", "narrator.wav")
REF = "The stars were bright tonight, and the long road home ran on beneath them, quiet and cold."
SENTENCES = ["The ship lay quiet in the harbor.", "Gulls wheeled above the masts.",
             "A sailor coiled rope on the deck.", "The tide was turning slowly.",
             "Someone called out from the shore.", "Then the anchor came up."]
PING = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "PING.EXE")


class Watched:
    """A worker whose first batch line starts the stand-in Elite, when `start_elite` is given."""

    def __init__(self, process, start_elite=None):
        self.process = process
        self.start_elite = start_elite
        self.batches = 0
        self.code = None

    def lines(self):
        for line in self.process.lines():
            m = supervisor.message(line)
            if m and m["booknar"] == "batch":
                self.batches += 1
                if self.batches == 1 and self.start_elite:
                    self.start_elite()
            yield line

    def wait(self):
        self.code = self.process.wait()
        return self.code

    def kill(self):
        self.process.kill()


class SupervisorElite(unittest.TestCase):
    def setUp(self):
        if guard.elite_running():
            self.skipTest(f"{guard.ELITE} is running")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.book_dir = os.path.join(self.tmp.name, "book")
        b = book.from_chapters_json({"frontMatter": False, "chapters": [
            {"index": 0, "title": "Harbor", "paragraphs": [SENTENCES]}]},
            title="T", author="A", source="S", source_sha256="0" * 64)
        atomic.write_json(os.path.join(self.book_dir, book.FILE), b)
        home.ensure(self.book_dir)
        narrator.import_voice(self.book_dir, WAV, ref_text=REF, seed=7, model="Qwen3-TTS-12Hz-1.7B-VoiceDesign",
                              description="A warm, mature male narrator in his fifties.")
        self.elite_exe = os.path.join(self.tmp.name, guard.ELITE)
        shutil.copyfile(PING, self.elite_exe)
        self.elite = None
        self.addCleanup(self.stop_elite)

    def start_elite(self):
        self.elite = subprocess.Popen([self.elite_exe, "-n", "3600", "127.0.0.1"],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def stop_elite(self):
        if self.elite and self.elite.poll() is None:
            self.elite.kill()
            self.elite.wait()

    def test_a_worker_stops_for_elite_releases_the_gpu_and_finishes_after_elite_exits(self):
        before = gpu.memory()[1]
        workers = []
        after = []

        def start(command):
            w = Watched(supervisor.start_process(command), self.start_elite if not workers else None)
            workers.append(w)
            return w

        def sleep(seconds):
            if not after:
                deadline = time.monotonic() + 20
                after.append(gpu.memory()[1])
                while abs(after[-1] - before) > 300 and time.monotonic() < deadline:
                    time.sleep(1)
                    after.append(gpu.memory()[1])
                self.stop_elite()
            time.sleep(1)

        command = supervisor.worker_command(self.book_dir, batch=2, model=engine.BASE_MODEL)
        code = supervisor.supervise(command, batch=2, elite_running=guard.elite_running,
                                    gpu_memory=gpu.memory, start=start, sleep=sleep, poll_s=1)
        self.assertEqual(code, 0)
        self.assertEqual([w.code for w in workers], [3, 0])
        self.assertIn(workers[0].batches, (1, 2))
        self.assertTrue(after, "the supervisor never waited for the stand-in Elite")
        self.assertEqual(workers[0].batches + workers[1].batches, 3)
        self.assertLessEqual(abs(after[-1] - before), 300, f"in use before {before} MB, after {after} MB")
        done = narration.read_done(os.path.join(narration.work_dir(self.book_dir), "c000", "done.jsonl"))
        self.assertEqual(len(done), len(SENTENCES))


if __name__ == "__main__":
    unittest.main()
