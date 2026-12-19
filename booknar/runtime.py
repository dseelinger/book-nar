"""`setup`: installs narration's runtime and models into a data folder, and with `llm_requirements`
the language model runtime and Gemma; `SetupJob`, which runs narration's setup for the server.

The data folder holds:

- `runtime/site-packages`, installed by pip from `installer/requirements.txt`, and
  `runtime/installed.json` with that file's SHA-256
- `runtime-llm/site-packages` and its `installed.json`, the same from `installer/requirements-llm.txt`:
  the packages a language model needs that narration's runtime lacks or pins at other versions. A
  process that loads one puts `llm_path(data)` ahead of everything else on `sys.path`
- `models/<name>/`, a pinned Hugging Face revision, and `models/<name>/installed.json` with its repo
  and revision
- `pip-cache/` and `hf-home/`, kept between runs so a stopped run continues its downloads, and
  `tmp/`, pip's temporary folder during an install
- `settings.json`, given `python`, `base_model`, `design_model` and `hf_home`, and `speakers_model`
  when the language model is set up
- `setup.lock`, held while a setup runs

A step whose record matches is skipped. A runtime is installed into `<name>.tmp` with its record
and renamed into place, so it is whole or absent. Nothing here imports a runtime package: `needed`
reads only the records.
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
REQUIREMENTS_LLM = os.path.join(settings.REPO, "installer", "requirements-llm.txt")
RUNTIME = "runtime"
RUNTIME_LLM = "runtime-llm"
SITE = "site-packages"
RECORD = "installed.json"
MODELS_FOLDER = "models"
PIP_CACHE = "pip-cache"
HF_HOME = "hf-home"
TMP = "tmp"
SETTINGS = "settings.json"
LOCK = "setup.lock"
PYTHON = (3, 13)  # the wheels in both requirements files are cp313

# `patterns`, when given, are the only files downloaded.
Model = namedtuple("Model", "name repo revision key patterns", defaults=(None,))
MODELS = (
    Model(engine.BASE_MODEL_NAME, "Qwen/Qwen3-TTS-12Hz-1.7B-Base",
          "fd4b254389122332181a7c3db7f27e918eec64e3", "base_model"),
    Model(engine.DESIGN_MODEL_NAME, "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign",
          "5ecdb67327fd37bb2e042aab12ff7391903235d3", "design_model"),
)
# Loaded in NF4 with bitsandbytes; the folder holds the unquantized bfloat16 weights.
SPEAKERS = Model("gemma-4-12B-it-qat-q4_0-unquantized", "google/gemma-4-12B-it-qat-q4_0-unquantized",
                 "b6ed86275a6a5735884e208bfed95b445a684ca2", "speakers_model",
                 ("*.json", "*.safetensors", "*.jinja", "*.txt"))
LLM_MODELS = (SPEAKERS,)
# Set for a process that loads a language model: otherwise `kernels` downloads code when it loads.
LLM_ENV = {"USE_HUB_KERNELS": "NO"}

CARD_QUERY = ["nvidia-smi", "--query-gpu=name,driver_version,compute_cap,memory.total",
              "--format=csv,noheader,nounits"]
CARD_TIMEOUT_S = 60
SERVE_CARD_TIMEOUT_S = 10  # well under `desktop.START_S`, the time the whole server has to answer
MIN_COMPUTE = (7, 5)  # the cu130 wheel is built for sm_75 to sm_120
# NVIDIA's CUDA 13.0 release notes, "Minimum Required Driver Version for CUDA Minor Version
# Compatibility": 13.x needs ">= 580". The torch wheel carries its own CUDA runtime.
MIN_DRIVER = 580
MIN_MEMORY_MB = gpu.REQUIRED_FREE_MB[2]

# Disk each step needs, in MB, measured from the voices venv: the installed packages with their
# bytecode (3,720) and the wheels pip keeps in its cache (2,127); each model folder.
RUNTIME_MB = 3720 + 2127
# Measured from a `setup --llm` install: runtime-llm's packages without bytecode (311) and its wheels
# in pip's cache (66).
RUNTIME_LLM_MB = 311 + 66
MODEL_MB = {engine.BASE_MODEL_NAME: 4545, engine.DESIGN_MODEL_NAME: 4521, SPEAKERS.name: 22843}

# argv: the patterns as JSON (null for every file), the path entries as JSON, the repo, the revision
# and the folder.
DOWNLOAD = ("import json, sys; sys.path[:0] = json.loads(sys.argv[2]); "
            "from huggingface_hub import snapshot_download; "
            "snapshot_download(sys.argv[3], revision=sys.argv[4], local_dir=sys.argv[5], "
            "allow_patterns=json.loads(sys.argv[1]))")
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


def site_packages(data, name=RUNTIME):
    return os.path.join(data, name, SITE)


def llm_path(data):
    """The `sys.path` entries, in order, that a process loading a language model puts ahead of the
    rest before any import."""
    return [site_packages(data, RUNTIME_LLM), site_packages(data, RUNTIME)]


def _stale_runtime(data, name, requirements):
    record = read_record(os.path.join(data, name, RECORD))
    return record is None or record.get("requirements_sha256") != requirements_sha256(requirements)


def _stale_model(data, model):
    record = read_record(os.path.join(model_folder(data, model), RECORD))
    return record is None or record.get("repo") != model.repo or record.get("revision") != model.revision


def pending(data, requirements=REQUIREMENTS, llm_requirements=None):
    """The steps whose record is missing or out of date: `RUNTIME` and the names of the models, then,
    with `llm_requirements`, `RUNTIME_LLM` and the names of the language models."""
    steps = [RUNTIME] if _stale_runtime(data, RUNTIME, requirements) else []
    steps += [m.name for m in MODELS if _stale_model(data, m)]
    if llm_requirements is not None:
        steps += [RUNTIME_LLM] if _stale_runtime(data, RUNTIME_LLM, llm_requirements) else []
        steps += [m.name for m in LLM_MODELS if _stale_model(data, m)]
    return steps


def needed(data, requirements=REQUIREMENTS):
    """Whether a narration setup step is to run. Reads only the records."""
    return bool(pending(data, requirements))


def same_folder(a, b):
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def models_set_elsewhere(data, config, models=MODELS):
    """Whether `config` names every one of `models` as an existing folder other than the one setup
    installs it into. Settings that cannot be read name none."""
    for model in models:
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


class CardUnread(Exception):
    """`nvidia-smi` did not answer, or its output cannot be read."""


def card_refusal(run=subprocess.run, llm=False):
    """Why the first card cannot narrate, or with `llm` cannot run Gemma either, or None."""
    try:
        narration_refusal, gemma = _card_refusals(run, CARD_TIMEOUT_S)
    except CardUnread as e:
        return str(e)
    return narration_refusal or (gemma if llm else None)


def serve_refusals(run=subprocess.run):
    """`(narration, gemma)`: why `serve` hides what needs the card, and what needs Gemma, each None
    when it does not. A card that cannot be read counts as one that can do both."""
    try:
        return _card_refusals(run, SERVE_CARD_TIMEOUT_S)
    except CardUnread:
        return None, None


def _neither(reason):
    """`_card_refusals`' answer for a card that cannot narrate."""
    return reason, reason


def _card_refusals(run, timeout):
    """`serve_refusals`, but raises `CardUnread` when there is no answer to judge."""
    try:
        r = run(CARD_QUERY, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise CardUnread(f"nvidia-smi did not answer in {timeout} s") from None
    except OSError:
        return _neither("no NVIDIA card found: nvidia-smi is not installed. Narration needs an NVIDIA card")
    if r.returncode != 0:
        return _neither(f"no NVIDIA card found: nvidia-smi exited {r.returncode}: {(r.stderr or r.stdout).strip()}")
    try:
        name, driver, compute, memory = parse_card(r.stdout)
    except ValueError as e:
        raise CardUnread(str(e)) from None
    if compute < MIN_COMPUTE:
        return _neither(f"{name} has compute capability {'.'.join(map(str, compute))}; "
                        f"narration needs {'.'.join(map(str, MIN_COMPUTE))} or later")
    if driver[0] < MIN_DRIVER:
        return _neither(f"{name} has driver {'.'.join(map(str, driver))}; narration needs driver {MIN_DRIVER} or "
                        f"later for CUDA 13.0. Update the NVIDIA driver")
    if memory < MIN_MEMORY_MB:
        return _neither(f"{name} has {memory:,} MB of memory; narration needs {MIN_MEMORY_MB:,} MB")
    if memory < gpu.SPEAKERS_FREE_MB:
        return None, f"{name} has {memory:,} MB of memory; Gemma needs {gpu.SPEAKERS_FREE_MB:,} MB"
    return None, None


def disk_refusal(data, steps, disk_usage=shutil.disk_usage):
    """Why the data folder's drive has too little free space for `steps`, or None."""
    sizes = {RUNTIME: RUNTIME_MB, RUNTIME_LLM: RUNTIME_LLM_MB, **MODEL_MB}
    need = sum(sizes[step] for step in steps)
    free = disk_usage(data).free // (1024 * 1024)
    if free >= need:
        return None
    llm = {RUNTIME_LLM, *(m.name for m in LLM_MODELS)}
    what = ("speaker attribution" if set(steps) <= llm else
            "narration and speaker attribution" if llm & set(steps) else "narration")
    return f"{free:,} MB free on the drive of {data}; setting up {what} needs {need:,} MB"


def remove_tree(path):
    def writable(function, failed, _):
        os.chmod(failed, 0o700)
        function(failed)

    if os.path.isdir(path):
        shutil.rmtree(path, onexc=writable)


def tidy(data):
    """Clears what a killed run left: pip's `tmp`, and for each runtime a partial `<name>.tmp` and a
    `<name>.old` that was being replaced, which is put back when the runtime is missing."""
    remove_tree(os.path.join(data, TMP))
    for name in (RUNTIME, RUNTIME_LLM):
        runtime = os.path.join(data, name)
        remove_tree(runtime + ".tmp")
        if os.path.isdir(runtime + ".old"):
            if os.path.isdir(runtime):
                remove_tree(runtime + ".old")
            else:
                os.replace(runtime + ".old", runtime)


def child_env(environ=None, **extra):
    env = {k: v for k, v in (os.environ if environ is None else environ).items() if k.upper() not in DROPPED}
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", **extra)
    return env


def install_runtime(data, *, python, pip_wheel, requirements=REQUIREMENTS, run=subprocess.run, environ=None,
                    name=RUNTIME):
    """Installs the packages into `<name>.tmp`, records the requirements' hash there and renames it
    to `<name>`. On failure `<name>.tmp` is removed and any previous `<name>` is left as it was."""
    runtime = os.path.join(data, name)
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


def download_model(data, model, *, python, run=subprocess.run, environ=None, path=None):
    """Downloads `model`'s revision into its folder with the packages on `path`, by default the
    narration runtime's, then records it."""
    folder = model_folder(data, model)
    record = os.path.join(folder, RECORD)
    if os.path.exists(record):
        os.remove(record)
    os.makedirs(folder, exist_ok=True)
    sites = json.dumps(path or [site_packages(data)])
    patterns = json.dumps(list(model.patterns) if model.patterns else None)
    env = child_env(environ, HF_HOME=os.path.join(data, HF_HOME), HF_HUB_DISABLE_TELEMETRY="1")
    r = run([python, "-B", "-s", "-c", DOWNLOAD, patterns, sites, model.repo, model.revision, folder], env=env)
    if r.returncode != 0:
        raise SetupError(f"the download of {model.repo} exited {r.returncode}")
    atomic.write_json(record, {"repo": model.repo, "revision": model.revision})


def write_settings(data, python, say=print, llm=False):
    """Points `<data>/settings.json` at the runtime's Python and the models, and with `llm` at the
    language models, keeping its other keys."""
    config = settings.Settings(os.path.join(data, SETTINGS))
    models = MODELS + LLM_MODELS if llm else MODELS
    values = {"python": python, "hf_home": HF_HOME, **{m.key: os.path.join(MODELS_FOLDER, m.name) for m in models}}
    try:
        current = {k: config.stored(k) for k in values}
    except settings.SettingsError:
        current = None
    if current != {k: config.resolve(k, v) for k, v in values.items()}:
        config.update(values)
        say(f"wrote {config.path}")


def setup(data, *, python=sys.executable, pip_wheel, requirements=REQUIREMENTS, llm_requirements=None,
          run=subprocess.run, disk_usage=shutil.disk_usage, version=sys.version_info[:2], environ=None,
          clock=time.monotonic, out=None):
    """Runs the steps that `pending` names, then writes the settings; `llm_requirements` adds the
    language model's steps. `pip_wheel()` returns the pip wheel's path or raises `SetupError`; it is
    called before any step, and only when a runtime is to be installed. Raises `SetupError` with the
    reason when it refuses or a step fails, and `narration.Held` while another setup runs."""
    out = out or sys.stdout
    data = os.path.abspath(data)
    os.makedirs(data, exist_ok=True)

    def say(text):
        print(text, file=out, flush=True)

    with narration.locked(os.path.join(data, LOCK), lambda who: f"{data}: setup is already running in {who}"):
        tidy(data)
        steps = pending(data, requirements, llm_requirements)
        runtimes = {RUNTIME, RUNTIME_LLM} & set(steps)
        if not steps:
            say("narration is set up; nothing to install")
        else:
            llm_steps = {RUNTIME_LLM, *(m.name for m in LLM_MODELS)} & set(steps)
            refusal = card_refusal(run, llm=llm_requirements is not None and bool(llm_steps))
            if refusal is None and runtimes and tuple(version) != PYTHON:
                refusal = (f"setup needs Python {'.'.join(map(str, PYTHON))}; "
                           f"{python} is {'.'.join(map(str, version))}")
            refusal = refusal or disk_refusal(data, steps, disk_usage)
            if refusal:
                raise SetupError(refusal)
            wheel = pip_wheel() if runtimes else None
            for number, step in enumerate(steps, 1):
                began = clock()
                if step == RUNTIME:
                    say(f"step {number} of {len(steps)}: installing PyTorch and the narration packages")
                    install_runtime(data, python=python, pip_wheel=wheel, requirements=requirements,
                                    run=run, environ=environ)
                elif step == RUNTIME_LLM:
                    say(f"step {number} of {len(steps)}: installing the language model packages")
                    install_runtime(data, python=python, pip_wheel=wheel, requirements=llm_requirements,
                                    run=run, environ=environ, name=RUNTIME_LLM)
                else:
                    model = next(m for m in MODELS + LLM_MODELS if m.name == step)
                    say(f"step {number} of {len(steps)}: downloading {model.repo}")
                    download_model(data, model, python=python, run=run, environ=environ,
                                   path=llm_path(data) if model in LLM_MODELS else None)
                say(f"step {number} of {len(steps)} done in {clock() - began:,.0f} s")
        write_settings(data, python, say, llm=llm_requirements is not None)
    say("narration and speaker attribution are set up" if llm_requirements is not None else "narration is set up")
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
    `settings.Settings`, setup is not needed while it names every model elsewhere.

    With `llm_requirements`, `command` is `setup --llm` and the status is about the language model's
    steps. `writes_narration` is True while a run also installs narration's."""

    def __init__(self, data, command, *, log, requirements=REQUIREMENTS, llm_requirements=None, spawn=None,
                 kill=kill_tree, on_done=None, config=None):
        self.data = data
        self.command = command
        self.log = log
        self.requirements = requirements
        self.llm_requirements = llm_requirements
        self.writes_narration = False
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

    def narration_pending(self):
        """Whether a run would install one of narration's steps. Reads only the records."""
        return bool(pending(self.data, self.requirements))

    def start(self, then=None):
        """Starts a run. `then()` is called after `on_done` when it exits 0. Raises `SetupError`
        while one runs."""
        with self._lock:
            if self._process is not None:
                raise SetupError("setup is already running")
            self.writes_narration = self.llm_requirements is None or self.narration_pending()
            self._process = self._spawn(self.command)
            self._state = "running"
            self._thread = threading.Thread(target=self._watch, args=(self._process, then), name="setup",
                                            daemon=True)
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

    def _watch(self, process, then):
        for line in process.stdout:
            self.log.write(line if line.endswith("\n") else line + "\n")
        code = process.wait()
        process.stdout.close()
        with self._lock:
            stopping = self._state == "stopping"
            self._state = "done" if code == 0 else "stopped" if stopping else "failed"
            self._process = None
        if code == 0:
            for call in (self._on_done, then):
                if call:
                    call()

    def status(self):
        """`needed` is whether a step is to run: one of narration's, or with `llm_requirements` one of
        the language model's."""
        with self._lock:
            state = self._state
        try:
            steps = pending(self.data, self.requirements, self.llm_requirements)
        except OSError:
            steps = []
        models = MODELS if self.llm_requirements is None else LLM_MODELS
        wanted = [s for s in steps
                  if self.llm_requirements is None or s == RUNTIME_LLM or s in {m.name for m in LLM_MODELS}]
        needed = bool(wanted) and not (self.config is not None
                                       and models_set_elsewhere(self.data, self.config, models))
        return {"needed": needed, "pending": steps, "state": state, "folder": self.data,
                "log": self.log.tail()}
