"""`setup`: installs narration's runtime and models into a data folder, and `SetupJob`, which runs
it for the server.

The data folder holds:

- `runtime/site-packages`, installed by pip from `installer/requirements.txt`, and
  `runtime/installed.json` with that file's SHA-256
- `models/<name>/`, a pinned Hugging Face revision, and `models/<name>/installed.json` with its repo
  and revision
- `pip-cache/` and `hf-home/`, kept between runs so a stopped run continues its downloads, and
  `tmp/`, pip's temporary folder during an install
- `settings.json`, given `python`, `base_model`, `design_model` and `hf_home`
- `setup.lock`, held while a setup runs

A step whose record matches is skipped. A runtime is installed into `runtime.tmp` with its record
and renamed into place, so `runtime` is whole or absent. Nothing here imports a runtime package:
`needed` reads only the records.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from collections import namedtuple

from booknar import atomic, engine, gpu, narration, settings

REQUIREMENTS = os.path.join(settings.REPO, "installer", "requirements.txt")
RUNTIME = "runtime"
SITE = "site-packages"
RECORD = "installed.json"
MODELS_FOLDER = "models"
PIP_CACHE = "pip-cache"
HF_HOME = "hf-home"
TMP = "tmp"
SETTINGS = "settings.json"
LOCK = "setup.lock"
PYTHON = (3, 13)  # the wheels in requirements.txt are cp313

Model = namedtuple("Model", "name repo revision key")
MODELS = (
    Model(engine.BASE_MODEL_NAME, "Qwen/Qwen3-TTS-12Hz-1.7B-Base",
          "fd4b254389122332181a7c3db7f27e918eec64e3", "base_model"),
    Model(engine.DESIGN_MODEL_NAME, "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign",
          "5ecdb67327fd37bb2e042aab12ff7391903235d3", "design_model"),
)

CARD_QUERY = ["nvidia-smi", "--query-gpu=name,driver_version,compute_cap,memory.total",
              "--format=csv,noheader,nounits"]
CARD_TIMEOUT_S = 60
MIN_COMPUTE = (7, 5)  # the cu130 wheel is built for sm_75 to sm_120
# NVIDIA's CUDA 13.0 release notes, "Minimum Required Driver Version for CUDA Minor Version
# Compatibility": 13.x needs ">= 580". The torch wheel carries its own CUDA runtime.
MIN_DRIVER = 580
MIN_MEMORY_MB = gpu.REQUIRED_FREE_MB[2]

# Disk each step needs, in MB, measured from the voices venv: the installed packages with their
# bytecode (3,720) and the wheels pip keeps in its cache (2,127); each model folder.
RUNTIME_MB = 3720 + 2127
MODEL_MB = {engine.BASE_MODEL_NAME: 4545, engine.DESIGN_MODEL_NAME: 4521}

DOWNLOAD = ("import sys; sys.path.insert(0, sys.argv[1]); "
            "from huggingface_hub import snapshot_download; "
            "snapshot_download(sys.argv[2], revision=sys.argv[3], local_dir=sys.argv[4])")
# Variables that would send pip or Hugging Face elsewhere, or load other code.
DROPPED = ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE",
           "HF_ENDPOINT", "HF_HUB_ENABLE_HF_TRANSFER")


class SetupError(Exception):
    pass


def requirements_sha256(path):
    """The SHA-256 of the requirements file with CRLF line endings read as LF, so a checkout's line
    endings do not change it."""
    with open(path, "rb") as f:
        return hashlib.sha256(f.read().replace(b"\r\n", b"\n")).hexdigest()


def read_record(path):
    """The JSON object at `path`, or None when it is missing or not an object."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def model_folder(data, model):
    return os.path.join(data, MODELS_FOLDER, model.name)


def pending(data, requirements=REQUIREMENTS):
    """The steps whose record is missing or out of date: `RUNTIME` and the names of the models."""
    steps = []
    record = read_record(os.path.join(data, RUNTIME, RECORD))
    if record is None or record.get("requirements_sha256") != requirements_sha256(requirements):
        steps.append(RUNTIME)
    for model in MODELS:
        record = read_record(os.path.join(model_folder(data, model), RECORD))
        if record is None or record.get("repo") != model.repo or record.get("revision") != model.revision:
            steps.append(model.name)
    return steps


def needed(data, requirements=REQUIREMENTS):
    """Whether a setup step is to run. Reads only the records."""
    return bool(pending(data, requirements))


def same_folder(a, b):
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def models_set_elsewhere(data, config):
    """Whether `config` names every model as an existing folder other than the one setup installs it
    into. Settings that cannot be read name none."""
    for model in MODELS:
        try:
            folder = config.get(model.key)
        except settings.SettingsError:
            return False
        if not os.path.isdir(folder) or same_folder(folder, model_folder(data, model)):
            return False
    return True


def pip_wheel_of(config):
    """The pip wheel that `config` names. Raises `SetupError` when the key is missing or names no file."""
    try:
        wheel = config.pip_wheel
    except settings.SettingsError as e:
        raise SetupError(f"{e}; setup runs pip from the wheel it names") from None
    if not os.path.isfile(wheel):
        raise SetupError(f"{config.path}: \"pip_wheel\" names {wheel}, which is not a file; "
                         f"setup runs pip from that wheel")
    return wheel


def parse_card(output):
    """`(name, driver, compute, memory MB)` from the first line of `CARD_QUERY` output. Raises ValueError."""
    lines = [line for line in output.splitlines() if line.strip()]
    if not lines:
        raise ValueError("nvidia-smi printed nothing")
    try:
        name, driver, compute, memory = (x.strip() for x in lines[0].rsplit(",", 3))
        return (name, tuple(int(x) for x in driver.split(".")), tuple(int(x) for x in compute.split(".")),
                int(float(memory)))
    except ValueError:
        raise ValueError(f"cannot read nvidia-smi output {lines[0]!r}") from None


def card_refusal(run=subprocess.run):
    """Why the first card cannot narrate, or None."""
    try:
        r = run(CARD_QUERY, capture_output=True, text=True, timeout=CARD_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return f"nvidia-smi did not answer in {CARD_TIMEOUT_S} s"
    except OSError:
        return "no NVIDIA card found: nvidia-smi is not installed. Narration needs an NVIDIA card"
    if r.returncode != 0:
        return f"no NVIDIA card found: nvidia-smi exited {r.returncode}: {(r.stderr or r.stdout).strip()}"
    try:
        name, driver, compute, memory = parse_card(r.stdout)
    except ValueError as e:
        return str(e)
    if compute < MIN_COMPUTE:
        return (f"{name} has compute capability {'.'.join(map(str, compute))}; "
                f"narration needs {'.'.join(map(str, MIN_COMPUTE))} or later")
    if driver[0] < MIN_DRIVER:
        return (f"{name} has driver {'.'.join(map(str, driver))}; narration needs driver {MIN_DRIVER} or "
                f"later for CUDA 13.0. Update the NVIDIA driver")
    if memory < MIN_MEMORY_MB:
        return f"{name} has {memory:,} MB of memory; narration needs {MIN_MEMORY_MB:,} MB"
    return None


def disk_refusal(data, steps, disk_usage=shutil.disk_usage):
    """Why the data folder's drive has too little free space for `steps`, or None."""
    need = sum(RUNTIME_MB if step == RUNTIME else MODEL_MB[step] for step in steps)
    free = disk_usage(data).free // (1024 * 1024)
    if free >= need:
        return None
    return f"{free:,} MB free on the drive of {data}; setting up narration needs {need:,} MB"


def remove_tree(path):
    def writable(function, failed, _):
        os.chmod(failed, 0o700)
        function(failed)

    if os.path.isdir(path):
        shutil.rmtree(path, onexc=writable)


def tidy(data):
    """Clears what a killed run left: a partial `runtime.tmp`, pip's `tmp`, and a `runtime.old` that
    was being replaced, which is put back when `runtime` is missing."""
    runtime = os.path.join(data, RUNTIME)
    remove_tree(runtime + ".tmp")
    remove_tree(os.path.join(data, TMP))
    if os.path.isdir(runtime + ".old"):
        if os.path.isdir(runtime):
            remove_tree(runtime + ".old")
        else:
            os.replace(runtime + ".old", runtime)


def child_env(environ=None, **extra):
    env = {k: v for k, v in (os.environ if environ is None else environ).items() if k.upper() not in DROPPED}
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", **extra)
    return env


def install_runtime(data, *, python, pip_wheel, requirements=REQUIREMENTS, run=subprocess.run, environ=None):
    """Installs the packages into `runtime.tmp`, records the requirements' hash there and renames it
    to `runtime`. On failure `runtime.tmp` is removed and any previous `runtime` is left as it was."""
    runtime = os.path.join(data, RUNTIME)
    temp = runtime + ".tmp"
    digest = requirements_sha256(requirements)
    scratch = os.path.join(data, TMP)
    remove_tree(temp)
    os.makedirs(temp)
    os.makedirs(scratch, exist_ok=True)
    command = [python, "-B", "-s", os.path.join(pip_wheel, "pip"), "install", "--isolated",
               "--disable-pip-version-check", "--no-input", "--require-hashes", "--no-deps",
               "--only-binary", ":all:", "--target", os.path.join(temp, SITE),
               "--cache-dir", os.path.join(data, PIP_CACHE), "-r", requirements]
    try:
        r = run(command, env=child_env(environ, TMP=scratch, TEMP=scratch))
        if r.returncode != 0:
            raise SetupError(f"pip exited {r.returncode}; nothing was installed")
        atomic.write_json(os.path.join(temp, RECORD), {"requirements_sha256": digest})
        if os.path.isdir(runtime):
            os.replace(runtime, runtime + ".old")
        os.replace(temp, runtime)
    except BaseException:
        remove_tree(temp)
        raise
    finally:
        remove_tree(scratch)
    remove_tree(runtime + ".old")


def download_model(data, model, *, python, run=subprocess.run, environ=None):
    """Downloads `model`'s revision into its folder with the installed runtime, then records it."""
    folder = model_folder(data, model)
    record = os.path.join(folder, RECORD)
    if os.path.exists(record):
        os.remove(record)
    os.makedirs(folder, exist_ok=True)
    site = os.path.join(data, RUNTIME, SITE)
    env = child_env(environ, HF_HOME=os.path.join(data, HF_HOME), HF_HUB_DISABLE_TELEMETRY="1")
    r = run([python, "-B", "-s", "-c", DOWNLOAD, site, model.repo, model.revision, folder], env=env)
    if r.returncode != 0:
        raise SetupError(f"the download of {model.repo} exited {r.returncode}")
    atomic.write_json(record, {"repo": model.repo, "revision": model.revision})


def write_settings(data, python, say=print):
    """Points `<data>/settings.json` at the runtime's Python and the models, keeping its other keys."""
    config = settings.Settings(os.path.join(data, SETTINGS))
    values = {"python": python, "hf_home": HF_HOME,
              **{m.key: os.path.join(MODELS_FOLDER, m.name) for m in MODELS}}
    try:
        current = {k: config.stored(k) for k in values}
    except settings.SettingsError:
        current = None
    if current != {k: config.resolve(k, v) for k, v in values.items()}:
        config.update(values)
        say(f"wrote {config.path}")


def setup(data, *, python=sys.executable, pip_wheel, requirements=REQUIREMENTS, run=subprocess.run,
          disk_usage=shutil.disk_usage, version=sys.version_info[:2], environ=None, clock=time.monotonic,
          out=None):
    """Runs the steps that `pending` names, then writes the settings. `pip_wheel()` returns the pip
    wheel's path or raises `SetupError`; it is called before any step, and only when the runtime is to
    be installed. Raises `SetupError` with the reason when it refuses or a step fails, and
    `narration.Held` while another setup runs."""
    out = out or sys.stdout
    data = os.path.abspath(data)
    os.makedirs(data, exist_ok=True)

    def say(text):
        print(text, file=out, flush=True)

    with narration.locked(os.path.join(data, LOCK), lambda who: f"{data}: setup is already running in {who}"):
        tidy(data)
        steps = pending(data, requirements)
        if not steps:
            say("narration is set up; nothing to install")
        else:
            refusal = card_refusal(run)
            if refusal is None and RUNTIME in steps and tuple(version) != PYTHON:
                refusal = (f"setup needs Python {'.'.join(map(str, PYTHON))}; "
                           f"{python} is {'.'.join(map(str, version))}")
            refusal = refusal or disk_refusal(data, steps, disk_usage)
            if refusal:
                raise SetupError(refusal)
            wheel = pip_wheel() if RUNTIME in steps else None
            for number, step in enumerate(steps, 1):
                began = clock()
                if step == RUNTIME:
                    say(f"step {number} of {len(steps)}: installing PyTorch and the narration packages")
                    install_runtime(data, python=python, pip_wheel=wheel, requirements=requirements,
                                    run=run, environ=environ)
                else:
                    model = next(m for m in MODELS if m.name == step)
                    say(f"step {number} of {len(steps)}: downloading {model.repo}")
                    download_model(data, model, python=python, run=run, environ=environ)
                say(f"step {number} of {len(steps)} done in {clock() - began:,.0f} s")
        write_settings(data, python, say)
    say("narration is set up")
    return 0


def kill_tree(process):
    """Ends `process` and every process it started."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True)
    if process.poll() is None:
        process.kill()


class SetupJob:
    """Runs `setup` in a child process for the server, one at a time, keeping its last output lines.

    `spawn(command)` returns a started `subprocess.Popen` with text output; `kill(process)` ends it and
    its children. `on_done()` is called after a run that exits 0. With `config`, the server's
    `settings.Settings`, setup is not needed while it names both models elsewhere."""

    def __init__(self, data, command, *, log, requirements=REQUIREMENTS, spawn=None, kill=kill_tree,
                 on_done=None, config=None):
        self.data = data
        self.command = command
        self.log = log
        self.requirements = requirements
        self.config = config
        self._spawn = spawn or (lambda c: subprocess.Popen(
            c, cwd=settings.REPO, env=child_env(PYTHONPATH=settings.REPO), stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace"))
        self._kill = kill
        self._on_done = on_done
        self._lock = threading.Lock()
        self._process = None
        self._thread = None
        self._state = "idle"  # idle, running, stopping, done, failed, stopped

    @property
    def running(self):
        with self._lock:
            return self._process is not None

    def start(self):
        """Starts a run. Raises `SetupError` while one runs."""
        with self._lock:
            if self._process is not None:
                raise SetupError("setup is already running")
            self._process = self._spawn(self.command)
            self._state = "running"
            self._thread = threading.Thread(target=self._watch, args=(self._process,), name="setup", daemon=True)
            self._thread.start()

    def stop(self):
        with self._lock:
            process = self._process
            if process is None:
                return
            self._state = "stopping"
        self._kill(process)

    def wait(self, timeout=None):
        if self._thread:
            self._thread.join(timeout)

    def _watch(self, process):
        for line in process.stdout:
            self.log.write(line if line.endswith("\n") else line + "\n")
        code = process.wait()
        process.stdout.close()
        with self._lock:
            stopping = self._state == "stopping"
            self._state = "done" if code == 0 else "stopped" if stopping else "failed"
            self._process = None
        if code == 0 and self._on_done:
            self._on_done()

    def status(self):
        with self._lock:
            state = self._state
        try:
            steps = pending(self.data, self.requirements)
        except OSError:
            steps = []
        needed = bool(steps) and not (self.config is not None and models_set_elsewhere(self.data, self.config))
        return {"needed": needed, "pending": steps, "state": state, "folder": self.data,
                "log": self.log.tail()}
