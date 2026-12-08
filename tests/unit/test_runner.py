import calendar
import json
import os
import queue
import re
import tempfile
import time
import unittest

from booknar import gpu, guard, jobs, narration, runner, settings, supervisor
from tests.unit.test_jobs import write_book


CONFIG_FILE = r"D:\booknar\settings.json"
CONFIG = {"python": r"D:\venv\python.exe", "base_model": r"D:\models\Qwen3-TTS-12Hz-1.7B-Base",
          "design_model": r"D:\models\Qwen3-TTS-12Hz-1.7B-VoiceDesign", "guarded_programs": ["a.exe"]}


def config(data=None):
    return settings.Settings(CONFIG_FILE, data=dict(CONFIG) if data is None else data)


def batch_line(n, at="2026-12-07T20:00:00Z", eta="2026-12-07T21:47:00+0000"):
    record = {"at": at, "chapter": "c001", "title": "Loomings", "sentences": 2, "chapter_done": 2 * n,
              "chapter_total": 10, "run_done": 2 * n, "run_total": 30, "x_realtime": 1.25,
              "words_per_second": 11.25, "eta": eta}
    return json.dumps({"booknar": "batch", "text": f"batch {n}", "record": record})


class Worker:
    """A fake worker process. With `hold`, it waits after its batches for `pause` (one more batch,
    then exit 4) or `stop` (exit 1, as a killed process)."""

    def __init__(self, batches=1, hold=False, code=0, extra=()):
        self.batches, self.hold, self.code, self.extra = batches, hold, code, list(extra)
        self.asked = queue.Queue()
        self.paused = self.stopped = self.killed = False

    def lines(self):
        for n in range(1, self.batches + 1):
            yield batch_line(n)
        yield from self.extra
        if self.hold:
            if self.asked.get(timeout=5) == "pause":
                yield batch_line(self.batches + 1)
                self.code = supervisor.PAUSED
            else:
                self.code = 1

    def wait(self):
        return self.code

    def pause(self):
        self.paused = True
        self.asked.put("pause")

    def stop(self):
        self.stopped = True
        self.asked.put("stop")

    def kill(self):
        self.killed = True


def wait_for(condition, timeout=5):
    end = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.01)


class Runner(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.join(self.tmp.name, "books")
        write_book(os.path.join(self.root, "moby-dick"))
        write_book(os.path.join(self.root, "typee"), title="Typee")
        self.queue = jobs.Queue(self.root)
        self.workers = []
        self.commands = []
        self.elite = []

    def start(self, command):
        self.commands.append(command)
        return self.workers[len(self.commands) - 1]

    def runner(self, q=None):
        r = runner.Runner(q or self.queue, config=config(), start=self.start, elite_running=lambda: self.elite,
                          gpu_memory=lambda: (16303, 2403), finisher=lambda *a, **kw: (lambda chapter: True),
                          echo=None)
        self.addCleanup(r.close, 5)
        r.run()
        return r

    def books(self):
        return [os.path.basename(c[c.index("--book") + 1]) for c in self.commands]

    def test_a_started_queue_runs_each_job_in_order_and_removes_it_when_done(self):
        self.queue.add("typee")
        self.queue.add("moby-dick", "1", 4)
        self.workers = [Worker(), Worker()]
        r = self.runner()
        r.start()
        wait_for(lambda: not self.queue.jobs() and r.status()["state"] == "idle")
        self.assertEqual(self.books(), ["typee", "moby-dick"])
        self.assertEqual(self.commands[1][self.commands[1].index("--batch") + 1], "4")
        self.assertFalse(self.queue.running)

    def test_pause_lets_the_batch_in_progress_finish_and_keeps_the_job_first(self):
        self.queue.add("typee")
        self.queue.add("moby-dick")
        self.workers = [Worker(hold=True)]
        r = self.runner()
        r.start()
        wait_for(lambda: r.status()["progress"] is not None)
        r.pause()
        wait_for(lambda: r.status()["state"] == "paused")
        w = self.workers[0]
        self.assertEqual((w.paused, w.stopped), (True, False))
        self.assertEqual(r.status()["progress"]["line"], "batch 2")
        self.assertEqual([j["book"] for j in self.queue.jobs()], ["typee", "moby-dick"])
        self.assertFalse(jobs.Queue(self.root).running)

    def test_stop_now_kills_the_worker_and_starting_again_runs_the_same_job(self):
        self.queue.add("typee")
        self.workers = [Worker(hold=True), Worker()]
        r = self.runner()
        r.start()
        wait_for(lambda: r.status()["progress"] is not None)
        r.stop()
        wait_for(lambda: r.status()["state"] == "stopped")
        self.assertEqual((self.workers[0].stopped, self.workers[0].paused), (True, False))
        self.assertEqual([j["book"] for j in self.queue.jobs()], ["typee"])
        r.start()
        wait_for(lambda: not self.queue.jobs())
        self.assertEqual(self.commands[0], self.commands[1])

    def test_a_restarted_server_carries_on_a_started_queue(self):
        self.queue.add("typee")
        self.queue.set_running(True)
        self.workers = [Worker()]
        self.runner(jobs.Queue(self.root))
        wait_for(lambda: self.commands)
        self.assertEqual(self.books(), ["typee"])

    def test_a_restarted_server_leaves_a_stopped_queue_alone(self):
        self.queue.add("typee")
        r = self.runner(jobs.Queue(self.root))
        time.sleep(0.2)
        self.assertEqual((self.commands, r.status()["state"]), ([], "idle"))

    def test_a_failed_job_stops_the_queue_and_shows_the_workers_last_line(self):
        self.queue.add("typee")
        self.queue.add("moby-dick")
        self.workers = [Worker(code=1, extra=["Traceback (most recent call last):", "RuntimeError: CUDA error"])]
        r = self.runner()
        r.start()
        wait_for(lambda: r.status()["state"] == "failed")
        self.assertIn("RuntimeError: CUDA error", r.status()["error"])
        self.assertEqual(len(self.commands), 1)
        self.assertEqual(len(self.queue.jobs()), 2)
        self.assertFalse(self.queue.running)

    def test_a_narration_job_runs_the_worker_with_the_settings_python_model_and_guarded_programs(self):
        self.queue.add("typee")
        self.workers = [Worker()]
        r = self.runner()
        r.start()
        wait_for(lambda: not self.queue.jobs() and r.status()["state"] == "idle")
        [command] = self.commands
        self.assertEqual(command[:4], [CONFIG["python"], "-B", "-m", "booknar.worker"])
        self.assertEqual(command[command.index("--model") + 1], CONFIG["base_model"])
        self.assertEqual(command[command.index("--guarded") + 1], '["a.exe"]')

    def test_a_design_job_without_a_design_model_setting_fails_naming_the_file_and_the_key(self):
        self.queue.add_design("typee", "A low voice.", "A line of words.", "English", 1)
        self.queue.add("moby-dick")
        r = runner.Runner(self.queue, config=config({"python": "py"}), start=self.start, elite_running=lambda: [],
                          gpu_memory=lambda: (16303, 2403), echo=None)
        self.addCleanup(r.close, 5)
        r.run()
        r.start()
        wait_for(lambda: r.status()["state"] == "failed")
        self.assertEqual(r.status()["error"], f'booknar: {os.path.abspath(CONFIG_FILE)}: '
                                              f'no "design_model" setting')
        self.assertEqual(self.commands, [])
        self.assertEqual(len(self.queue.jobs()), 2)
        self.assertFalse(self.queue.running)

    def test_a_job_whose_book_is_being_narrated_elsewhere_fails_with_that_message_and_stops_the_queue(self):
        self.queue.add("typee")
        self.queue.add("moby-dick")
        folder = os.path.join(self.root, "typee")
        with narration.holding(folder):
            r = self.runner()
            r.start()
            wait_for(lambda: r.status()["state"] == "failed")
        self.assertRegex(r.status()["error"], rf"^booknar: {re.escape(folder)} is being narrated by process "
                                              rf"{os.getpid()}, since \d\d:\d\d; nothing started$")
        self.assertEqual(self.commands, [])
        self.assertEqual(len(self.queue.jobs()), 2)
        self.assertFalse(self.queue.running)

    def test_pause_while_waiting_for_elite_returns_without_starting_a_worker(self):
        self.queue.add("typee")
        self.elite = [guard.ELITE]
        r = self.runner()
        r.start()
        wait_for(lambda: r.status()["state"] == "waiting")
        [running] = r.status()["guarded"]
        self.assertEqual(running["program"], guard.ELITE)
        self.assertRegex(running["since"], r"^\d\d:\d\d$")
        r.pause()
        wait_for(lambda: r.status()["state"] == "paused", timeout=2)
        self.assertEqual(self.commands, [])

    def test_the_running_job_cannot_be_removed_but_another_can(self):
        self.queue.add("typee")
        self.queue.add("moby-dick")
        self.workers = [Worker(hold=True)]
        r = self.runner()
        r.start()
        wait_for(lambda: r.status()["progress"] is not None)
        with self.assertRaises(runner.Busy):
            r.remove(1)
        r.remove(2)
        self.assertEqual(r.queue_view()["active"], 1)
        r.stop()

    def test_status_shows_the_workers_figures_and_its_finish_time_formatted_as_the_console_does(self):
        self.queue.add("typee")
        self.workers = [Worker(hold=True)]
        r = self.runner()
        r.start()
        wait_for(lambda: r.status()["progress"] is not None)
        s = r.status()
        self.assertEqual((s["state"], s["job"]["book"]), ("running", "typee"))
        p = s["progress"]
        self.assertEqual((p["chapter_done"], p["chapter_total"], p["run_done"], p["run_total"]), (2, 10, 2, 30))
        self.assertEqual((p["x_realtime_text"], p["words_per_second_text"]), ("1.25", f"{11.25:.1f}"))
        at = calendar.timegm(time.strptime("2026-12-07T20:00:00", "%Y-%m-%dT%H:%M:%S"))
        self.assertEqual(p["eta_text"], narration.eta_text(at, at + 107 * 60))
        self.assertEqual(s["gpu"], {"total_mb": 16303, "used_mb": 2403, "free_mb": 13900})
        self.assertIn("batch 1", s["log"])
        r.stop()

    def test_closing_the_server_kills_the_worker_and_keeps_the_queue_started(self):
        self.queue.add("typee")
        self.workers = [Worker(hold=True)]
        r = self.runner()
        r.start()
        wait_for(lambda: r.status()["progress"] is not None)
        r.close(5)
        self.assertTrue(self.workers[0].stopped)
        self.assertTrue(jobs.Queue(self.root).running)
        self.assertEqual(len(self.queue.jobs()), 1)

    def candidate_line(self, seed, done, total):
        return json.dumps({"booknar": "candidate", "text": f"candidate {seed}",
                           "record": {"seed": seed, "run_done": done, "run_total": total}})

    def test_a_design_job_runs_the_design_worker_with_its_settings_and_is_removed_when_done(self):
        self.queue.add_design("typee", "-A low voice.", "A line of words.", "German", 2)
        self.queue.add("moby-dick")
        self.workers = [Worker(batches=0, extra=[self.candidate_line(1, 1, 2), self.candidate_line(2, 2, 2)]),
                        Worker()]
        r = self.runner()
        r.start()
        wait_for(lambda: not self.queue.jobs() and r.status()["state"] == "idle")
        design = self.commands[0]
        self.assertEqual(design[2:4], ["-m", "booknar.design_worker"])
        self.assertIn("--description=-A low voice.", design)
        self.assertIn("--language=German", design)
        self.assertEqual(design[design.index("--seeds") + 1], "1,2")
        self.assertEqual(design[:2], [CONFIG["python"], "-B"])
        self.assertEqual(design[design.index("--model") + 1], CONFIG["design_model"])
        self.assertEqual(design[design.index("--guarded") + 1], '["a.exe"]')
        self.assertEqual(self.commands[1][2:4], ["-m", "booknar.worker"])
        log = r.status()["log"]
        self.assertIn("job 1: Typee (typee), design 2 German voices, seeds 1-2", log)
        self.assertIn("designed 2 candidates", log)

    def test_a_design_job_shows_its_candidates_done_as_the_jobs_count(self):
        self.queue.add_design("typee", "A low voice.", "A line of words.", "English", 2)
        self.workers = [Worker(batches=0, hold=True, extra=[self.candidate_line(1, 1, 2)])]
        r = self.runner()
        r.start()
        wait_for(lambda: (r.status()["plan"] or {}).get("run_done") == 1)
        self.assertEqual(r.status()["plan"]["run_total"], 2)
        r.stop()

    def test_a_design_job_needs_the_design_figure_free_on_the_card(self):
        self.queue.add_design("typee", "A low voice.", "A line of words.", "English", 1)
        r = runner.Runner(self.queue, config=config(), start=self.start, elite_running=lambda: [],
                          gpu_memory=lambda: (8000, 3000), echo=None)
        self.addCleanup(r.close, 5)
        r.run()
        r.start()
        wait_for(lambda: r.status()["state"] == "failed")
        self.assertEqual(r.status()["error"],
                         f"booknar: 5,000 MB free on the GPU; voice design needs {gpu.DESIGN_FREE_MB:,} MB")
        self.assertEqual(self.commands, [])


class Log(unittest.TestCase):
    def test_the_log_keeps_whole_lines_and_drops_blank_ones(self):
        log = runner.Log(size=3)
        for part in ("one\n", "two", " halves\n\n", "three\r\nfour\nfive"):
            log.write(part)
        self.assertEqual(log.tail(), ["two halves", "three", "four"])


if __name__ == "__main__":
    unittest.main()
