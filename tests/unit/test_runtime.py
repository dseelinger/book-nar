import io
import json
import os
import re
import subprocess
import tempfile
import threading
import unittest
from collections import namedtuple
from unittest import mock

from booknar import cli, jobs, narration, runner, runtime, settings, web
from tests.unit.test_web import FakeRunner, headers

CARD = "NVIDIA GeForce RTX 4070, 581.57, 8.9, 12282\n"
Usage = namedtuple("Usage", "total used free")
PLENTY = Usage(0, 0, 100_000 * 1024 * 1024)


class FakeRun:
    """Stands in for `subprocess.run`: answers `nvidia-smi`, and plays pip and the model download by
    writing files where they would."""

    def __init__(self, card=CARD, pip_code=0, download_code=0):
        self.card = card
        self.pip_code = pip_code
        self.download_code = download_code
        self.commands = []
        self.envs = []

    def __call__(self, command, **kwargs):
        self.commands.append(command)
        self.envs.append(kwargs.get("env"))
        if command[0] == "nvidia-smi":
            if isinstance(self.card, Exception):
                raise self.card
            if isinstance(self.card, tuple):
                return subprocess.CompletedProcess(command, self.card[0], "", self.card[1])
            return subprocess.CompletedProcess(command, 0, self.card, "")
        if "install" in command:
            target = command[command.index("--target") + 1]
            os.makedirs(os.path.join(target, "torch"))
            with open(os.path.join(target, "torch", "__init__.py"), "w"):
                pass
            return subprocess.CompletedProcess(command, self.pip_code)
        if "-c" in command:
            folder = command[-1]
            with open(os.path.join(folder, "model.safetensors"), "w") as f:
                f.write(command[-2])
            return subprocess.CompletedProcess(command, self.download_code)
        raise AssertionError(f"unexpected command {command}")

    def kinds(self):
        def kind(c):
            if c[0] == "nvidia-smi":
                return "card"
            if "install" in c:
                target = os.path.basename(os.path.dirname(c[c.index("--target") + 1]))
                return "pip" if target == "runtime.tmp" else "pip:" + target.removesuffix(".tmp")
            return "download:" + c[-3]
        return [kind(c) for c in self.commands]


class SetupCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = os.path.join(self.tmp.name, "data")
        self.requirements = os.path.join(self.tmp.name, "requirements.txt")
        self.write_requirements("torch==1 --hash=sha256:" + "a" * 64)
        self.out = io.StringIO()

    def write_requirements(self, text):
        with open(self.requirements, "w", encoding="utf-8") as f:
            f.write(text + "\n")

    def setup(self, run, **kwargs):
        kwargs.setdefault("disk_usage", lambda path: PLENTY)
        kwargs.setdefault("version", (3, 13))
        kwargs.setdefault("pip_wheel", lambda: "C:/py/pip.whl")
        return runtime.setup(self.data, python="C:/py/python.exe", requirements=self.requirements, run=run,
                             environ={}, out=self.out, **kwargs)

    def refusal(self, run, **kwargs):
        with self.assertRaises(runtime.SetupError) as caught:
            self.setup(run, **kwargs)
        self.assertEqual([k for k in run.kinds() if k != "card"], [])
        return str(caught.exception)


class Setup(SetupCase):
    def test_a_first_run_installs_the_runtime_downloads_both_models_and_writes_the_settings(self):
        run = FakeRun()
        self.assertEqual(self.setup(run), 0)
        self.assertEqual(run.kinds(), ["card", "pip", "download:Qwen/Qwen3-TTS-12Hz-1.7B-Base",
                                       "download:Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"])
        self.assertTrue(os.path.isfile(os.path.join(self.data, "runtime", "site-packages", "torch", "__init__.py")))
        self.assertFalse(os.path.exists(os.path.join(self.data, "runtime.tmp")))
        self.assertEqual(runtime.read_record(os.path.join(self.data, "runtime", "installed.json")),
                         {"requirements_sha256": runtime.requirements_sha256(self.requirements)})
        for model in runtime.MODELS:
            self.assertEqual(runtime.read_record(os.path.join(self.data, "models", model.name, "installed.json")),
                             {"repo": model.repo, "revision": model.revision})
        config = settings.Settings(os.path.join(self.data, "settings.json"))
        self.assertEqual(config.python, os.path.normpath("C:/py/python.exe"))
        self.assertEqual(config.base_model, os.path.join(self.data, "models", "Qwen3-TTS-12Hz-1.7B-Base"))
        self.assertEqual(config.design_model, os.path.join(self.data, "models", "Qwen3-TTS-12Hz-1.7B-VoiceDesign"))
        self.assertEqual(config.hf_home, os.path.join(self.data, "hf-home"))
        self.assertFalse(runtime.needed(self.data, self.requirements))

    def test_pip_installs_only_hashed_wheels_without_their_dependencies_into_the_data_folder(self):
        run = FakeRun()
        self.setup(run)
        pip = next(c for c in run.commands if "install" in c)
        self.assertEqual(pip[:4], ["C:/py/python.exe", "-B", "-s", os.path.join("C:/py/pip.whl", "pip")])
        for flag in ("--isolated", "--require-hashes", "--no-deps"):
            self.assertIn(flag, pip)
        self.assertEqual(pip[pip.index("--only-binary") + 1], ":all:")
        self.assertEqual(pip[pip.index("--target") + 1], os.path.join(self.data, "runtime.tmp", "site-packages"))
        self.assertEqual(pip[pip.index("--cache-dir") + 1], os.path.join(self.data, "pip-cache"))
        self.assertEqual(pip[pip.index("-r") + 1], self.requirements)

    def test_the_download_runs_online_with_the_new_runtime_and_the_pinned_revision(self):
        run = FakeRun()
        offline = {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "HF_ENDPOINT": "http://elsewhere",
                   "PYTHONPATH": "C:/other", "PATH": "C:/bin"}
        runtime.setup(self.data, python="C:/py/python.exe", pip_wheel=lambda: "C:/py/pip.whl",
                      requirements=self.requirements, run=run, environ=offline, out=self.out,
                      disk_usage=lambda path: PLENTY, version=(3, 13))
        i = run.kinds().index("download:Qwen/Qwen3-TTS-12Hz-1.7B-Base")
        command, env = run.commands[i], run.envs[i]
        self.assertEqual(command[:4], ["C:/py/python.exe", "-B", "-s", "-c"])
        self.assertEqual(command[-4:], [json.dumps([os.path.join(self.data, "runtime", "site-packages")]),
                                        "Qwen/Qwen3-TTS-12Hz-1.7B-Base", "fd4b254389122332181a7c3db7f27e918eec64e3",
                                        os.path.join(self.data, "models", "Qwen3-TTS-12Hz-1.7B-Base")])
        for name in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_ENDPOINT", "PYTHONPATH"):
            self.assertNotIn(name, env)
        self.assertEqual(env["HF_HOME"], os.path.join(self.data, "hf-home"))
        self.assertEqual(env["PYTHONDONTWRITEBYTECODE"], "1")
        self.assertEqual(env["PATH"], "C:/bin")
        self.assertNotIn("HF_HUB_OFFLINE", run.envs[run.kinds().index("pip")])

    def test_a_rerun_with_every_step_recorded_runs_nothing(self):
        self.setup(FakeRun())
        settings_file = os.path.join(self.data, "settings.json")
        written = os.path.getmtime(settings_file)
        run = FakeRun()
        self.assertEqual(self.setup(run), 0)
        self.assertEqual(run.commands, [])
        self.assertEqual(os.path.getmtime(settings_file), written)
        self.assertIn("nothing to install", self.out.getvalue())

    def test_a_changed_requirements_hash_reinstalls_the_runtime_and_leaves_the_models_alone(self):
        self.setup(FakeRun())
        model = os.path.join(self.data, "models", "Qwen3-TTS-12Hz-1.7B-Base", "model.safetensors")
        before = os.path.getmtime(model)
        self.write_requirements("torch==2 --hash=sha256:" + "b" * 64)
        self.assertTrue(runtime.needed(self.data, self.requirements))
        run = FakeRun()
        self.setup(run)
        self.assertEqual(run.kinds(), ["card", "pip"])
        self.assertEqual(runtime.read_record(os.path.join(self.data, "runtime", "installed.json")),
                         {"requirements_sha256": runtime.requirements_sha256(self.requirements)})
        self.assertEqual(os.path.getmtime(model), before)
        self.assertFalse(os.path.exists(os.path.join(self.data, "runtime.old")))

    def test_the_requirements_with_crlf_line_endings_need_no_reinstall(self):
        text = b"--only-binary :all:\ntorch==1 --hash=sha256:" + b"a" * 64 + b"\n"
        with open(self.requirements, "wb") as f:
            f.write(text)
        self.setup(FakeRun())
        with open(self.requirements, "wb") as f:
            f.write(text.replace(b"\n", b"\r\n"))
        run = FakeRun()
        self.setup(run)
        self.assertEqual(run.commands, [])

    def test_a_changed_model_revision_downloads_that_model_alone(self):
        self.setup(FakeRun())
        record = os.path.join(self.data, "models", "Qwen3-TTS-12Hz-1.7B-VoiceDesign", "installed.json")
        with open(record, "w") as f:
            json.dump({"repo": "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign", "revision": "0" * 40}, f)
        run = FakeRun()
        self.setup(run)
        self.assertEqual(run.kinds(), ["card", "download:Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"])

    def test_a_failed_install_leaves_no_runtime_folder_and_no_record(self):
        with self.assertRaises(runtime.SetupError):
            self.setup(FakeRun(pip_code=1))
        for name in ("runtime", "runtime.tmp", "tmp"):
            self.assertFalse(os.path.exists(os.path.join(self.data, name)), name)
        self.assertFalse(os.path.exists(os.path.join(self.data, "settings.json")))

    def test_a_failed_reinstall_keeps_the_installed_runtime_and_its_record(self):
        self.setup(FakeRun())
        record = os.path.join(self.data, "runtime", "installed.json")
        old = runtime.read_record(record)
        self.write_requirements("torch==2 --hash=sha256:" + "b" * 64)
        with self.assertRaises(runtime.SetupError):
            self.setup(FakeRun(pip_code=1))
        self.assertEqual(runtime.read_record(record), old)
        self.assertTrue(os.path.isfile(os.path.join(self.data, "runtime", "site-packages", "torch", "__init__.py")))
        self.assertFalse(os.path.exists(os.path.join(self.data, "runtime.tmp")))

    def test_a_failed_download_records_nothing_and_the_rerun_downloads_only_that_model(self):
        run = FakeRun(download_code=1)
        with self.assertRaises(runtime.SetupError):
            self.setup(run)
        self.assertEqual(runtime.pending(self.data, self.requirements),
                         ["Qwen3-TTS-12Hz-1.7B-Base", "Qwen3-TTS-12Hz-1.7B-VoiceDesign"])
        run = FakeRun()
        self.setup(run)
        self.assertEqual(run.kinds(), ["card", "download:Qwen/Qwen3-TTS-12Hz-1.7B-Base",
                                       "download:Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"])

    def test_a_run_killed_between_the_renames_gets_its_runtime_back(self):
        self.setup(FakeRun())
        runtime_dir = os.path.join(self.data, "runtime")
        os.replace(runtime_dir, runtime_dir + ".old")
        os.makedirs(os.path.join(runtime_dir + ".tmp", "site-packages"))
        run = FakeRun()
        self.setup(run)
        self.assertEqual(run.commands, [])
        self.assertFalse(os.path.exists(runtime_dir + ".old"))
        self.assertFalse(os.path.exists(runtime_dir + ".tmp"))

    def test_the_settings_keep_their_other_keys(self):
        os.makedirs(self.data)
        with open(os.path.join(self.data, "settings.json"), "w") as f:
            json.dump({"books": "D:/Books", "guarded_programs": [], "python": "old"}, f)
        self.setup(FakeRun())
        with open(os.path.join(self.data, "settings.json")) as f:
            data = json.load(f)
        self.assertEqual(data["books"], "D:/Books")
        self.assertEqual(data["guarded_programs"], [])
        self.assertEqual(data["python"], "C:/py/python.exe")

    def test_a_second_setup_on_the_same_folder_is_refused(self):
        os.makedirs(self.data)
        with narration.locked(os.path.join(self.data, "setup.lock"), lambda who: who):
            with self.assertRaises(narration.Held):
                self.setup(FakeRun())

    def test_no_nvidia_smi_is_refused(self):
        self.assertIn("no NVIDIA card found", self.refusal(FakeRun(card=FileNotFoundError("nvidia-smi"))))

    def test_nvidia_smi_failing_is_refused_with_its_message(self):
        message = self.refusal(FakeRun(card=(9, "NVIDIA-SMI has failed")))
        self.assertIn("no NVIDIA card found", message)
        self.assertIn("NVIDIA-SMI has failed", message)

    def test_a_card_below_compute_capability_7_5_is_refused(self):
        message = self.refusal(FakeRun(card="Tesla V100, 581.57, 7.0, 16384\n"))
        self.assertEqual(message, "Tesla V100 has compute capability 7.0; narration needs 7.5 or later")

    def test_a_driver_older_than_580_is_refused(self):
        message = self.refusal(FakeRun(card="NVIDIA GeForce RTX 4070, 576.88, 8.9, 12282\n"))
        self.assertEqual(message, "NVIDIA GeForce RTX 4070 has driver 576.88; narration needs driver 580 or "
                                  "later for CUDA 13.0. Update the NVIDIA driver")

    def test_a_card_with_less_than_6500_mb_is_refused(self):
        message = self.refusal(FakeRun(card="NVIDIA GeForce RTX 3050, 581.57, 8.6, 6144\n"))
        self.assertEqual(message, "NVIDIA GeForce RTX 3050 has 6,144 MB of memory; narration needs 6,500 MB")

    def test_unreadable_nvidia_smi_output_is_refused(self):
        self.assertIn("cannot read nvidia-smi output", self.refusal(FakeRun(card="N/A\n")))

    def test_too_little_disk_is_refused_before_anything_is_fetched(self):
        message = self.refusal(FakeRun(), disk_usage=lambda path: Usage(0, 0, 10_000 * 1024 * 1024))
        narration_mb = runtime.RUNTIME_MB + sum(runtime.MODEL_MB[m.name] for m in runtime.MODELS)
        self.assertEqual(message, f"10,000 MB free on the drive of {self.data}; setting up narration needs "
                                  f"{narration_mb:,} MB")

    def test_a_python_other_than_3_13_is_refused(self):
        message = self.refusal(FakeRun(), version=(3, 12))
        self.assertEqual(message, "setup needs Python 3.13; C:/py/python.exe is 3.12")

    def test_a_pip_wheel_that_is_refused_stops_setup_before_any_step(self):
        def no_wheel():
            raise runtime.SetupError("no wheel")

        self.assertEqual(self.refusal(FakeRun(), pip_wheel=no_wheel), "no wheel")
        self.assertNotIn("step", self.out.getvalue())
        self.assertEqual(os.listdir(self.data), ["setup.lock"])

    def test_setup_with_the_runtime_installed_does_not_read_the_pip_wheel(self):
        self.setup(FakeRun())
        os.remove(os.path.join(self.data, "models", "Qwen3-TTS-12Hz-1.7B-Base", "installed.json"))
        run = FakeRun()
        self.setup(run, pip_wheel=lambda: self.fail("the pip wheel was read"))
        self.assertEqual(run.kinds(), ["card", "download:Qwen/Qwen3-TTS-12Hz-1.7B-Base"])


GEMMA = "google/gemma-4-12B-it-qat-q4_0-unquantized"
QWEN = ["download:Qwen/Qwen3-TTS-12Hz-1.7B-Base", "download:Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"]


class LlmSetup(SetupCase):
    def setUp(self):
        super().setUp()
        self.llm_requirements = os.path.join(self.tmp.name, "requirements-llm.txt")
        self.write_llm_requirements("transformers==5 --hash=sha256:" + "c" * 64)

    def write_llm_requirements(self, text):
        with open(self.llm_requirements, "w", encoding="utf-8") as f:
            f.write(text + "\n")

    def llm_setup(self, run, **kwargs):
        return self.setup(run, llm_requirements=self.llm_requirements, **kwargs)

    def test_an_empty_folder_gets_both_runtimes_all_three_models_and_the_speakers_model_setting(self):
        run = FakeRun()
        self.assertEqual(self.llm_setup(run), 0)
        self.assertEqual(run.kinds(), ["card", "pip", *QWEN, "pip:runtime-llm", "download:" + GEMMA])
        self.assertEqual(runtime.read_record(os.path.join(self.data, "runtime-llm", "installed.json")),
                         {"requirements_sha256": runtime.requirements_sha256(self.llm_requirements)})
        self.assertTrue(os.path.isfile(os.path.join(self.data, "runtime-llm", "site-packages", "torch",
                                                    "__init__.py")))
        folder = os.path.join(self.data, "models", "gemma-4-12B-it-qat-q4_0-unquantized")
        self.assertEqual(runtime.read_record(os.path.join(folder, "installed.json")),
                         {"repo": GEMMA, "revision": "b6ed86275a6a5735884e208bfed95b445a684ca2"})
        config = settings.Settings(os.path.join(self.data, "settings.json"))
        self.assertEqual(config.speakers_model, folder)
        self.assertEqual(config.base_model, os.path.join(self.data, "models", "Qwen3-TTS-12Hz-1.7B-Base"))
        self.assertEqual(runtime.pending(self.data, self.requirements, self.llm_requirements), [])
        self.assertIn("narration and speaker attribution are set up", self.out.getvalue())

    def test_a_second_run_skips_every_step(self):
        self.llm_setup(FakeRun())
        run = FakeRun()
        self.llm_setup(run, pip_wheel=lambda: self.fail("the pip wheel was read"))
        self.assertEqual(run.commands, [])
        self.assertIn("nothing to install", self.out.getvalue())

    def test_a_changed_llm_requirements_file_reinstalls_only_the_llm_runtime(self):
        self.llm_setup(FakeRun())
        narration_record = runtime.read_record(os.path.join(self.data, "runtime", "installed.json"))
        self.write_llm_requirements("transformers==6 --hash=sha256:" + "d" * 64)
        run = FakeRun()
        self.llm_setup(run)
        self.assertEqual(run.kinds(), ["card", "pip:runtime-llm"])
        self.assertEqual(runtime.read_record(os.path.join(self.data, "runtime-llm", "installed.json")),
                         {"requirements_sha256": runtime.requirements_sha256(self.llm_requirements)})
        self.assertEqual(runtime.read_record(os.path.join(self.data, "runtime", "installed.json")), narration_record)
        self.assertFalse(os.path.exists(os.path.join(self.data, "runtime-llm.old")))

    def test_with_narration_set_up_it_installs_only_the_llm_steps(self):
        self.setup(FakeRun())
        run = FakeRun()
        self.llm_setup(run)
        self.assertEqual(run.kinds(), ["card", "pip:runtime-llm", "download:" + GEMMA])

    def test_without_llm_the_llm_steps_are_never_pending_and_speakers_model_is_not_written(self):
        self.setup(FakeRun())
        self.assertEqual(runtime.pending(self.data, self.requirements), [])
        self.assertEqual(runtime.pending(self.data, self.requirements, self.llm_requirements),
                         ["runtime-llm", "gemma-4-12B-it-qat-q4_0-unquantized"])
        run = FakeRun()
        self.setup(run)
        self.assertEqual(run.commands, [])
        self.assertFalse(settings.Settings(os.path.join(self.data, "settings.json")).has("speakers_model"))

    def test_gemma_downloads_with_the_llm_runtime_ahead_of_narrations_and_only_its_weights_and_text(self):
        run = FakeRun()
        self.llm_setup(run)
        command = run.commands[run.kinds().index("download:" + GEMMA)]
        self.assertEqual(command[:4], ["C:/py/python.exe", "-B", "-s", "-c"])
        self.assertEqual(json.loads(command[5]), ["*.json", "*.safetensors", "*.jinja", "*.txt"])
        self.assertEqual(json.loads(command[6]), runtime.llm_path(self.data))
        self.assertEqual(command[-3:], [GEMMA, "b6ed86275a6a5735884e208bfed95b445a684ca2",
                                        os.path.join(self.data, "models", "gemma-4-12B-it-qat-q4_0-unquantized")])
        qwen = run.commands[run.kinds().index(QWEN[0])]
        self.assertIsNone(json.loads(qwen[5]))
        self.assertEqual(json.loads(qwen[6]), [os.path.join(self.data, "runtime", "site-packages")])

    def test_the_llm_path_puts_the_llm_runtime_ahead_of_narrations(self):
        self.assertEqual(runtime.llm_path("D:/data"), [os.path.join("D:/data", "runtime-llm", "site-packages"),
                                                       os.path.join("D:/data", "runtime", "site-packages")])

    def test_too_little_disk_for_the_llm_steps_is_refused_counting_them(self):
        self.setup(FakeRun())
        need = runtime.RUNTIME_LLM_MB + runtime.MODEL_MB["gemma-4-12B-it-qat-q4_0-unquantized"]
        enough_for_narration = Usage(0, 0, 15_000 * 1024 * 1024)
        message = self.refusal(FakeRun(), llm_requirements=self.llm_requirements,
                               disk_usage=lambda path: enough_for_narration)
        self.assertEqual(message, f"15,000 MB free on the drive of {self.data}; setting up speaker attribution "
                                  f"needs {need:,} MB")
        self.assertGreater(need, 22_000)

    def test_a_python_other_than_3_13_is_refused_when_only_the_llm_runtime_is_to_be_installed(self):
        self.setup(FakeRun())
        message = self.refusal(FakeRun(), llm_requirements=self.llm_requirements, version=(3, 12))
        self.assertEqual(message, "setup needs Python 3.13; C:/py/python.exe is 3.12")

    def test_a_run_killed_between_the_renames_gets_its_llm_runtime_back(self):
        self.llm_setup(FakeRun())
        folder = os.path.join(self.data, "runtime-llm")
        os.replace(folder, folder + ".old")
        os.makedirs(os.path.join(folder + ".tmp", "site-packages"))
        run = FakeRun()
        self.llm_setup(run)
        self.assertEqual(run.commands, [])
        self.assertFalse(os.path.exists(folder + ".old"))
        self.assertFalse(os.path.exists(folder + ".tmp"))

    def test_a_failed_llm_install_keeps_narrations_runtime_and_leaves_no_llm_runtime(self):
        self.setup(FakeRun())
        with self.assertRaises(runtime.SetupError):
            self.llm_setup(FakeRun(pip_code=1))
        self.assertFalse(os.path.exists(os.path.join(self.data, "runtime-llm")))
        self.assertFalse(os.path.exists(os.path.join(self.data, "runtime-llm.tmp")))
        self.assertEqual(runtime.pending(self.data, self.requirements), [])


class PipWheel(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.file = os.path.join(self.tmp.name, "settings.json")
        self.wheel = os.path.join(self.tmp.name, "pip.whl")

    def refusal(self, data):
        with self.assertRaises(runtime.SetupError) as caught:
            runtime.pip_wheel_of(settings.Settings(self.file, data=data))
        return str(caught.exception)

    def test_a_missing_pip_wheel_setting_is_refused_naming_the_file_and_the_key(self):
        self.assertEqual(self.refusal({"python": "python"}),
                         f"{self.file}: no \"pip_wheel\" setting; setup runs pip from the wheel it names")

    def test_a_pip_wheel_that_is_not_a_file_is_refused_naming_its_path(self):
        self.assertEqual(self.refusal({"pip_wheel": "pip.whl"}),
                         f"{self.file}: \"pip_wheel\" names {self.wheel}, which is not a file; "
                         f"setup runs pip from that wheel")
        os.makedirs(self.wheel)
        self.assertIn("which is not a file", self.refusal({"pip_wheel": "pip.whl"}))

    def test_a_pip_wheel_that_is_a_file_is_returned(self):
        with open(self.wheel, "w"):
            pass
        config = settings.Settings(self.file, data={"pip_wheel": "pip.whl"})
        self.assertEqual(runtime.pip_wheel_of(config), self.wheel)


class Requirements(unittest.TestCase):
    def test_every_package_is_pinned_to_one_sha256_and_torch_comes_from_the_cu130_index(self):
        with open(runtime.REQUIREMENTS, encoding="utf-8") as f:
            lines = [line.strip() for line in f if line.strip() and not line.startswith("#")]
        options = [line for line in lines if line.startswith("--")]
        self.assertEqual(options, ["--index-url https://pypi.org/simple", "--only-binary :all:"])
        pins = [line for line in lines if not line.startswith("--")]
        names = set()
        for line in pins:
            with self.subTest(line=line):
                m = re.fullmatch(r"([a-z0-9-]+)(==\S+| @ https://download\.pytorch\.org/whl/cu130/\S+\.whl)"
                                 r" --hash=sha256:[0-9a-f]{64}", line)
                self.assertIsNotNone(m)
                names.add(m.group(1))
                self.assertEqual(" @ " in line, m.group(1) in ("torch", "torchaudio"))
        self.assertEqual(len(names), len(pins))
        self.assertTrue({"qwen-tts", "torch", "torchaudio", "soundfile", "librosa", "huggingface-hub"} <= names)
        self.assertFalse({"gradio", "onnxruntime", "sox"} & names)

    @staticmethod
    def pins(path):
        with open(path, encoding="utf-8") as f:
            lines = [line.strip() for line in f if line.strip() and not line.startswith("#")]
        return lines, {re.match(r"[a-z0-9-]+", line).group(0): line.split()[0].partition("==")[2]
                       for line in lines if not line.startswith("--")}

    def test_the_llm_runtime_pins_only_what_narrations_lacks_or_pins_otherwise_each_to_one_sha256(self):
        lines, llm = self.pins(runtime.REQUIREMENTS_LLM)
        _, narration = self.pins(runtime.REQUIREMENTS)
        self.assertEqual([line for line in lines if line.startswith("--")],
                         ["--index-url https://pypi.org/simple", "--only-binary :all:"])
        pins = [line for line in lines if not line.startswith("--")]
        for line in pins:
            with self.subTest(line=line):
                self.assertRegex(line, r"\A[a-z0-9-]+==\S+ --hash=sha256:[0-9a-f]{64}\Z")
        self.assertEqual(len(llm), len(pins))
        for name, version in llm.items():
            with self.subTest(name=name):
                self.assertNotEqual(narration.get(name), version)
        self.assertEqual({k: llm[k] for k in ("transformers", "huggingface-hub", "tokenizers", "kernels",
                                              "bitsandbytes")},
                         {"transformers": "5.27.0", "huggingface-hub": "2.6.0", "tokenizers": "0.23.3",
                          "kernels": "0.19.1", "bitsandbytes": "0.50.2"})
        self.assertFalse({"torch", "torchaudio", "compressed-tensors"} & set(llm))


class FakeProcess:
    def __init__(self, lines, code=0):
        self.stdout = io.StringIO("".join(line + "\n" for line in lines))
        self.code = code
        self.pid = 4242
        self.released = threading.Event()

    def wait(self):
        self.released.wait(5)
        return self.code

    def poll(self):
        return self.code if self.released.is_set() else None


class Job(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.requirements = os.path.join(self.tmp.name, "requirements.txt")
        with open(self.requirements, "w") as f:
            f.write("x==1 --hash=sha256:" + "a" * 64 + "\n")
        self.killed = []
        self.done = []

    def job(self, process, config=None):
        self.process = process
        return runtime.SetupJob(self.tmp.name, ["setup"], log=runner.Log(), requirements=self.requirements,
                                spawn=lambda command: process, kill=self.kill, on_done=lambda: self.done.append(1),
                                config=config)

    def settings(self, **models):
        """Settings in the data folder that name `models`. A folder under `elsewhere` is created."""
        for folder in models.values():
            if folder.startswith("elsewhere"):
                os.makedirs(os.path.join(self.tmp.name, folder), exist_ok=True)
        return settings.Settings(os.path.join(self.tmp.name, "settings.json"), data={"python": "python", **models})

    def kill(self, process):
        self.killed.append(process.pid)
        process.code = 1
        process.released.set()

    def record_everything(self):
        os.makedirs(os.path.join(self.tmp.name, "runtime"))
        with open(os.path.join(self.tmp.name, "runtime", "installed.json"), "w") as f:
            json.dump({"requirements_sha256": runtime.requirements_sha256(self.requirements)}, f)
        for model in runtime.MODELS:
            folder = os.path.join(self.tmp.name, "models", model.name)
            os.makedirs(folder)
            with open(os.path.join(folder, "installed.json"), "w") as f:
                json.dump({"repo": model.repo, "revision": model.revision}, f)

    def test_the_panel_shows_while_a_record_is_missing(self):
        job = self.job(FakeProcess([]))
        self.assertTrue(job.status()["needed"])
        self.record_everything()
        os.remove(os.path.join(self.tmp.name, "models", "Qwen3-TTS-12Hz-1.7B-Base", "installed.json"))
        self.assertEqual(job.status()["pending"], ["Qwen3-TTS-12Hz-1.7B-Base"])

    def test_the_panel_does_not_show_when_every_step_is_recorded(self):
        self.record_everything()
        self.assertFalse(self.job(FakeProcess([])).status()["needed"])

    def test_the_panel_never_counts_the_llm_steps(self):
        self.record_everything()
        status = self.job(FakeProcess([])).status()
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "runtime-llm")))
        self.assertEqual(status["pending"], [])
        self.assertFalse(status["needed"])

    def test_the_panel_does_not_show_when_the_settings_name_both_models_elsewhere(self):
        config = self.settings(base_model="elsewhere/base", design_model="elsewhere/design")
        status = self.job(FakeProcess([]), config).status()
        self.assertFalse(status["needed"])
        self.assertEqual(len(status["pending"]), 3)

    def test_the_panel_shows_when_only_one_model_is_named_elsewhere(self):
        for key in ("base_model", "design_model"):
            with self.subTest(key=key):
                config = self.settings(**{key: "elsewhere/model"})
                self.assertTrue(self.job(FakeProcess([]), config).status()["needed"])

    def test_the_panel_shows_when_a_named_model_folder_does_not_exist(self):
        config = self.settings(base_model="elsewhere/base", design_model="missing/design")
        self.assertTrue(self.job(FakeProcess([]), config).status()["needed"])

    def test_the_panel_shows_when_the_settings_cannot_be_read(self):
        file = os.path.join(self.tmp.name, "settings.json")
        with open(file, "w") as f:
            f.write("{")
        self.assertTrue(self.job(FakeProcess([]), settings.Settings(file)).status()["needed"])

    def test_the_records_decide_when_the_settings_name_the_folders_setup_installs(self):
        self.record_everything()
        models = os.path.join(self.tmp.name, "models")
        config = self.settings(base_model="models/Qwen3-TTS-12Hz-1.7B-Base",
                               design_model=os.path.join(models, "Qwen3-TTS-12Hz-1.7B-VoiceDesign"))
        job = self.job(FakeProcess([]), config)
        self.assertFalse(job.status()["needed"])
        with open(os.path.join(models, "Qwen3-TTS-12Hz-1.7B-Base", "installed.json"), "w") as f:
            json.dump({"repo": "Qwen/Qwen3-TTS-12Hz-1.7B-Base", "revision": "0" * 40}, f)
        self.assertEqual(job.status()["pending"], ["Qwen3-TTS-12Hz-1.7B-Base"])
        self.assertTrue(job.status()["needed"])
        os.remove(os.path.join(self.tmp.name, "runtime", "installed.json"))
        self.assertTrue(job.status()["needed"])

    def test_its_output_is_kept_and_a_run_that_exits_0_reloads_the_settings(self):
        process = FakeProcess(["step 1 of 3: installing", "narration is set up"])
        job = self.job(process)
        job.start()
        process.released.set()
        job.wait(5)
        self.assertEqual(job.status()["state"], "done")
        self.assertEqual(job.status()["log"], ["step 1 of 3: installing", "narration is set up"])
        self.assertEqual(self.done, [1])

    def test_stop_kills_the_process_tree_and_a_second_start_is_refused_meanwhile(self):
        process = FakeProcess(["step 1 of 3: installing"])
        job = self.job(process)
        job.start()
        with self.assertRaises(runtime.SetupError):
            job.start()
        job.stop()
        job.wait(5)
        self.assertEqual(self.killed, [4242])
        self.assertEqual(job.status()["state"], "stopped")
        self.assertFalse(job.running)
        self.assertEqual(self.done, [])


class Page(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.runner = FakeRunner(jobs.Queue(os.path.join(self.tmp.name, "books")))
        self.process = FakeProcess(["working"])
        self.addCleanup(self.process.released.set)
        self.setup = runtime.SetupJob(self.tmp.name, ["setup"], log=runner.Log(), spawn=lambda c: self.process,
                                      kill=lambda p: p.released.set())
        self.api = web.Api(self.runner, setup=self.setup)

    def post(self, path, body=None):
        h = headers(Host="127.0.0.1:8470", Content_Type="application/json")
        status, _, reply, _ = self.api.handle("POST", path, h, json.dumps(body or {}).encode())
        return status, reply.decode()

    def test_the_status_says_whether_setup_is_needed(self):
        h = headers(Host="127.0.0.1:8470")
        status, _, reply, _ = self.api.handle("GET", "/api/status", h)
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(reply)["setup"]["needed"])

    def test_setup_is_refused_while_the_queue_is_started(self):
        self.runner.queue.set_running(True)
        status, reply = self.post("/api/setup")
        self.assertEqual(status, 409)
        self.assertFalse(self.setup.running)

    def test_the_queue_cannot_start_while_setup_runs(self):
        self.assertEqual(self.post("/api/setup")[0], 202)
        for path in ("/api/start", "/api/narrate", "/api/voice/design"):
            with self.subTest(path=path):
                self.assertEqual(self.post(path, {"book": "moby-dick"})[0], 409)
        self.assertEqual(self.runner.calls, [])
        self.assertEqual(self.post("/api/setup")[0], 409)
        self.assertEqual(self.post("/api/setup/stop")[0], 200)
        self.setup.wait(5)
        self.assertFalse(self.setup.running)


class Command(unittest.TestCase):
    def test_setup_takes_the_data_folder(self):
        args = cli.parser().parse_args(["setup", "--data", "D:/book-nar"])
        self.assertEqual(args.data, "D:/book-nar")

    def test_setup_takes_the_pip_wheel_from_the_settings_and_prints_its_refusal(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = os.path.join(tmp, "settings.json")
            with open(file, "w") as f:
                json.dump({"python": "python"}, f)
            args = cli.parser().parse_args(["--settings", file, "setup", "--data", tmp])
            err = io.StringIO()
            with mock.patch.object(runtime, "setup", lambda data, pip_wheel, **kwargs: pip_wheel()), \
                    mock.patch("sys.stderr", err):
                self.assertEqual(cli.run_setup(args), 1)
            self.assertEqual(err.getvalue(), f"booknar: {file}: no \"pip_wheel\" setting; "
                                             f"setup runs pip from the wheel it names\n")
        self.assertIs(args.run, cli.run_setup)

    def test_setup_with_llm_passes_the_llm_requirements_and_without_it_none(self):
        for argv, expected in (([], None), (["--llm"], runtime.REQUIREMENTS_LLM)):
            with self.subTest(argv=argv):
                args = cli.parser().parse_args(["setup", "--data", "D:/book-nar", *argv])
                calls = []
                with mock.patch.object(runtime, "setup", lambda data, **kwargs: calls.append(kwargs) or 0):
                    self.assertEqual(cli.run_setup(args), 0)
                self.assertEqual(calls[0]["llm_requirements"], expected)

    def test_settings_update_writes_every_key_once_and_reload_reads_the_file_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            with open(path, "w") as f:
                json.dump({"books": "B", "python": "venv/old"}, f)
            config = settings.Settings(path)
            self.assertEqual(config.python, os.path.join(tmp, "venv", "old"))
            config.update({"python": "venv/new", "pip_wheel": "pip.whl"})
            self.assertEqual(config.python, os.path.join(tmp, "venv", "old"))
            config.reload()
            self.assertEqual(config.python, os.path.join(tmp, "venv", "new"))
            self.assertEqual(config.pip_wheel, os.path.join(tmp, "pip.whl"))
            self.assertEqual(config.books, os.path.join(tmp, "B"))


if __name__ == "__main__":
    unittest.main()
