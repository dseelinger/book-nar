import calendar
import json
import os
import queue
import re
import tempfile
import threading
import time
import unittest
from unittest import mock

from booknar import (atomic, book, cast, clips, engine, gpu, guard, home, jobs, narration, narrator, runner, runtime,
                     settings, supervisor)
from tests.unit.test_jobs import write_book
from tests.unit.test_narration import FRONT, chapter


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
    then exit 4) or `stop` (exit 1, as a killed process). With a `gate`, it waits for that event
    after its batches, ahead of any `pause` or `stop`."""

    def __init__(self, batches=1, hold=False, code=0, extra=(), gate=None):
        self.batches, self.hold, self.code, self.extra, self.gate = batches, hold, code, list(extra), gate
        self.asked = queue.Queue()
        self.paused = self.stopped = self.killed = False

    def lines(self):
        for n in range(1, self.batches + 1):
            yield batch_line(n)
        yield from self.extra
        if self.gate:
            self.gate.wait(5)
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

    def test_a_job_with_a_batch_size_keeps_it_when_a_larger_one_fits(self):
        self.queue.add("typee", batch=3)
        self.workers = [Worker(hold=True)]
        r = runner.Runner(self.queue, config=config(), start=self.start, elite_running=lambda: [],
                          gpu_memory=lambda: (16000, 4000), finisher=lambda *a, **kw: (lambda chapter: True),
                          echo=None)
        self.addCleanup(r.close, 5)
        r.run()
        r.start()
        wait_for(lambda: r.status()["progress"] is not None)
        [command] = self.commands
        self.assertEqual(command[command.index("--batch") + 1], "3")
        self.assertEqual(r.status()["batch_size"], 3)
        r.stop()

    def test_status_shows_the_batch_size_chosen_for_an_automatic_job(self):
        self.queue.add("typee")
        self.workers = [Worker(hold=True)]
        r = self.runner()
        r.start()
        wait_for(lambda: r.status()["progress"] is not None)
        self.assertEqual(r.status()["batch_size"], 8)
        self.assertIn("using batch 8: 13,900 MB free on the GPU", r.status()["log"])
        r.stop()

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

    def test_a_listed_elite_without_threads_neither_holds_the_job_nor_shows_as_guarded(self):
        listing = mock.patch("booknar.guard.list_processes",
                             lambda: [("python.exe", 12), (guard.ELITE, 0)])
        listing.start()
        self.addCleanup(listing.stop)
        self.queue.add("typee")
        self.workers = [Worker(hold=True)]
        r = runner.Runner(self.queue, config=config(dict(CONFIG, guarded_programs=[guard.ELITE])),
                          start=self.start, gpu_memory=lambda: (16303, 2403),
                          finisher=lambda *a, **kw: (lambda chapter: True), echo=None)
        self.addCleanup(r.close, 5)
        r.run()
        r.start()
        wait_for(lambda: r.status()["progress"] is not None)
        status = r.status()
        self.assertEqual((status["state"], status["guarded"]), ("running", []))
        self.assertEqual(self.books(), ["typee"])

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

    def test_a_book_is_removed_with_its_queued_jobs_unless_one_of_them_runs(self):
        self.queue.add("typee")
        self.queue.add("moby-dick")
        self.queue.add("moby-dick", "1")
        self.workers = [Worker(hold=True)]
        r = self.runner()
        r.start()
        wait_for(lambda: r.status()["progress"] is not None)
        discarded = []
        with self.assertRaises(runner.Busy):
            r.remove_book("typee", lambda: discarded.append("typee"))
        self.assertEqual((discarded, len(self.queue.jobs())), ([], 3))
        self.assertEqual(r.remove_book("moby-dick", lambda: discarded.append("moby-dick") or "trash"), "trash")
        self.assertEqual((discarded, [j["book"] for j in jobs.Queue(self.root).jobs()]), (["moby-dick"], ["typee"]))
        r.stop()

    def test_a_book_whose_job_was_paused_can_be_removed(self):
        self.queue.add("typee")
        self.workers = [Worker(hold=True)]
        r = self.runner()
        r.start()
        wait_for(lambda: r.status()["progress"] is not None)
        r.pause()
        wait_for(lambda: r.status()["state"] == "paused")
        r.remove_book("typee", lambda: None)
        self.assertEqual(self.queue.jobs(), [])

    def test_the_jobs_of_a_book_that_was_not_discarded_stay_queued(self):
        self.queue.add("typee")
        r = self.runner()
        with self.assertRaises(OSError):
            r.remove_book("typee", mock.Mock(side_effect=OSError("in use")))
        self.assertEqual(len(jobs.Queue(self.root).jobs()), 1)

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

    def test_a_design_job_for_a_character_passes_it_to_the_design_worker(self):
        self.queue.add_design("typee", "A low voice.", "A line of words.", "English", 1, "k1")
        self.assertEqual(jobs.Queue(self.root).jobs()[0]["character"], "k1")
        self.workers = [Worker(batches=0, extra=[self.candidate_line(1, 1, 1)])]
        r = self.runner()
        r.start()
        wait_for(lambda: not self.queue.jobs() and r.status()["state"] == "idle")
        design = self.commands[0]
        self.assertEqual(design[design.index("--character") + 1], "k1")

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


class Narrating(Worker):
    """A fake worker process that narrates `book_dir` as `booknar.worker` does, with `eng`. A `batch`
    of None must be set before `lines` is read."""

    def __init__(self, book_dir, eng, batch=None):
        super().__init__()
        self.book_dir, self.engine, self.batch = book_dir, eng, batch
        self.pause_asked = threading.Event()

    def lines(self):
        out = []
        try:
            narration.narrate(self.book_dir, open_engine=lambda: self.engine,
                              writer=clips.WavWriter(), elite_running=lambda: [], batch=self.batch,
                              pause_requested=self.pause_asked.is_set,
                              report=lambda kind, text, record: out.append(
                                  json.dumps({"booknar": kind, "text": text, "record": record})))
        except narration.Paused:
            self.code = supervisor.PAUSED
        yield from out

    def pause(self):
        self.paused = True
        self.pause_asked.set()


class Held(engine.FakeEngine):
    """Waits in its first batch until `release` is set."""

    def __init__(self):
        super().__init__(sample_rate=8000)
        self.generating, self.release = threading.Event(), threading.Event()

    def generate(self, texts, seed, voices):
        if not self.calls:
            self.generating.set()
            self.release.wait(5)
        return super().generate(texts, seed, voices)


class DesignGoesFirst(unittest.TestCase):
    runner = Runner.runner
    books = Runner.books

    def setUp(self):
        Runner.setUp(self)
        self.running_at_start = []

    def start(self, command):
        self.running_at_start.append(jobs.Queue(self.root).running)
        self.commands.append(command)
        return self.workers[len(self.commands) - 1]

    def design(self, r, name="moby-dick"):
        return r.add_design(name, "A low voice.", "A line of words.", "English", 1)

    def modules(self):
        return [c[3].removeprefix("booknar.") for c in self.commands]

    def queued(self):
        return [(jobs.kind(j), j["book"]) for j in self.queue.jobs()]

    def narrating(self):
        """A runner whose first worker is part way through narrating typee."""
        self.queue.add("typee")
        r = self.runner()
        r.start()
        wait_for(lambda: r.status()["progress"] is not None)
        return r

    def test_a_design_job_pauses_narration_runs_and_hands_back_with_the_queue_started_throughout(self):
        self.workers = [Worker(hold=True), Worker(batches=0), Worker(hold=True)]
        flags = []
        set_running = self.queue.set_running
        self.queue.set_running = lambda running: (flags.append(running), set_running(running))
        r = self.narrating()
        self.design(r)
        wait_for(lambda: len(self.commands) == 3)
        self.assertEqual((self.workers[0].paused, self.workers[0].stopped), (True, False))
        self.assertEqual(self.modules(), ["worker", "design_worker", "worker"])
        self.assertEqual(self.commands[2], self.commands[0])
        self.assertEqual(self.running_at_start, [True, True, True])
        self.assertNotIn(False, flags)
        self.assertEqual(self.queued(), [(jobs.NARRATE, "typee")])

    def typee_with_a_voice(self):
        """Gives typee 9 sentences and a narrator. Returns its folder and the sentences."""
        folder = os.path.join(self.root, "typee")
        text = {"frontMatter": True, "chapters": [FRONT, chapter(1, "One", [3, 2]), chapter(2, "Two", [4])]}
        b = book.from_chapters_json(text, title="Typee", author="A", source="S", source_sha256="0" * 64)
        atomic.write_json(os.path.join(folder, book.FILE), b)
        home.ensure(folder)
        wav = os.path.join(self.tmp.name, "n.wav")
        with open(wav, "wb") as f:
            f.write(b"RIFF\x04\x00\x00\x00WAVE")
        narrator.import_voice(folder, wav, ref_text="The words.", description="d", seed=7, model="m")
        return folder, [s for c in b["chapters"][1:] for p in c["paragraphs"] for s in p["sentences"]]

    def test_no_sentence_is_narrated_twice_across_the_pause_for_a_design_job(self):
        folder, sentences = self.typee_with_a_voice()
        eng = Held()
        self.workers = [Narrating(folder, eng, 2), Worker(batches=0), Narrating(folder, eng, 2)]
        self.queue.add("typee", batch=2)
        r = self.runner()
        r.start()
        self.assertTrue(eng.generating.wait(5))
        self.design(r)
        before = len(eng.calls)
        eng.release.set()
        wait_for(lambda: not self.queue.jobs())
        self.assertEqual(self.modules(), ["worker", "design_worker", "worker"])
        self.assertEqual((before, self.workers[0].code, self.workers[2].code), (0, supervisor.PAUSED, 0))
        made = [t for texts, _ in eng.calls for t in texts]
        self.assertEqual(sorted(made), sorted(s["text"] for s in sentences))
        self.assertEqual(len(made), 9)

    def test_narration_resumed_with_less_memory_takes_a_smaller_batch_and_repeats_no_sentence(self):
        folder, sentences = self.typee_with_a_voice()
        eng = Held()
        self.workers = [Narrating(folder, eng), Worker(batches=0), Narrating(folder, eng)]
        self.queue.add("typee")
        free = [12000]

        def start(command):
            process = self.start(command)
            if "--batch" in command:
                process.batch = int(command[command.index("--batch") + 1])
            return process

        r = runner.Runner(self.queue, config=config(), start=start, elite_running=lambda: [],
                          gpu_memory=lambda: (16000, 16000 - free[0]),
                          finisher=lambda *a, **kw: (lambda chapter: True), echo=None)
        self.addCleanup(r.close, 5)
        r.run()
        r.start()
        self.assertTrue(eng.generating.wait(5))
        free[0] = 8000
        self.design(r)
        eng.release.set()
        wait_for(lambda: not self.queue.jobs())
        self.assertEqual(self.modules(), ["worker", "design_worker", "worker"])
        self.assertEqual([self.workers[0].batch, self.workers[2].batch], [8, 4])
        made = [t for texts, _ in eng.calls for t in texts]
        self.assertEqual(sorted(made), sorted(s["text"] for s in sentences))

    def test_a_design_job_on_a_stopped_queue_runs_and_the_runner_stops_at_the_narration_job(self):
        self.queue.add("typee")
        self.workers = [Worker(batches=0)]
        r = self.runner()
        self.design(r)
        wait_for(lambda: len(self.queue.jobs()) == 1 and r.status()["state"] == "idle")
        time.sleep(0.2)
        self.assertEqual(self.modules(), ["design_worker"])
        self.assertEqual(self.queued(), [(jobs.NARRATE, "typee")])
        self.assertEqual((self.running_at_start, self.queue.running), ([False], False))

    def test_a_second_design_job_waits_for_the_first_and_runs_before_the_narration(self):
        gate = threading.Event()
        self.workers = [Worker(hold=True), Worker(batches=0, gate=gate), Worker(batches=0), Worker(hold=True)]
        r = self.narrating()
        self.design(r)
        wait_for(lambda: len(self.commands) == 2)
        self.design(r, "typee")
        self.assertEqual(self.queued(), [(jobs.DESIGN, "moby-dick"), (jobs.DESIGN, "typee"), (jobs.NARRATE, "typee")])
        self.assertFalse(self.workers[1].paused)
        gate.set()
        wait_for(lambda: len(self.commands) == 4)
        self.assertEqual(self.modules(), ["worker", "design_worker", "design_worker", "worker"])
        self.assertEqual(self.books(), ["typee", "moby-dick", "typee", "typee"])

    def test_pause_or_stop_now_during_the_design_job_keeps_the_narration_waiting_for_resume(self):
        for halt, state in (("pause", "paused"), ("stop", "stopped")):
            with self.subTest(halt):
                self.queue = jobs.Queue(os.path.join(self.tmp.name, halt))
                self.root = self.queue.root
                write_book(os.path.join(self.root, "moby-dick"))
                write_book(os.path.join(self.root, "typee"), title="Typee")
                self.commands = []
                self.workers = [Worker(hold=True), Worker(batches=0, hold=True), Worker(batches=0), Worker()]
                r = self.narrating()
                self.design(r)
                wait_for(lambda: len(self.commands) == 2)
                getattr(r, halt)()
                wait_for(lambda: r.status()["state"] == state)
                time.sleep(0.2)
                self.assertEqual(len(self.commands), 2)
                self.assertEqual(self.queued(), [(jobs.DESIGN, "moby-dick"), (jobs.NARRATE, "typee")])
                self.assertFalse(self.queue.running)
                r.start()
                wait_for(lambda: not self.queue.jobs())
                self.assertEqual(self.modules(), ["worker", "design_worker", "design_worker", "worker"])
                r.close(5)

    def test_pause_or_stop_now_while_narration_yields_starts_neither_job(self):
        for halt, state in (("pause", "paused"), ("stop", "stopped")):
            with self.subTest(halt):
                self.queue = jobs.Queue(os.path.join(self.tmp.name, halt))
                self.root = self.queue.root
                write_book(os.path.join(self.root, "moby-dick"))
                write_book(os.path.join(self.root, "typee"), title="Typee")
                self.commands = []
                gate = threading.Event()
                self.workers = [Worker(hold=True, gate=gate)]
                r = self.narrating()
                self.design(r)
                self.assertEqual(r.status()["state"], "pausing")
                getattr(r, halt)()
                gate.set()
                wait_for(lambda: r.status()["state"] == state)
                time.sleep(0.2)
                self.assertEqual(len(self.commands), 1)
                self.assertEqual(self.queued(), [(jobs.DESIGN, "moby-dick"), (jobs.NARRATE, "typee")])
                self.assertFalse(self.queue.running)
                r.close(5)

    def test_a_design_job_added_while_a_pause_is_finishing_runs_and_narration_stays_paused(self):
        gate = threading.Event()
        self.workers = [Worker(hold=True, gate=gate), Worker(batches=0)]
        r = self.narrating()
        r.pause()
        self.design(r)
        gate.set()
        wait_for(lambda: len(self.queue.jobs()) == 1 and r.status()["state"] == "idle")
        time.sleep(0.2)
        self.assertEqual(self.modules(), ["worker", "design_worker"])
        self.assertEqual(self.queued(), [(jobs.NARRATE, "typee")])
        self.assertFalse(self.queue.running)

    def test_start_while_a_design_job_runs_on_a_stopped_queue_runs_the_narration_after_it(self):
        self.queue.add("typee")
        gate = threading.Event()
        self.workers = [Worker(batches=0, gate=gate), Worker()]
        r = self.runner()
        self.design(r)
        wait_for(lambda: self.commands)
        r.start()
        self.assertEqual(r.status()["state"], "running")
        gate.set()
        wait_for(lambda: not self.queue.jobs())
        self.assertEqual(self.modules(), ["design_worker", "worker"])

    def test_a_design_job_added_as_the_narration_worker_starts_still_pauses_it(self):
        self.queue.add("typee")
        self.workers = [Worker(hold=True), Worker(batches=0), Worker()]
        start, added = self.start, []

        def add_then_start(command):
            if not added:
                added.append(self.design(r))
            return start(command)

        self.start = add_then_start
        r = self.runner()
        r.start()
        wait_for(lambda: not self.queue.jobs())
        self.assertTrue(self.workers[0].paused)
        self.assertEqual(self.modules(), ["worker", "design_worker", "worker"])

    def test_a_design_job_goes_first_while_narration_waits_for_a_guarded_program(self):
        self.queue.add("typee")
        self.elite = [guard.ELITE]
        r = self.runner()
        r.start()
        wait_for(lambda: r.status()["state"] == "waiting")
        job = self.design(r)
        wait_for(lambda: r.queue_view()["active"] == job["id"] and r.status()["state"] == "waiting")
        self.assertEqual((self.commands, self.queue.running), ([], True))

    def test_closing_the_server_while_narration_yields_keeps_the_queue_started_with_the_design_first(self):
        gate = threading.Event()
        self.workers = [Worker(hold=True, gate=gate)]
        r = self.narrating()
        self.design(r)
        threading.Timer(0.1, gate.set).start()
        r.close(5)
        self.assertTrue(jobs.Queue(self.root).running)
        self.assertEqual(self.queued(), [(jobs.DESIGN, "moby-dick"), (jobs.NARRATE, "typee")])


class Log(unittest.TestCase):
    def test_the_log_keeps_whole_lines_and_drops_blank_ones(self):
        log = runner.Log(size=3)
        for part in ("one\n", "two", " halves\n\n", "three\r\nfour\nfive"):
            log.write(part)
        self.assertEqual(log.tail(), ["two halves", "three", "four"])



def chapter_line(n, total):
    record = {"chapter": f"c00{n}", "title": "T", "quotations": 3, "unattributed": 0, "run_done": n,
              "run_total": total}
    return json.dumps({"booknar": "chapter", "text": f"c00{n} T", "record": record})


class SpeakersJobs(unittest.TestCase):
    design = DesignGoesFirst.design

    def setUp(self):
        Runner.setUp(self)
        cast.set_speakers(os.path.join(self.root, "moby-dick"), True)
        self.running_at_start = []

    def start(self, command):
        self.running_at_start.append(jobs.Queue(self.root).running)
        self.commands.append(command)
        return self.workers[len(self.commands) - 1]

    def runner(self, gpu_memory=lambda: (16303, 2403)):
        r = runner.Runner(self.queue, config=config(dict(CONFIG, speakers_model=r"D:\models\gemma")),
                          start=self.start, elite_running=lambda: self.elite, gpu_memory=gpu_memory,
                          finisher=lambda *a, **kw: (lambda chapter: True), echo=None)
        self.addCleanup(r.close, 5)
        r.run()
        return r

    def modules(self):
        return [c[c.index("-m") + 1].removeprefix("booknar.") for c in self.commands]

    def test_a_speakers_job_runs_with_the_install_that_speakers_setup_names(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        atomic.write_json(os.path.join(tmp.name, "settings.json"),
                          {"python": "llm-python.exe", "speakers_model": "gemma"})
        self.queue.add("moby-dick", "1")
        self.workers = [Worker(batches=0, extra=[chapter_line(1, 1)]), Worker()]
        r = runner.Runner(self.queue, config=config(dict(CONFIG, speakers_setup=tmp.name)), start=self.start,
                          elite_running=lambda: self.elite, gpu_memory=lambda: (16303, 2403),
                          finisher=lambda *a, **kw: (lambda chapter: True), echo=None)
        self.addCleanup(r.close, 5)
        r.run()
        r.start()
        wait_for(lambda: not self.queue.jobs() and r.status()["state"] == "idle")
        speakers, narrate = self.commands
        self.assertEqual(speakers[0], "llm-python.exe")
        self.assertEqual(speakers[speakers.index("--model") + 1], os.path.join(tmp.name, "gemma"))
        self.assertEqual(json.loads(speakers[speakers.index("--path") + 1]), runtime.llm_path(tmp.name))
        self.assertEqual(narrate[0], CONFIG["python"])

    def test_a_speakers_job_runs_the_speakers_worker_then_the_narration_job(self):
        self.queue.add("moby-dick", "1")
        self.workers = [Worker(batches=0, extra=[chapter_line(1, 1)]), Worker()]
        r = self.runner()
        r.start()
        wait_for(lambda: not self.queue.jobs() and r.status()["state"] == "idle")
        self.assertEqual(self.modules(), ["speakers_worker", "worker"])
        command = self.commands[0]
        self.assertEqual(command[:5], [CONFIG["python"], "-B", "-S", "-m", "booknar.speakers_worker"])
        self.assertEqual(command[command.index("--model") + 1], r"D:\models\gemma")
        self.assertEqual(json.loads(command[command.index("--path") + 1]), runtime.llm_path(r"D:\booknar"))
        self.assertEqual(command[command.index("--chapters") + 1], "1")
        self.assertEqual(command[command.index("--guarded") + 1], '["a.exe"]')
        self.assertNotIn("--again", command)
        log = r.status()["log"]
        self.assertIn("job 1: Moby-Dick (moby-dick), attribute speakers in chapters 1", log)
        self.assertIn("attributed 1 chapters", log)

    def test_a_speakers_job_shows_its_chapters_done_as_the_jobs_count(self):
        self.queue.add("moby-dick")
        self.workers = [Worker(batches=0, hold=True, extra=[chapter_line(1, 2)])]
        r = self.runner()
        r.start()
        wait_for(lambda: (r.status()["plan"] or {}).get("run_done") == 1)
        self.assertEqual(r.status()["plan"]["run_total"], 2)
        r.stop()

    def test_a_speakers_job_does_not_start_on_a_stopped_queue(self):
        self.queue.add("moby-dick")
        self.workers = [Worker(batches=0)]
        r = self.runner()
        self.design(r, "typee")
        wait_for(lambda: len(self.queue.jobs()) == 2 and r.status()["state"] == "idle")
        time.sleep(0.2)
        self.assertEqual(self.modules(), ["design_worker"])
        self.assertEqual([jobs.kind(j) for j in self.queue.jobs()], [jobs.SPEAKERS, jobs.NARRATE])
        self.assertFalse(self.queue.running)

    def test_a_design_job_pauses_a_running_speakers_job_which_runs_again_after_it(self):
        self.queue.add("moby-dick")
        self.workers = [Worker(batches=0, hold=True, extra=[chapter_line(1, 3)]), Worker(batches=0),
                        Worker(batches=0), Worker()]
        r = self.runner()
        r.start()
        wait_for(lambda: (r.status()["plan"] or {}).get("run_done") == 1)
        self.design(r, "typee")
        wait_for(lambda: not self.queue.jobs() and r.status()["state"] == "idle")
        self.assertEqual((self.workers[0].paused, self.workers[0].stopped), (True, False))
        self.assertEqual(self.modules(), ["speakers_worker", "design_worker", "speakers_worker", "worker"])
        self.assertEqual(self.commands[2], self.commands[0])
        self.assertEqual(self.running_at_start, [True, True, True, True])

    def test_a_speakers_job_needs_the_speakers_figure_free_on_the_card(self):
        self.queue.add("moby-dick")
        r = self.runner(gpu_memory=lambda: (16303, 5000))
        r.start()
        wait_for(lambda: r.status()["state"] == "failed")
        self.assertEqual(r.status()["error"], f"booknar: 11,303 MB free on the GPU; speaker attribution needs "
                                              f"{gpu.SPEAKERS_FREE_MB:,} MB")
        self.assertEqual(self.commands, [])


if __name__ == "__main__":
    unittest.main()
