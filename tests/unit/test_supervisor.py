import io
import json
import subprocess
import unittest
from unittest import mock

from booknar import gpu, guard, home, supervisor

ELITE_DOWN = [("[System Process]", 8), ("python.exe", 12)]
ELITE_UP = ELITE_DOWN + [("EliteDangerous64.exe", 61)]
ELITE_EXITED = ELITE_DOWN + [("EliteDangerous64.exe", 0)]  # still listed by Windows, no threads
COMMAND = ["python", "-m", "booknar.worker", "--book", "b", "--batch", "8", "--model", "m"]


def smi(total, used):
    return f"{total}, {used}\n"


def ran(stdout, code=0):
    return lambda command, **kw: subprocess.CompletedProcess(command, code, stdout, "")


def batch_line(n, sentences=8):
    return json.dumps({"booknar": "batch", "text": f"batch {n}", "record": {"sentences": sentences}})


class FakeProcess:
    def __init__(self, lines, code, on_line=None):
        self._lines = lines
        self.code = code
        self.on_line = on_line
        self.killed = False

    def lines(self):
        for i, line in enumerate(self._lines):
            if self.on_line:
                self.on_line(i)
            yield line

    def wait(self):
        return self.code

    def kill(self):
        self.killed = True


class Supervisor(unittest.TestCase):
    def setUp(self):
        self.listed = []  # process lists, one per check; the last repeats
        self.smi = smi(16303, 2403)  # 13,900 MB free: the spike's chapter 19 run
        self.processes = []
        self.started = []
        self.sleeps = []
        self.out, self.err = io.StringIO(), io.StringIO()

    def elite_running(self):
        listed = self.listed.pop(0) if len(self.listed) > 1 else self.listed[0]
        return guard.elite_running(lambda: listed)

    def start(self, command):
        self.started.append((command, len(self.sleeps)))
        return self.processes[len(self.started) - 1]

    def supervise(self, batch=8, **kw):
        return supervisor.supervise(
            COMMAND, batch=batch, elite_running=self.elite_running,
            gpu_memory=lambda: gpu.memory(run=ran(self.smi)), start=self.start,
            sleep=self.sleeps.append, out=self.out, err=self.err, **kw)

    def test_elite_running_at_start_with_on_elite_stop_starts_no_worker_and_exits_three(self):
        self.listed = [ELITE_UP]
        self.assertEqual(self.supervise(on_elite="stop"), 3)
        self.assertEqual(self.started, [])
        self.assertIn("EliteDangerous64.exe is running", self.err.getvalue())

    def test_elite_running_at_start_starts_no_worker_until_it_exits(self):
        self.listed = [ELITE_UP, ELITE_UP, ELITE_UP, ELITE_DOWN]
        self.processes = [FakeProcess([batch_line(1)], 0)]
        self.assertEqual(self.supervise(), 0)
        self.assertEqual(self.sleeps, [30, 30])
        self.assertEqual(self.started, [(COMMAND, 2)])
        self.assertIn("waiting for it to exit, checking every 30 s", self.out.getvalue())

    def test_an_elite_process_without_threads_does_not_hold_the_worker(self):
        self.listed = [ELITE_EXITED]
        self.processes = [FakeProcess([batch_line(1)], 0)]
        self.assertEqual(self.supervise(), 0)
        self.assertEqual((self.started, self.sleeps), ([(COMMAND, 0)], []))
        self.assertNotIn("EliteDangerous64.exe", self.out.getvalue() + self.err.getvalue())

    def test_elite_starting_mid_run_restarts_the_worker_after_elite_exits(self):
        self.listed = [ELITE_DOWN, ELITE_UP, ELITE_UP, ELITE_DOWN]
        first = FakeProcess([batch_line(1), "booknar: EliteDangerous64.exe is running; nothing new started"], 3)
        second = FakeProcess([batch_line(2, sentences=3), json.dumps({"booknar": "done", "made": 3})], 0)
        self.processes = [first, second]
        self.assertEqual(self.supervise(), 0)
        self.assertEqual(self.started, [(COMMAND, 0), (COMMAND, 1)])
        self.assertEqual(self.sleeps, [30])
        lines = self.out.getvalue().splitlines()
        self.assertEqual(lines[0], "batch 1")
        self.assertIn("the worker stopped and released the GPU", lines[1])
        self.assertIn("batch 2", lines)
        self.assertEqual(lines[-1], "narrated 11 sentences")
        self.assertTrue(first.killed and second.killed)

    def test_elite_starting_mid_run_with_on_elite_stop_exits_three_without_a_restart(self):
        self.listed = [ELITE_DOWN, ELITE_UP]
        self.processes = [FakeProcess([batch_line(1)], 3)]
        self.assertEqual(self.supervise(on_elite="stop"), 3)
        self.assertEqual(len(self.started), 1)
        self.assertIn("stopped after 8 sentences", self.err.getvalue())

    def test_a_book_being_narrated_elsewhere_is_refused_before_elite_or_memory_is_checked(self):
        why = "books/b is being narrated by process 18244, since 21:47; nothing started"
        checked = []
        code = supervisor.supervise(COMMAND, batch=8, elite_running=lambda: checked.append("elite"),
                                    gpu_memory=lambda: checked.append("gpu"), start=self.start,
                                    sleep=self.sleeps.append, out=self.out, err=self.err, held=lambda: why)
        self.assertEqual(code, 1)
        self.assertEqual((self.started, checked), ([], []))
        self.assertEqual(self.err.getvalue(), f"booknar: {why}\n")

    def test_a_book_taken_elsewhere_while_waiting_for_elite_is_refused_when_elite_exits(self):
        self.listed = [ELITE_UP, ELITE_UP, ELITE_DOWN]
        held = iter([None, "books/b is being narrated by process 18244, since 21:47; nothing started"])
        self.assertEqual(self.supervise(held=lambda: next(held)), 1)
        self.assertEqual(self.started, [])
        self.assertIn("process 18244", self.err.getvalue())

    def test_too_little_free_memory_refuses_with_both_numbers_and_the_largest_batch_that_fits(self):
        self.listed = [ELITE_DOWN]
        self.smi = smi(16303, 8000)
        self.assertEqual(self.supervise(batch=8), 1)
        self.assertEqual(self.started, [])
        self.assertIn("8,303 MB free on the GPU; batch 8 needs 10,500 MB; the largest batch that fits is 4",
                      self.err.getvalue())

    def test_when_no_batch_fits_the_refusal_says_so(self):
        self.listed = [ELITE_DOWN]
        self.smi = smi(16303, 11000)
        self.assertEqual(self.supervise(batch=2), 1)
        self.assertIn("5,303 MB free on the GPU; batch 2 needs 6,500 MB; no batch fits", self.err.getvalue())

    def test_the_spikes_13900_mb_free_starts_batch_8(self):
        self.listed = [ELITE_DOWN]
        self.processes = [FakeProcess([batch_line(1)], 0)]
        self.assertEqual(self.supervise(batch=8), 0)
        self.assertEqual(len(self.started), 1)

    def test_free_memory_is_checked_again_before_a_restart(self):
        self.listed = [ELITE_DOWN, ELITE_UP, ELITE_DOWN]
        self.processes = [FakeProcess([batch_line(1)], 3, on_line=lambda i: setattr(self, "smi", smi(16303, 9000)))]
        self.assertEqual(self.supervise(batch=8), 1)
        self.assertEqual(len(self.started), 1)
        self.assertIn("batch 8 needs 10,500 MB", self.err.getvalue())

    def test_min_free_mb_overrides_the_table(self):
        self.listed = [ELITE_DOWN]
        self.assertEqual(self.supervise(batch=8, min_free_mb=14000), 1)
        self.assertIn("13,900 MB free on the GPU; --min-free-mb needs 14,000 MB", self.err.getvalue())

        self.smi = smi(16303, 9000)
        self.processes = [FakeProcess([], 0)]
        self.assertEqual(self.supervise(batch=8, min_free_mb=7000), 0)

    def automatic(self):
        """Runs `supervise` with an automatic batch and returns the batch size of each worker start."""
        self.listed = self.listed or [ELITE_DOWN]
        sizes = []
        self.code = supervisor.supervise(
            lambda size: sizes.append(size) or COMMAND, batch=None, elite_running=self.elite_running,
            gpu_memory=lambda: gpu.memory(run=ran(self.smi)), start=self.start, sleep=self.sleeps.append,
            out=self.out, err=self.err)
        return sizes

    def test_an_automatic_batch_is_the_largest_that_fits_in_free_memory(self):
        for free, size in ((12000, 8), (8000, 4)):
            with self.subTest(free=free):
                self.smi = smi(16000, 16000 - free)
                self.started = []
                self.processes = [FakeProcess([batch_line(1)], 0)]
                self.assertEqual((self.automatic(), self.code), ([size], 0))

    def test_an_automatic_batch_that_does_not_fit_is_refused_with_the_free_and_needed_memory(self):
        self.smi = smi(16000, 10000)
        self.assertEqual((self.automatic(), self.code), ([], 1))
        self.assertIn("6,000 MB free on the GPU; batch 2 needs 6,500 MB; no batch fits", self.err.getvalue())

    def test_an_automatic_batch_is_chosen_again_after_a_wait_for_a_guarded_program(self):
        self.smi = smi(16000, 4000)
        self.listed = [ELITE_DOWN, ELITE_UP, ELITE_UP, ELITE_DOWN]
        first = FakeProcess([batch_line(1)], 3, on_line=lambda i: setattr(self, "smi", smi(16000, 6500)))
        self.processes = [first, FakeProcess([batch_line(2)], 0)]
        self.assertEqual((self.automatic(), self.code), ([8, 6], 0))
        self.assertEqual(self.sleeps, [30])

    def test_a_batch_between_listed_sizes_needs_the_next_listed_figure(self):
        self.assertEqual([gpu.required_mb(b) for b in (1, 2, 3, 5, 7, 8, 9)],
                         [6500, 6500, 7800, 9200, 10500, 10500, None])

    def test_a_batch_above_the_table_needs_min_free_mb(self):
        self.listed = [ELITE_DOWN]
        self.assertEqual(self.supervise(batch=12), 1)
        self.assertIn("no free-memory figure for batch 12", self.err.getvalue())
        self.assertEqual(self.started, [])

    def test_a_failed_worker_is_reported_with_its_last_lines_and_not_restarted(self):
        self.listed = [ELITE_DOWN]
        noise = [f"warning {i}" for i in range(30)]
        self.processes = [FakeProcess([batch_line(1), *noise, "Traceback (most recent call last):",
                                       "RuntimeError: CUDA error"], 1)]
        self.assertEqual(self.supervise(), 1)
        self.assertEqual(len(self.started), 1)
        err = self.err.getvalue().splitlines()
        self.assertEqual(err[0], "booknar: the worker exited with code 1; its last lines:")
        self.assertEqual(err[-1], "  RuntimeError: CUDA error")
        self.assertEqual(len(err), 1 + supervisor.TAIL)
        self.assertNotIn("batch 1", self.err.getvalue())
        self.assertTrue(self.processes[0].killed)

    def test_a_message_after_a_carriage_return_is_still_read(self):
        self.listed = [ELITE_DOWN]
        self.processes = [FakeProcess(["Loading 50%|#####     |\r" + batch_line(1)], 0)]
        self.supervise()
        self.assertEqual(self.out.getvalue().splitlines(), ["batch 1", "narrated 8 sentences"])

    def test_a_chapter_is_finished_when_its_last_batch_is_reported_and_all_are_swept_after_the_worker_exits(self):
        self.listed = [ELITE_DOWN]
        calls = []

        def finish(chapter):
            calls.append((chapter, len(self.out.getvalue().splitlines())))
            return True

        def chapter_line(n, cid, done, total):
            return json.dumps({"booknar": "batch", "text": f"batch {n}",
                               "record": {"sentences": 8, "chapter": cid, "chapter_done": done, "chapter_total": total}})

        self.processes = [FakeProcess([chapter_line(1, "c019", 8, 10), chapter_line(2, "c019", 10, 10),
                                       chapter_line(3, "c020", 8, 30)], 0)]
        self.assertEqual(self.supervise(finish=finish), 0)
        self.assertEqual(calls, [("c019", 2), (None, 3)])

    def test_a_failed_finish_ends_an_otherwise_finished_run_with_one(self):
        self.listed = [ELITE_DOWN]
        self.processes = [FakeProcess([batch_line(1)], 0)]
        self.assertEqual(self.supervise(finish=lambda chapter: False), 1)
        self.assertIn("narrated 8 sentences", self.out.getvalue())

    def test_finished_chapters_are_swept_before_a_restart_after_elite(self):
        self.listed = [ELITE_DOWN, ELITE_UP, ELITE_DOWN]
        calls = []
        self.processes = [FakeProcess([batch_line(1)], 3), FakeProcess([batch_line(2)], 0)]
        self.assertEqual(self.supervise(finish=lambda chapter: calls.append(chapter) or True), 0)
        self.assertEqual(calls, [None, None])

    def test_a_worker_that_paused_ends_the_run_with_four_and_is_not_restarted(self):
        self.listed = [ELITE_DOWN]
        self.processes = [FakeProcess([batch_line(1)], supervisor.PAUSED)]
        self.assertEqual(self.supervise(), supervisor.PAUSED)
        self.assertEqual(len(self.started), 1)
        self.assertIn("stopped after 8 sentences", self.out.getvalue())
        self.assertEqual(self.err.getvalue(), "")

    def test_a_worker_killed_after_a_halt_ends_the_run_with_four_not_as_a_failure(self):
        self.listed = [ELITE_DOWN]
        halted = []
        self.processes = [FakeProcess([batch_line(1), batch_line(2)], 1, on_line=lambda i: i and halted.append(1))]
        self.assertEqual(self.supervise(halt=lambda: bool(halted)), supervisor.PAUSED)
        self.assertNotIn("exited with code", self.err.getvalue())

    def test_a_halt_while_waiting_for_elite_starts_no_worker(self):
        self.listed = [ELITE_UP]
        sleeps = []
        code = supervisor.supervise(COMMAND, batch=8, elite_running=self.elite_running,
                                    gpu_memory=lambda: gpu.memory(run=ran(self.smi)), start=self.start,
                                    sleep=sleeps.append, halt=lambda: bool(sleeps), out=self.out, err=self.err)
        self.assertEqual(code, supervisor.PAUSED)
        self.assertEqual((self.started, sleeps), ([], [30]))

    def test_a_halt_before_the_first_start_starts_nothing(self):
        self.listed = [ELITE_DOWN]
        self.assertEqual(self.supervise(halt=lambda: True), supervisor.PAUSED)
        self.assertEqual(self.started, [])

    def test_every_worker_message_reaches_on_message(self):
        self.listed = [ELITE_DOWN]
        seen = []
        self.processes = [FakeProcess(["noise", batch_line(1), batch_line(2)], 0)]
        self.supervise(on_message=seen.append)
        self.assertEqual([m["text"] for m in seen], ["batch 1", "batch 2"])

    def test_an_nvidia_smi_that_does_not_answer_raises_oserror(self):
        def hang(command, **kw):
            raise subprocess.TimeoutExpired(command, kw["timeout"])
        with self.assertRaises(OSError):
            gpu.memory(run=hang)

    def test_other_worker_output_is_not_printed(self):
        self.listed = [ELITE_DOWN]
        self.processes = [FakeProcess(["Setting `pad_token_id`", "{\"not\": \"ours\"}", batch_line(1)], 0)]
        self.supervise()
        self.assertEqual(self.out.getvalue().splitlines(), ["batch 1", "narrated 8 sentences"])

    def test_a_worker_left_running_by_an_exception_is_killed(self):
        self.listed = [ELITE_DOWN]

        def interrupt(i):
            raise KeyboardInterrupt

        self.processes = [FakeProcess([batch_line(1)], 0, on_line=interrupt)]
        with self.assertRaises(KeyboardInterrupt):
            self.supervise()
        self.assertTrue(self.processes[0].killed)


class Readings(unittest.TestCase):
    def test_a_listed_elite_with_threads_is_read_as_running(self):
        self.assertEqual(guard.running_in(ELITE_UP, guard.DEFAULT), [guard.ELITE])
        self.assertEqual(guard.running_in(ELITE_DOWN, guard.DEFAULT), [])

    def test_a_program_whose_listed_processes_all_have_no_threads_is_not_running(self):
        listed = ELITE_EXITED + [("EliteDangerous64.exe", 0)]
        self.assertEqual(guard.running(guard.DEFAULT, lambda: listed), [])

    def test_a_program_with_one_process_without_threads_and_one_with_threads_is_running(self):
        for listed in (ELITE_EXITED + [("EliteDangerous64.exe", 3)], ELITE_UP + [("EliteDangerous64.exe", 0)]):
            with self.subTest(listed=listed):
                self.assertEqual(guard.running(guard.DEFAULT, lambda: listed), [guard.ELITE])

    def test_two_guarded_programs_are_read_from_one_listing_whatever_their_letter_case(self):
        calls = []

        def listed():
            calls.append(1)
            return ELITE_UP + [("OBS64.EXE", 40)]

        found = guard.running(["eliteDANGEROUS64.exe", "obs64.exe", "blender.exe"], listed)
        self.assertEqual(found, ["eliteDANGEROUS64.exe", "obs64.exe"])
        self.assertEqual(len(calls), 1)
        self.assertEqual(guard.is_running(found), "eliteDANGEROUS64.exe and obs64.exe are running")

    def test_a_process_with_a_non_ascii_name_matches_without_regard_to_letter_case(self):
        listed = ELITE_UP + [("Püng.exe", 2)]
        self.assertEqual(guard.running(["EliteDangerous64.exe", "PÜNG.exe"], lambda: listed),
                         ["EliteDangerous64.exe", "PÜNG.exe"])

    def test_an_empty_guarded_list_watches_nothing_and_lists_no_processes(self):
        def listed():
            raise AssertionError("processes listed")

        self.assertEqual(guard.running([], listed), [])

    def test_a_listing_that_fails_raises_oserror_naming_the_programs(self):
        def listed():
            raise OSError("[WinError 5] Access is denied")

        with self.assertRaisesRegex(OSError, r"^cannot check for EliteDangerous64\.exe, obs64\.exe: .*denied"):
            guard.running(["EliteDangerous64.exe", "obs64.exe"], listed)

    def test_nvidia_smi_output_is_read_from_the_first_card(self):
        self.assertEqual(gpu.parse_memory("16303, 2364\n8192, 100\n"), (16303, 2364))

    def test_unreadable_nvidia_smi_output_raises_oserror(self):
        for output, code in (("", 0), ("[N/A], [N/A]\n", 0), (smi(16303, 1), 9)):
            with self.subTest(output=output), self.assertRaises(OSError):
                gpu.memory(run=ran(output, code))

    def test_largest_batch_is_the_biggest_whose_figure_fits(self):
        self.assertEqual([gpu.largest_batch(mb) for mb in (6499, 6500, 9199, 13900)], [None, 2, 4, 8])

    def test_the_worker_runs_under_the_settings_python_offline_without_writing_bytecode(self):
        command = supervisor.worker_command("books/b", batch=4, model="m", chapters="19",
                                            python=r"D:\venv\python.exe", guarded=["a.exe"])
        self.assertEqual(command[:4], [r"D:\venv\python.exe", "-B", "-m", "booknar.worker"])
        self.assertEqual(command[-6:], ["--chapters", "19", "--state", home.state(), "--guarded", '["a.exe"]'])
        env = supervisor.worker_env({"PYTHONPATH": "x"}, hf_home=r"D:\hf")
        self.assertEqual((env["PYTHONDONTWRITEBYTECODE"], env["HF_HUB_OFFLINE"], env["HF_HOME"]),
                         ("1", "1", r"D:\hf"))
        self.assertTrue(env["PYTHONPATH"].startswith(supervisor.REPO))
        self.assertTrue(env["PYTHONPATH"].endswith("x"))

    def test_the_speakers_worker_runs_isolated_with_the_llm_path_given_as_json(self):
        path = [r"D:\data;x\runtime-llm\site-packages", r"D:\data;x\runtime\site-packages"]
        command = supervisor.speakers_command("books/b", model="m", path=path, chapters="1-3", again=True,
                                              python=r"D:\py\python.exe", guarded=["a.exe"])
        self.assertEqual(command[:5], [r"D:\py\python.exe", "-B", "-S", "-m", "booknar.speakers_worker"])
        self.assertEqual(json.loads(command[command.index("--path") + 1]), path)
        self.assertEqual(command[command.index("--chapters") + 1], "1-3")
        self.assertIn("--again", command)
        self.assertEqual(command[-2:], ["--guarded", '["a.exe"]'])
        self.assertNotIn("--again", supervisor.speakers_command("b", model="m", path=[], python="py", guarded=[]))

    def test_each_attributed_chapter_counts_as_one_made(self):
        lines = [json.dumps({"booknar": "chapter", "text": f"c00{n}", "record": {"run_done": n}}) for n in (1, 2)]
        process = mock.Mock()
        process.lines.return_value = iter(lines)
        process.wait.return_value = 0
        out = io.StringIO()
        self.assertEqual(supervisor.run_worker(process, out), (0, [], 2))
        self.assertEqual(out.getvalue(), "c001\nc002\n")

    def test_an_empty_guarded_list_reaches_the_worker_as_an_empty_list(self):
        command = supervisor.design_command("books/b", description="d", ref_text="r", language="English",
                                            seeds=[1], model="m", python="py", guarded=[])
        self.assertEqual(command[-2:], ["--guarded", "[]"])


if __name__ == "__main__":
    unittest.main()
