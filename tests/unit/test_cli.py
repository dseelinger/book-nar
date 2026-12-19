import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

from booknar import cli, guard, home, narration


class Imports(unittest.TestCase):
    def test_the_cli_loads_no_audio_or_model_library(self):
        import booknar.book  # noqa: F401
        import booknar.clips  # noqa: F401
        import booknar.encode  # noqa: F401
        import booknar.engine  # noqa: F401
        import booknar.gpu  # noqa: F401
        import booknar.guard  # noqa: F401
        import booknar.jobs  # noqa: F401
        import booknar.manifest  # noqa: F401
        import booknar.narration  # noqa: F401
        import booknar.narrator  # noqa: F401
        import booknar.runner  # noqa: F401
        import booknar.speakers  # noqa: F401
        import booknar.speakers_worker  # noqa: F401
        import booknar.supervisor  # noqa: F401
        import booknar.web  # noqa: F401
        import booknar.worker  # noqa: F401
        for name in ("torch", "numpy", "soundfile", "qwen_tts", "transformers"):
            self.assertNotIn(name, sys.modules)

    def test_serve_listens_on_localhost_port_8470_unless_told_otherwise(self):
        args = cli.parser().parse_args(["serve"])
        self.assertEqual((args.host, args.port, args.run), ("127.0.0.1", 8470, cli.run_serve))
        args = cli.parser().parse_args(["serve", "--host", "100.64.1.2", "--port", "9000"])
        self.assertEqual((args.host, args.port), ("100.64.1.2", 9000))


class Commands(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.chapters = os.path.join(self.tmp.name, "chapters.json")
        with open(self.chapters, "w", encoding="utf-8") as f:
            json.dump({"frontMatter": True, "chapters": [{"index": 0, "title": "T", "paragraphs": [["One two."]]}]}, f)
        self.wav = os.path.join(self.tmp.name, "n.wav")
        with open(self.wav, "wb") as f:
            f.write(b"RIFF\x04\x00\x00\x00WAVE")
        self.book_dir = os.path.join(self.tmp.name, "book")
        self.settings = os.path.join(self.tmp.name, "settings.json")
        self.addCleanup(home.use, home.use(os.path.join(self.tmp.name, "state")))  # the settings' default
        self.write_settings(python="python.exe", base_model="Qwen3-TTS-12Hz-1.7B-Base", design_model="VoiceDesign")

    def write_settings(self, **values):
        with open(self.settings, "w", encoding="utf-8") as f:
            json.dump(values, f)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["--settings", self.settings, *argv])
        return code, out.getvalue(), err.getvalue()

    def test_import_then_voice_import_write_both_files(self):
        code, out, _ = self.run_cli("import", self.chapters, "--book", self.book_dir, "--title", "T",
                                    "--author", "A", "--source", "S")
        self.assertEqual(code, 0)
        self.assertIn("1 chapters, 1 sentences, 2 words", out)
        code, _, _ = self.run_cli("voice", "import", "--book", self.book_dir, "--wav", self.wav,
                                  "--ref-text", "Hello there.", "--description", "Warm.", "--seed", "7",
                                  "--model", "VoiceDesign")
        self.assertEqual(code, 0)
        with open(os.path.join(self.book_dir, "narrator", "narrator.json"), encoding="utf-8") as f:
            record = json.load(f)
        self.assertEqual((record["ref_text"], record["seed"]), ("Hello there.", 7))

    def test_a_refused_import_exits_one_with_a_message(self):
        code, _, err = self.run_cli("voice", "import", "--book", self.book_dir, "--wav", self.wav,
                                    "--ref-text", "Hi.", "--description", "d", "--seed", "1", "--model", "m")
        self.assertEqual(code, 1)
        self.assertIn("import the book first", err)

    def test_narrate_with_on_elite_stop_exits_three_while_elite_runs(self):
        self.run_cli("import", self.chapters, "--book", self.book_dir, "--title", "T", "--author", "A",
                     "--source", "S")
        self.run_cli("voice", "import", "--book", self.book_dir, "--wav", self.wav, "--ref-text", "Hi.",
                     "--description", "d", "--seed", "1", "--model", "m")
        with mock.patch("booknar.guard.running", return_value=[guard.ELITE]) as running:
            code, _, err = self.run_cli("narrate", "--book", self.book_dir, "--chapters", "0",
                                        "--on-elite", "stop")
        self.assertEqual(code, 3)
        self.assertIn("EliteDangerous64.exe is running", err)
        running.assert_called_with([guard.ELITE])
        self.assertFalse(os.path.exists(narration.work_dir(self.book_dir)))

    def test_speakers_runs_the_speakers_worker_from_the_settings_folder_under_supervise(self):
        self.write_settings(python="python.exe", speakers_model="models/gemma", guarded_programs=["a.exe"])
        with mock.patch("booknar.supervisor.supervise", return_value=0) as supervise:
            code, _, _ = self.run_cli("speakers", "--book", self.book_dir, "--chapters", "2", "--again",
                                      "--on-elite", "stop")
        self.assertEqual(code, 0)
        (command,), kw = supervise.call_args
        data = os.path.dirname(self.settings)
        self.assertEqual(command[:5], ["python.exe", "-B", "-S", "-m", "booknar.speakers_worker"])
        self.assertEqual(command[command.index("--model") + 1], os.path.join(data, "models", "gemma"))
        self.assertEqual(json.loads(command[command.index("--path") + 1]),
                         [os.path.join(data, "runtime-llm", "site-packages"), os.path.join(data, "runtime", "site-packages")])
        self.assertEqual(command[command.index("--chapters") + 1], "2")
        self.assertIn("--again", command)
        self.assertEqual((kw["min_free_mb"], kw["need_for"], kw["on_elite"], kw["unit"]),
                         (12600, "speaker attribution", "stop", "chapters"))
        self.assertIsNone(kw["held"]())

    def test_speakers_runs_the_install_that_speakers_setup_names(self):
        data = os.path.join(os.path.dirname(self.settings), "llm")
        os.makedirs(data)
        with open(os.path.join(data, "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"python": "llm-python.exe", "speakers_model": "models/gemma"}, f)
        self.write_settings(python="python.exe", speakers_setup="llm", guarded_programs=["a.exe"])
        with mock.patch("booknar.supervisor.supervise", return_value=0) as supervise:
            code, _, _ = self.run_cli("speakers", "--book", self.book_dir)
        self.assertEqual(code, 0)
        (command,), _ = supervise.call_args
        self.assertEqual(command[0], "llm-python.exe")
        self.assertEqual(command[command.index("--model") + 1], os.path.join(data, "models", "gemma"))
        self.assertEqual(json.loads(command[command.index("--path") + 1]),
                         [os.path.join(data, "runtime-llm", "site-packages"),
                          os.path.join(data, "runtime", "site-packages")])
        self.assertEqual(command[command.index("--guarded") + 1], '["a.exe"]')

    def test_speakers_with_on_elite_stop_exits_three_while_elite_runs(self):
        self.write_settings(python="python.exe", speakers_model="models/gemma")
        with mock.patch("booknar.guard.running", return_value=[guard.ELITE]), \
                mock.patch("booknar.supervisor.start_process") as start:
            code, _, err = self.run_cli("speakers", "--book", self.book_dir, "--on-elite", "stop")
        self.assertEqual(code, 3)
        self.assertIn("EliteDangerous64.exe is running", err)
        start.assert_not_called()

    def test_speakers_without_a_speakers_model_setting_exits_one_naming_the_key(self):
        code, _, err = self.run_cli("speakers", "--book", self.book_dir)
        self.assertEqual(code, 1)
        self.assertIn('no "speakers_model" setting', err)

    def test_narrate_refuses_a_bad_chapter_list_before_starting_anything(self):
        with mock.patch("booknar.guard.running") as elite:
            code, _, err = self.run_cli("narrate", "--book", self.book_dir, "--chapters", "x")
        self.assertEqual(code, 1)
        self.assertIn("not a chapter number", err)
        elite.assert_not_called()

    def import_book(self):
        self.run_cli("import", self.chapters, "--book", self.book_dir, "--title", "T", "--author", "A",
                     "--source", "S")
        self.run_cli("voice", "import", "--book", self.book_dir, "--wav", self.wav, "--ref-text", "Hi.",
                     "--description", "d", "--seed", "1", "--model", "m")

    def test_manifest_lists_every_chapter_as_incomplete_before_any_is_encoded(self):
        self.import_book()
        code, out, _ = self.run_cli("manifest", "--book", self.book_dir, "--model", os.path.join("models", "Base", ""))
        self.assertEqual(code, 0)
        self.assertIn("0 of 1 chapters complete", out)
        with open(os.path.join(self.book_dir, "manifest.json"), encoding="utf-8") as f:
            m = json.load(f)
        self.assertEqual(m["narrator"]["model"], "Base")
        self.assertFalse(m["chapters"][0]["complete"])

    def test_encode_with_nothing_finished_runs_no_ffmpeg_and_writes_the_manifest(self):
        self.import_book()
        with mock.patch("booknar.encode.run_ffmpeg") as ffmpeg:
            code, out, _ = self.run_cli("encode", "--book", self.book_dir, "--chapters", "0")
        self.assertEqual(code, 0)
        ffmpeg.assert_not_called()
        self.assertTrue(os.path.isfile(os.path.join(self.book_dir, "manifest.json")))

    def test_narrate_without_a_settings_file_exits_one_naming_the_file_and_the_key(self):
        self.import_book()
        os.remove(self.settings)
        with mock.patch("booknar.guard.running") as running:
            code, _, err = self.run_cli("narrate", "--book", self.book_dir)
        self.assertEqual(code, 1)
        self.assertIn(f'{self.settings}: not found; it must name "', err)
        running.assert_not_called()

    def test_narrate_without_a_python_setting_exits_one_naming_the_file_and_the_key(self):
        self.import_book()
        self.write_settings(base_model="m", design_model="d")
        with mock.patch("booknar.guard.running") as running:
            code, _, err = self.run_cli("narrate", "--book", self.book_dir)
        self.assertEqual(code, 1)
        self.assertIn(f'booknar: {self.settings}: no "python" setting', err)
        running.assert_not_called()

    def test_manifest_and_encode_need_no_settings_file(self):
        self.import_book()
        os.remove(self.settings)
        code, _, err = self.run_cli("manifest", "--book", self.book_dir)
        self.assertEqual((code, err), (0, ""))
        with open(os.path.join(self.book_dir, "manifest.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["narrator"]["model"], "Qwen3-TTS-12Hz-1.7B-Base")
        with mock.patch("booknar.encode.run_ffmpeg") as ffmpeg:
            code, _, err = self.run_cli("encode", "--book", self.book_dir)
        self.assertEqual((code, err), (0, ""))
        ffmpeg.assert_not_called()

    def test_the_manifest_names_the_settings_base_model_folder(self):
        self.import_book()
        self.write_settings(base_model=os.path.join("models", "Qwen3-TTS-Other"))
        self.run_cli("manifest", "--book", self.book_dir)
        with open(os.path.join(self.book_dir, "manifest.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["narrator"]["model"], "Qwen3-TTS-Other")

    def test_encode_without_a_book_exits_one(self):
        code, _, err = self.run_cli("encode", "--book", self.book_dir)
        self.assertEqual(code, 1)
        self.assertIn("import the book first", err)


if __name__ == "__main__":
    unittest.main()
