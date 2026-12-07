"""`narrate`: runs the narration worker as a child process under the voices venv and watches it.

Before each start it refuses a book another process is narrating, waits out Elite Dangerous (or
stops, with `on_elite="stop"`) and checks that the card has the free memory the batch size needs.
When the worker exits 3 because Elite started, the model's GPU memory is released with the process
and a new worker is started once Elite has exited.
`finish` is called with a chapter ID when the worker reports that chapter's last sentence done, and
with None after each worker exits. `halt` ends the run without a new start: `Process.pause` lets the
worker finish its batch first, `Process.stop` does not. Imports no audio or model library.
"""

import collections
import json
import os
import subprocess
import sys
import tempfile
import time
import uuid

from booknar import gpu, worker
from booknar.guard import ELITE

PYTHON = r"C:\dev\the-heavens-declare\data\spikes\voices\venv\Scripts\python.exe"
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
POLL_S = 30
TAIL = 20
PAUSED = worker.PAUSED


def worker_command(book, *, batch, model, chapters=None, python=PYTHON):
    command = [python, "-B", "-m", "booknar.worker", "--book", book, "--batch", str(batch), "--model", model]
    if chapters:
        command += ["--chapters", chapters]
    return command


def design_command(book, *, description, ref_text, language, seeds, model, python=PYTHON):
    return [python, "-B", "-m", "booknar.design_worker", "--book", book, f"--description={description}",
            f"--ref-text={ref_text}", f"--language={language}", "--seeds", ",".join(map(str, seeds)),
            "--model", model]


def worker_env(environ=None):
    """The worker's environment: offline, no bytecode written, `HF_HOME` inside the repository unless
    set, and the repository on `PYTHONPATH`."""
    env = dict(os.environ if environ is None else environ)
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    env.setdefault("HF_HOME", os.path.join(REPO, ".hf-home"))
    path = env.get("PYTHONPATH")
    env["PYTHONPATH"] = REPO + (os.pathsep + path if path else "")
    return env


class Process:
    """A started worker: its merged stdout and stderr as lines of text. It is given a `--pause-file`
    that `pause` creates."""

    def __init__(self, command, env, pause_file=None):
        self.pause_file = pause_file or os.path.join(tempfile.gettempdir(), f"booknar-pause-{uuid.uuid4().hex}")
        self._p = subprocess.Popen([*command, "--pause-file", self.pause_file], env=env,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   encoding="utf-8", errors="replace")

    def lines(self):
        for line in self._p.stdout:
            yield line.rstrip("\r\n")

    def wait(self):
        return self._p.wait()

    def pause(self):
        """Asks the worker to exit with code 4 before its next batch. Does nothing after `kill`."""
        if self._p.stdout.closed:
            return
        with open(self.pause_file, "w"):
            pass

    def stop(self):
        """Kills the process without closing its output, so a thread reading `lines` sees it end."""
        if self._p.poll() is None:
            self._p.kill()

    def kill(self):
        """Ends the process if it is still running, closes its output and removes the pause file."""
        if self._p.poll() is None:
            self._p.kill()
            self._p.wait()
        self._p.stdout.close()
        try:
            os.remove(self.pause_file)
        except FileNotFoundError:
            pass


def start_process(command):
    return Process(command, worker_env())


def message(line):
    """The worker's JSON message on `line`, or None when the line is other output. Text up to the
    last carriage return, such as a progress bar, is ignored."""
    try:
        m = json.loads(line.rsplit("\r", 1)[-1])
    except ValueError:
        return None
    return m if isinstance(m, dict) and worker.MARK in m else None


def memory_refusal(batch, min_free_mb, gpu_memory, need_for=None):
    """Why the card has too little free memory for `batch`, or None when it has enough. With
    `need_for`, `min_free_mb` is what that work needs, and the refusal names no batch size."""
    total, used = gpu_memory()
    free = total - used
    if need_for is not None:
        if free >= min_free_mb:
            return None
        return f"{free:,} MB free on the GPU; {need_for} needs {min_free_mb:,} MB"
    if min_free_mb is not None:
        need, source = min_free_mb, "--min-free-mb"
    else:
        need, source = gpu.required_mb(batch), f"batch {batch}"
        if need is None:
            return f"no free-memory figure for batch {batch}; the table stops at " \
                   f"{max(gpu.REQUIRED_FREE_MB)}. Give --min-free-mb"
    if free >= need:
        return None
    fits = gpu.largest_batch(free)
    advice = f"the largest batch that fits is {fits}" if fits else "no batch fits"
    return f"{free:,} MB free on the GPU; {source} needs {need:,} MB; {advice}"


def run_worker(process, out, on_chapter=None, on_message=None):
    """Prints the worker's progress text until it exits, calling `on_message(message)` for each
    message and `on_chapter(chapter id)` after a batch that finishes a chapter. `made` counts the
    sentences of each batch and each candidate. Returns `(exit code, last lines, made)`."""
    tail = collections.deque(maxlen=TAIL)
    made = 0
    try:
        for line in process.lines():
            m = message(line)
            if m is None:
                if line.strip():
                    tail.append(line)
                continue
            if on_message:
                on_message(m)
            if "text" in m:
                print(m["text"], file=out, flush=True)
            if m[worker.MARK] == "batch":
                record = m["record"]
                made += record["sentences"]
                total = record.get("chapter_total")
                if on_chapter and total is not None and record.get("chapter_done") == total:
                    on_chapter(record["chapter"])
            elif m[worker.MARK] == "candidate":
                made += 1
        return process.wait(), list(tail), made
    finally:
        process.kill()


def supervise(command, *, batch, min_free_mb=None, on_elite="wait", elite_running, gpu_memory, start,
              finish=None, sleep=None, poll_s=POLL_S, out=None, err=None, halt=None, on_message=None,
              held=None, need_for=None, unit="sentences", verb="narrated"):
    """Runs `start(command)` until the worker finishes. Returns the exit code: 0 done, 1 refused or
    failed, 3 Elite Dangerous is running and `on_elite` is `"stop"`, 4 halted.

    `held()` returns why the book is being narrated elsewhere, or None. It is checked before each
    start, ahead of Elite and memory; a message refuses the start with 1.

    `finish(chapter id or None)` returns False when it failed; the run then ends with 1, not 0.
    `halt()` is checked before each start, between Elite checks, and when a worker exits with other
    than 0; when it is true no worker is started and the run ends with 4. The caller that sets it
    pauses or stops the running worker itself, and makes `sleep` return early.

    `need_for` names the work `min_free_mb` is for, in place of a batch size. `verb` and `unit` word
    the line printed when the worker finishes, such as "narrated 12 sentences".
    """
    sleep = sleep or time.sleep
    out = out or sys.stdout
    err = err or sys.stderr
    if batch < 1:
        print("booknar: --batch must be at least 1", file=err)
        return 1
    made = 0
    finished = True

    def on_chapter(chapter):
        nonlocal finished
        if finish and not finish(chapter):
            finished = False

    halted = halt or (lambda: False)

    def stopped():
        print(f"stopped after {made} {unit}", file=out, flush=True)
        return PAUSED

    def refused():
        why = held() if held else None
        if why:
            print(f"booknar: {why}", file=err)
        return bool(why)

    while True:
        if halted():
            return stopped()
        if refused():
            return 1
        if elite_running():
            if on_elite == "stop":
                print(f"booknar: {ELITE} is running; nothing new started", file=err)
                return 3
            print(f"{ELITE} is running; waiting for it to exit, checking every {poll_s} s", file=out, flush=True)
            while elite_running():
                if halted():
                    return stopped()
                sleep(poll_s)
            print(f"{ELITE} has exited", file=out, flush=True)
            if halted():
                return stopped()
            if refused():
                return 1
        refusal = memory_refusal(batch, min_free_mb, gpu_memory, need_for)
        if refusal:
            print(f"booknar: {refusal}", file=err)
            return 1
        code, tail, worker_made = run_worker(start(command), out, on_chapter, on_message)
        made += worker_made
        on_chapter(None)
        if code == 0:
            print(f"{verb} {made} {unit}", file=out, flush=True)
            return 0 if finished else 1
        if code == PAUSED or halted():
            return stopped()
        if code == 3:
            if on_elite == "stop":
                print(f"booknar: {ELITE} started; the worker stopped after {made} {unit}", file=err)
                return 3
            print(f"{ELITE} started; the worker stopped and released the GPU", file=out, flush=True)
            continue
        print(f"booknar: the worker exited with code {code}; its last lines:", file=err)
        for line in tail:
            print(f"  {line}", file=err)
        return 1
