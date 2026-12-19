"""Runs the queue's jobs one at a time through `supervisor.supervise`, in a thread of the server.

A started queue runs its first job; a job that finishes is removed and the next one starts. A
design job runs the design worker, with the same guard and free-memory checks. A design job with an
empty description first runs the speakers worker, where the language model describes the voice,
unless its description is current; then the design worker makes the samples from that description.
Each step has its own guard and free-memory checks, and the two never run at once. The paths and the
guarded programs come from the settings; a job that needs a setting that is missing fails. Pause
lets the worker finish its batch, then the worker exits; Stop now kills it, losing at most that
batch. Either keeps the job in the queue and stops the queue. A failed job also stops the queue.
Quit pauses, and then no job starts again.
Whether the queue is started is kept in the queue file, so a restarted server carries on. A
narration job whose batch is None gets the largest batch that fits at each worker start.

A speakers job runs the speakers worker under the same checks, with the language model's runtime
from the data folder that holds the settings file, and is held on a stopped queue as a narration
job is.

Before the thread takes a job it moves the work files that an earlier version left in the books'
folders (see `moving`). A book that could not be moved, or that shares its ID with another, has its
jobs refused.

While a book is copied (see `copying`), its first job waits, with the state "copying", and so do the
jobs behind it.

A voices job runs two workers, one after the other: the speakers worker, where the language model
describes each character's voice, then the design worker, which makes every character's samples. Each
has its own guard and free-memory checks, and one with nothing left to make is not started. Then each
character gets the first of its samples as its voice, here and not in a worker, since only this
process writes `cast.json`; one with a voice, or whose finished parts would be generated again, does not.

A voices job that gives a character a voice stops the queue after it, as Pause does, and the state is
"voiced", so the voices can be heard and changed before the book is narrated; Resume carries on.

A design or voices job added through the `Runner` runs at once. A running narration or speakers job is
paused as Pause does it, after its batch or chapter, but the queue stays started and the job runs
again after the design jobs. On a stopped queue the design jobs run and the runner stops at the
first narration or speakers job.
"""

import collections
import contextlib
import datetime
import os
import sys
import threading
import time

from booknar import (book, cast, casting, cli, describe as describing, design, gpu, guard, home, jobs, moving, narration,
                     runtime, speakers, supervisor)
from booknar.settings import Settings, SettingsError

LOG = 40
PROBE_S = 5
HELD = (jobs.NARRATE, jobs.SPEAKERS)  # the kinds that wait for a started queue and yield to the others
GIVE_TRIES = 20  # tries to give a voice while another handle holds the book's narration lock
GIVE_RETRY_S = 0.25
COPIED = "the book is being copied; wait until the copy is finished"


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
    if jobs.kind(job) == jobs.SPEAKERS:
        return f"{head}, attribute speakers in chapters {job['chapters'] or 'all'}"
    if jobs.kind(job) == jobs.VOICES:
        return f"{head}, make voices for {len(job['characters'])} characters"
    return f"{head}, chapters {job['chapters'] or 'all'}, batch {job['batch'] or 'automatic'}"


class Runner:
    def __init__(self, queue, *, config=None, model=None, design_model=None, supervise=supervisor.supervise,
                 start=None, elite_running=None, gpu_memory=gpu.memory, finisher=cli.finisher,
                 clock=time.time, echo=sys.stdout):
        """`config` is a `Settings`, the default file when None; `model` and `design_model` take the
        place of its `base_model` and `design_model`. `elite_running()` returns the list of guarded
        programs that are running, by default those of `config`."""
        self.queue = queue
        self.config = config or Settings()
        self.model = model
        self.design_model = design_model
        self._supervise = supervise
        self._start = start or (lambda command: supervisor.start_process(command, self.config.hf_home))
        self._elite_running = elite_running or (lambda: guard.running(self.config.guarded_programs))
        self._gpu_memory = gpu_memory
        self._finisher = finisher
        self._clock = clock
        self.log = Log(echo)
        self._lock = threading.RLock()
        self._go = threading.Event()  # set while there may be a job to run
        self._wake = threading.Event()
        self._closing = False
        self._quitting = False
        self._halt = None  # None, "pause", "stop", or "yield": pause narration for a design or voices job
        self._process = None
        self._job = None
        self._moving = None  # the book whose work files are being moved
        self._copying = set()  # the books being copied
        self._changing = collections.Counter()  # book to how many requests are changing it
        self._not_moved = {}  # book to the last message that its files were not moved
        self._shown = None  # the job the progress figures belong to
        self._state = "idle"
        self._voices_given = 0  # voices the running voices job gave
        self._error = None
        self._plan = None
        self._batch = None
        self._batch_text = None
        self._batch_size = None  # the `--batch` of the job's latest worker
        self._guarded = None  # program name to when it was first seen running; None before a reading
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
            self._refuse_when_quitting()
            if self._job is None:
                self._error = None
                self._state = "idle"
            elif self._halt in ("pause", "stop"):
                return
            self.queue.set_running(True)
            self._go.set()

    def add_design(self, folder, description, ref_text, language, count=3, character=None):
        """`Queue.add_design`, and runs the job without waiting for `start`: a running narration or
        speakers job yields to it after its batch or chapter."""
        return self._run_ahead(
            lambda: self.queue.add_design(folder, description, ref_text, language, count, character))

    def add_voices(self, folder, characters=None):
        """`Queue.add_voices`, and runs the job as `add_design` does."""
        return self._run_ahead(lambda: self.queue.add_voices(folder, characters))

    def _run_ahead(self, add):
        process = None
        with self._lock:
            self._refuse_when_quitting()
            job = add()
            self._go.set()
            if self._job is not None and self._halt is None and jobs.kind(self._shown) in HELD:
                self.log.write(f"job {self._job}: pausing for voice design\n")
                self._halt = "yield"
                self._state = "pausing"
                process = self._process
                self._wake.set()
        if process is not None:
            process.pause()
        return job

    def pause(self):
        self._halt_job("pause")

    def stop(self):
        self._halt_job("stop")

    def quit(self):
        """Pauses, which clears the queue's started flag, and ends the thread once the running
        worker has exited. `wait` returns then."""
        with self._lock:
            self._quitting = True
        self.pause()
        self._go.set()

    def wait(self):
        """Blocks until the thread has ended."""
        if self._thread:
            self._thread.join()

    def _refuse_when_quitting(self):
        if self._quitting:
            raise Busy("book-nar is quitting")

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

    def remove_book(self, book, discard):
        """Calls `discard()`, then removes the jobs of `book` from the queue, and returns what
        `discard` returned. Refused while one of those jobs runs, the book is being copied or its work
        files are being moved. No job starts in between."""
        with self._lock:
            self._refuse_in_use(book)
            result = discard()
            self.queue.remove_book(book)
            return result

    def _refuse_in_use(self, book):
        if book in self._copying:
            raise Busy(COPIED)
        if self._moving == book:
            raise Busy("the book's work files are being moved; try again when that is done")
        if self._job is not None and self._shown["book"] == book:
            raise Busy("a job for the book is running; pause or stop it first")

    @contextlib.contextmanager
    def copying(self, book):
        """Marks `book` as being copied for the `with` block: no job of it starts, and `changing` and
        `remove_book` refuse it. Refused as `remove_book` is, and while a request changes the book.
        Gives a function that is true once the copy must stop, because the server is."""
        with self._lock:
            self._refuse_when_quitting()
            self._refuse_in_use(book)
            if self._changing[book]:
                raise Busy("the book is being changed; try again when that is done")
            self._copying.add(book)
        try:
            yield self._leaving
        finally:
            with self._lock:
                self._copying.remove(book)
                if self._state == "copying":
                    self._state = "idle"
                    self._go.set()

    @contextlib.contextmanager
    def changing(self, book):
        """Keeps `book` from being copied for the `with` block. Refused while it is being copied."""
        with self._lock:
            if book in self._copying:
                raise Busy(COPIED)
            self._changing[book] += 1
        try:
            yield
        finally:
            with self._lock:
                self._changing[book] -= 1
                if not self._changing[book]:
                    del self._changing[book]

    def _halt_job(self, how, keep_running=False):
        with self._lock:
            if not keep_running:
                self.queue.set_running(False)
                self._go.clear()
                if self._state == "copying":
                    self._state = {"pause": "paused", "stop": "stopped"}[how]
            if self._job is None or self._halt == "stop":
                return
            self._halt = how
            self._state = "pausing" if how == "pause" else "stopping"
            process = self._process
            self._wake.set()
        if process is not None:
            process.pause() if how == "pause" else process.stop()

    # The thread.

    def _leaving(self):
        with self._lock:
            return self._closing or self._quitting

    def _move_books(self):
        """Moves the files of every book that still has some in its folder. A book that cannot be moved is
        logged, once for each reason, and left."""
        try:
            pc = home.this_pc()
            for name in moving.waiting(self.queue.root, [j["book"] for j in self.queue.jobs()]):
                folder = os.path.join(self.queue.root, *name.split("/"))
                with self._lock:
                    if self._closing or self._quitting:
                        return
                    if name in self._copying:
                        continue
                    if not os.path.isfile(os.path.join(folder, book.FILE)):  # deleted meanwhile
                        continue
                    self._moving = name
                try:
                    moving.move(folder, *pc, stopped=self._leaving, say=lambda text: self.log.write(text + "\n"))
                    self._not_moved.pop(name, None)
                except moving.Stopped:
                    return
                except (narration.NarrationError, OSError) as e:
                    if self._not_moved.get(name) != str(e):
                        self._not_moved[name] = str(e)
                        self.log.write(f"booknar: {name}: {e}\n")
                finally:
                    with self._lock:
                        self._moving = None
        except Exception as e:  # a failed move must not end the thread
            self.log.write(f"booknar: {type(e).__name__}: {e}\n")

    def _loop(self):
        self._move_books()
        while True:
            self._go.wait()
            self._move_books()
            with self._lock:
                if self._closing or self._quitting:
                    return
                if not self._go.is_set():  # halted since the wait returned
                    continue
                job = self.queue.first()
                if job is None or jobs.kind(job) in HELD and not self.queue.running:
                    if job is None:
                        self.queue.set_running(False)
                    self._go.clear()
                    self._state = "idle"
                    continue
                if job["book"] in self._copying:  # `copying` sets `_go` again
                    self._go.clear()
                    self._state = "copying"
                    continue
                self._job, self._shown, self._halt, self._process = job["id"], job, None, None
                self._plan = self._batch = self._batch_text = self._batch_size = None
                self._state = "running"
                self._voices_given = 0
                self._wake.clear()
            self.log.write(describe(job) + "\n")
            try:
                code = self._run(job)
            except (SettingsError, narration.Refused) as e:
                self.log.write(f"booknar: {e}\n")
                code = 1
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
                    if jobs.kind(job) == jobs.VOICES and self._voices_given and self.queue.running:
                        self._go.clear()
                        self.queue.set_running(False)
                        self._state = "voiced"
                    else:
                        self._state = "idle"
                    continue
                if self._closing or self._quitting:
                    return
                if code == supervisor.PAUSED and halted:
                    # `_go` is left alone: `_halt_job` cleared it, and `_run_ahead` sets it again.
                    self._state = {"yield": "idle", "pause": "paused", "stop": "stopped"}[halted]
                    continue
                self._go.clear()
                self.queue.set_running(False)
                if code == supervisor.PAUSED:
                    self._state = "stopped"
                else:
                    self._state = "failed"
                    self._error = self.log.tail()[-1] if self.log.tail() else f"exit code {code}"

    def _run(self, job):
        folder = self.queue.folder(job)
        narration.take(folder)
        config = self.config
        if jobs.kind(job) == jobs.DESIGN:
            return self._run_design(job, folder)
        if jobs.kind(job) == jobs.VOICES:
            return self._run_voices(job, folder)
        if jobs.kind(job) == jobs.SPEAKERS:
            llm = config.for_speakers()
            command = supervisor.speakers_command(folder, chapters=job["chapters"], model=llm.speakers_model,
                                                  path=runtime.llm_path(os.path.dirname(llm.path)),
                                                  python=llm.python, guarded=config.guarded_programs)
            return self._supervise(command, batch=1, min_free_mb=gpu.SPEAKERS_FREE_MB,
                                   need_for="speaker attribution", elite_running=self._check_elite,
                                   gpu_memory=self._gpu_memory, start=self._started, sleep=self._sleep,
                                   out=self.log, err=self.log, halt=self._halted, on_message=self._message,
                                   held=lambda: speakers.blocked(folder), unit="chapters", verb="attributed")
        model = self.model or config.base_model

        def command(batch):
            with self._lock:
                self._batch_size = batch
            return supervisor.worker_command(folder, batch=batch, chapters=job["chapters"], model=model,
                                             python=config.python, guarded=config.guarded_programs)

        finish = self._finisher(folder, job["chapters"], cli.model_name(model), out=self.log, err=self.log,
                                ffmpeg=config.ffmpeg)
        return self._supervise(command, batch=job["batch"], elite_running=self._check_elite,
                               gpu_memory=self._gpu_memory, start=self._started, finish=finish,
                               sleep=self._sleep, out=self.log, err=self.log, halt=self._halted,
                               on_message=self._message, held=lambda: narration.blocked(folder))

    def _options(self):
        """`supervise`'s options for a worker of a design or voices job."""
        return {"batch": 1, "elite_running": self._check_elite, "gpu_memory": self._gpu_memory,
                "start": self._started, "sleep": self._sleep, "out": self.log, "err": self.log,
                "halt": self._halted, "on_message": self._message}

    def _run_design(self, job, folder):
        config = self.config
        options = self._options()
        description = job["description"]
        if not description:
            speaker = job.get("character") or cast.NARRATOR
            llm = config.for_speakers()
            if describing.wanted_voice(folder, speaker, job["ref_text"], job["seeds"],
                                       speakers.identity(llm.speakers_model)):
                command = supervisor.speakers_command(folder, voice=speaker, ref_text=job["ref_text"],
                                                      seeds=job["seeds"], model=llm.speakers_model,
                                                      path=runtime.llm_path(os.path.dirname(llm.path)),
                                                      python=llm.python, guarded=config.guarded_programs)
                code = self._supervise(command, min_free_mb=gpu.SPEAKERS_FREE_MB, need_for="describing the voice",
                                       unit="voices", verb="described", **options)
                if code:
                    return code
            record = cast.read_description(folder, speaker)
            if record is None:
                self.log.write("booknar: the voice has no description; type one\n")
                return 1
            description = record["description"]
        command = supervisor.design_command(folder, description=description, ref_text=job["ref_text"],
                                            language=job["language"], seeds=job["seeds"],
                                            model=self.design_model or config.design_model,
                                            character=job.get("character"),
                                            python=config.python, guarded=config.guarded_programs)
        return self._supervise(command, min_free_mb=gpu.DESIGN_FREE_MB, need_for="voice design",
                               unit="candidates", verb="designed", **options)

    def _run_voices(self, job, folder):
        config = self.config
        design_model = self.design_model or config.design_model
        llm = config.for_speakers()
        seeds = {c["id"]: c["seeds"] for c in job["characters"]}
        options = self._options()
        if describing.wanted(folder, seeds, speakers.identity(llm.speakers_model)):
            command = supervisor.speakers_command(folder, describe=seeds, model=llm.speakers_model,
                                                  path=runtime.llm_path(os.path.dirname(llm.path)),
                                                  python=llm.python, guarded=config.guarded_programs)
            code = self._supervise(command, min_free_mb=gpu.SPEAKERS_FREE_MB, need_for="describing voices",
                                   unit="voices", verb="described", **options)
            if code:
                return code
        if design.missing(folder, describing.samples(folder, seeds)):
            command = supervisor.samples_command(folder, seeds=seeds, language=job["language"], model=design_model,
                                                 python=config.python, guarded=config.guarded_programs)
            code = self._supervise(command, min_free_mb=gpu.DESIGN_FREE_MB, need_for="voice design",
                                   unit="candidates", verb="designed", **options)
            if code:
                return code
        try:
            self._voices_given = self._give_voices(folder, seeds)
        except (cast.CastError, design.DesignError, narration.NarrationError, OSError) as e:
            self.log.write(f"booknar: {e}\n")
            return 1
        return 0

    def _give_voices(self, folder, seeds):
        """Gives each character of `seeds`, `{character id: [seed, ...]}`, that has no voice the first
        of its samples, unless that would generate a part again. Returns how many it gave."""
        gave = 0
        stored = cast.read(folder)
        for c in stored["characters"] if stored else []:
            first = seeds.get(c["id"], [None])[0]
            if first is None or c["voices"] or design.read(folder, first) is None:
                continue
            for left in reversed(range(GIVE_TRIES)):
                try:
                    given, count = casting.give_sample(folder, c["id"], first)
                    break
                except narration.Held:
                    if not left:
                        raise
                    time.sleep(GIVE_RETRY_S)
            if given:
                gave += 1
                self.log.write(f"{c['name']} has sample {first} as their voice\n")
            elif count:
                self.log.write(f"{c['name']}: sample {first} would generate {count:,} parts again; "
                               f"choose it on their Voice page\n")
        return gave

    def _started(self, command):
        process = self._start(command)
        with self._lock:
            self._process = process
            how = self._halt
        try:
            if how in ("pause", "yield"):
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
        found = self._elite_running()
        with self._lock:
            self._note_guarded(found)
            if self._job is not None and self._halt is None:
                self._state = "waiting" if found else "running"
                if found:
                    self._batch_size = None
        return found

    def _note_guarded(self, found):
        before = self._guarded or {}
        now = self._clock()
        self._guarded = {name: before.get(name, now) for name in found}

    def _message(self, m):
        with self._lock:
            if m.get("booknar") == "plan":
                self._plan = m.get("record")
            elif m.get("booknar") in ("candidate", "chapter", "description", "skipped") \
                    and isinstance(m.get("record"), dict):
                r = m["record"]
                self._plan = dict(self._plan or {}, run_done=r.get("run_done"), run_total=r.get("run_total"))
            elif m.get("booknar") == "batch":
                self._batch = m.get("record")
                self._batch_text = m.get("text")

    # Status, for the page.

    def _probe(self):
        """Reads which guarded programs run and the card's memory, at most every `PROBE_S` seconds. Returns at once,
        leaving the figures as they are, while another request is reading them."""
        if not self._probe_lock.acquire(blocking=False):
            return
        try:
            now = self._clock()
            if self._probed_at is not None and now - self._probed_at < PROBE_S:
                return
            self._probed_at = now
            try:
                found = self._elite_running()
            except (OSError, SettingsError):
                found = None
            try:
                total, used = self._gpu_memory()
                figures = {"total_mb": total, "used_mb": used, "free_mb": total - used}
            except OSError as e:
                figures = {"error": str(e)}
            with self._lock:
                if found is not None:
                    self._note_guarded(found)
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
                "quitting": self._quitting,
                "error": self._error,
                "running": self.queue.running,
                "job": self._shown,
                "plan": self._plan,
                "progress": progress,
                "batch_size": self._batch_size,
                "guarded": None if self._guarded is None else
                [{"program": name, "since": clock_text(t)} for name, t in self._guarded.items()],
                "gpu": self._gpu,
                "log": self.log.tail(),
            }

    def queue_view(self):
        with self._lock:
            return {"running": self.queue.running, "active": self._job, "jobs": self.queue.jobs(),
                    "copying": sorted(self._copying)}
