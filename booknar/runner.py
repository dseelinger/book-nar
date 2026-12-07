"""Runs the queue's jobs one at a time through `supervisor.supervise`, in a thread of the server.

A started queue runs its first job; a job that finishes is removed and the next one starts. A
design job runs the design worker, with the same Elite and free-memory checks. Pause
lets the worker finish its batch, then the worker exits; Stop now kills it, losing at most that
batch. Either leaves the job first in the queue and the queue stopped. A failed job also stops the
queue. Whether the queue is started is kept in the queue file, so a restarted server carries on.
"""

import collections
import datetime
import sys
import threading
import time

from booknar import cli, engine, gpu, guard, jobs, narration, supervisor

LOG = 40
PROBE_S = 5


class Busy(Exception):
    pass


class Log:
    """A text stream that keeps its last `LOG` lines and copies what it is given to `echo`."""

    def __init__(self, echo=None, size=LOG):
        self.lines = collections.deque(maxlen=size)
        self.echo = echo
        self._partial = ""
        self._lock = threading.Lock()

    def write(self, text):
        with self._lock:
            if self.echo:
                self.echo.write(text)
            *done, self._partial = (self._partial + text).split("\n")
            self.lines.extend(line.rstrip("\r") for line in done if line.strip())
        return len(text)

    def flush(self):
        if self.echo:
            self.echo.flush()

    def tail(self):
        with self._lock:
            return list(self.lines)


def clock_text(t):
    return time.strftime("%H:%M", time.localtime(t))


def eta_text(record):
    """The batch record's finish time as the console prints it: `21:47`, or `Tue 03:12` on another day."""
    try:
        now = datetime.datetime.fromisoformat(record["at"].replace("Z", "+00:00")).timestamp()
        finish = datetime.datetime.fromisoformat(record["eta"]).timestamp()
    except (KeyError, TypeError, ValueError):
        return None
    return narration.eta_text(now, finish)


def describe(job):
    """The log line that starts a job."""
    head = f"job {job['id']}: {job['title']} ({job['book']})"
    if jobs.kind(job) == jobs.DESIGN:
        seeds = job["seeds"]
        return f"{head}, design {len(seeds)} {job['language']} voices, seeds {seeds[0]}-{seeds[-1]}"
    return f"{head}, chapters {job['chapters'] or 'all'}, batch {job['batch']}"


class Runner:
    def __init__(self, queue, *, model=None, design_model=None, supervise=supervisor.supervise,
                 start=supervisor.start_process,
                 elite_running=guard.elite_running, gpu_memory=gpu.memory, finisher=cli.finisher,
                 clock=time.time, echo=sys.stdout):
        self.queue = queue
        self.model = model
        self.design_model = design_model
        self._supervise = supervise
        self._start = start
        self._elite_running = elite_running
        self._gpu_memory = gpu_memory
        self._finisher = finisher
        self._clock = clock
        self.log = Log(echo)
        self._lock = threading.RLock()
        self._go = threading.Event()
        self._wake = threading.Event()
        self._closing = False
        self._halt = None  # None, "pause" or "stop"
        self._process = None
        self._job = None
        self._shown = None  # the job the progress figures belong to
        self._state = "idle"
        self._error = None
        self._plan = None
        self._batch = None
        self._batch_text = None
        self._elite = None
        self._elite_since = None
        self._probe_lock = threading.Lock()
        self._probed_at = None
        self._gpu = None
        self._thread = None

    # Control, from request threads.

    def run(self):
        """Starts the thread that runs the queue; it begins at once when the queue is started."""
        if self.queue.running:
            self._go.set()
        self._thread = threading.Thread(target=self._loop, name="runner", daemon=True)
        self._thread.start()

    def start(self):
        with self._lock:
            if self._job is not None:
                return
            self._error = None
            self._state = "idle"
            self.queue.set_running(True)
            self._go.set()

    def pause(self):
        self._halt_job("pause")

    def stop(self):
        self._halt_job("stop")

    def close(self, timeout=None):
        """Kills the running worker and ends the thread, leaving the queue's started flag as it is."""
        with self._lock:
            self._closing = True
            self._go.set()
        self._halt_job("stop", keep_running=True)
        if self._thread:
            self._thread.join(timeout)

    def remove(self, job_id):
        with self._lock:
            if job_id == self._job:
                raise Busy("the job is running; pause or stop it first")
            self.queue.remove(job_id)

    def _halt_job(self, how, keep_running=False):
        with self._lock:
            if not keep_running:
                self.queue.set_running(False)
                self._go.clear()
            if self._job is None or self._halt == "stop":
                return
            self._halt = how
            self._state = "pausing" if how == "pause" else "stopping"
            process = self._process
            self._wake.set()
        if process is not None:
            process.pause() if how == "pause" else process.stop()

    # The thread.

    def _loop(self):
        while True:
            self._go.wait()
            with self._lock:
                if self._closing:
                    return
                job = self.queue.first()
                if job is None:
                    self.queue.set_running(False)
                    self._go.clear()
                    self._state = "idle"
                    continue
                self._job, self._shown, self._halt, self._process = job["id"], job, None, None
                self._plan = self._batch = self._batch_text = None
                self._state = "running"
                self._wake.clear()
            self.log.write(describe(job) + "\n")
            try:
                code = self._run(job)
            except Exception as e:  # a job's failure must not end the thread
                self.log.write(f"booknar: {type(e).__name__}: {e}\n")
                code = 1
            with self._lock:
                halted, self._job, self._process = self._halt, None, None
                if code == 0:
                    try:
                        self.queue.remove(job["id"])
                    except jobs.NotFound:
                        pass
                    self._state = "idle"
                    continue
                self._go.clear()
                if self._closing:
                    return
                self.queue.set_running(False)
                if code == supervisor.PAUSED:
                    self._state = "paused" if halted == "pause" else "stopped"
                else:
                    self._state = "failed"
                    self._error = self.log.tail()[-1] if self.log.tail() else f"exit code {code}"

    def _run(self, job):
        folder = self.queue.folder(job)
        if jobs.kind(job) == jobs.DESIGN:
            command = supervisor.design_command(folder, description=job["description"], ref_text=job["ref_text"],
                                                language=job["language"], seeds=job["seeds"],
                                                model=self.design_model or engine.DESIGN_MODEL)
            return self._supervise(command, batch=1, min_free_mb=gpu.DESIGN_FREE_MB, need_for="voice design",
                                   elite_running=self._check_elite, gpu_memory=self._gpu_memory,
                                   start=self._started, sleep=self._sleep, out=self.log, err=self.log,
                                   halt=self._halted, on_message=self._message, unit="candidates",
                                   verb="designed")
        command = supervisor.worker_command(folder, batch=job["batch"], chapters=job["chapters"],
                                            model=self.model or engine.BASE_MODEL)
        finish = self._finisher(folder, job["chapters"], cli.model_name(self.model), out=self.log, err=self.log)
        return self._supervise(command, batch=job["batch"], elite_running=self._check_elite,
                               gpu_memory=self._gpu_memory, start=self._started, finish=finish,
                               sleep=self._sleep, out=self.log, err=self.log, halt=self._halted,
                               on_message=self._message, held=lambda: narration.holder(folder))

    def _started(self, command):
        process = self._start(command)
        with self._lock:
            self._process = process
            how = self._halt
        try:
            if how == "pause":
                process.pause()
            elif how == "stop":
                process.stop()
        except BaseException:
            process.kill()
            raise
        return process

    def _halted(self):
        with self._lock:
            return self._halt is not None

    def _sleep(self, seconds):
        self._wake.wait(seconds)

    def _check_elite(self):
        running = self._elite_running()
        with self._lock:
            self._note_elite(running)
            if self._job is not None and self._halt is None:
                self._state = "waiting" if running else "running"
        return running

    def _note_elite(self, running):
        if running and not self._elite:
            self._elite_since = self._clock()
        elif not running:
            self._elite_since = None
        self._elite = running

    def _message(self, m):
        with self._lock:
            if m.get("booknar") == "plan":
                self._plan = m.get("record")
            elif m.get("booknar") == "candidate" and isinstance(m.get("record"), dict):
                r = m["record"]
                self._plan = dict(self._plan or {}, run_done=r.get("run_done"), run_total=r.get("run_total"))
            elif m.get("booknar") == "batch":
                self._batch = m.get("record")
                self._batch_text = m.get("text")

    # Status, for the page.

    def _probe(self):
        """Reads Elite's state and the card's memory, at most every `PROBE_S` seconds. Returns at once,
        leaving the figures as they are, while another request is reading them."""
        if not self._probe_lock.acquire(blocking=False):
            return
        try:
            now = self._clock()
            if self._probed_at is not None and now - self._probed_at < PROBE_S:
                return
            self._probed_at = now
            try:
                running = self._elite_running()
            except OSError:
                running = None
            try:
                total, used = self._gpu_memory()
                figures = {"total_mb": total, "used_mb": used, "free_mb": total - used}
            except OSError as e:
                figures = {"error": str(e)}
            with self._lock:
                if running is not None:
                    self._note_elite(running)
                self._gpu = figures
        finally:
            self._probe_lock.release()

    def status(self):
        self._probe()
        with self._lock:
            progress = None
            if self._batch is not None:
                b = self._batch
                progress = dict(b, line=self._batch_text, eta_text=eta_text(b),
                                x_realtime_text=f"{b['x_realtime']:.2f}",
                                words_per_second_text=f"{b['words_per_second']:.1f}")
            return {
                "state": self._state,
                "error": self._error,
                "running": self.queue.running,
                "job": self._shown,
                "plan": self._plan,
                "progress": progress,
                "elite": {"running": self._elite,
                          "since": clock_text(self._elite_since) if self._elite_since else None},
                "gpu": self._gpu,
                "log": self.log.tail(),
            }

    def queue_view(self):
        with self._lock:
            return {"running": self.queue.running, "active": self._job, "jobs": self.queue.jobs()}
