import hashlib
import importlib.util
import json
import ntpath
import os
import re
import subprocess
import tempfile
import unittest
import zipfile
from unittest import mock

from booknar import desktop, inno, narration, runtime, settings, web

ROOT = settings.REPO
ISS = os.path.join(ROOT, "installer", "book-nar.iss")


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, "tools", file))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


builder = load("build_installer", "build-installer.py")
release = load("release", "release.py")

ENCODERS = (" A....D aac                  AAC (Advanced Audio Coding)\n"
            " A..... libopus              libopus Opus (codec opus)\n"
            " A..... libmp3lame           libmp3lame MP3 (MPEG audio layer 3) (codec mp3)\n")


def iss_define(name):
    with open(ISS, encoding="utf-8") as f:
        return re.search(rf'^#define {name} "([^"]*)"', f.read(), re.M).group(1)


class Build(unittest.TestCase):
    """`build` with the downloads, ffmpeg, the Python and ISCC faked."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.sources = os.path.join(self.root, "sources")
        os.makedirs(self.sources)
        with open(os.path.join(self.root, "LICENSE"), "w") as f:
            f.write("MIT")
        os.makedirs(os.path.join(self.root, "installer"))
        with open(os.path.join(self.root, "installer", "requirements.txt"), "w") as f:
            f.write("numpy==2.5.5\n")
        os.makedirs(os.path.join(self.root, "booknar", "__pycache__"))
        with open(os.path.join(self.root, "booknar", "__init__.py"), "w") as f:
            f.write("")
        self.pins = (
            self.pin(builder.PYTHON, {"python.exe": b"exe", "python313._pth": b"python313.zip\n.\n"}),
            self.pin(builder.PIP, None),
            self.pin(builder.FFMPEG, {"ffmpeg-x/LICENSE.txt": b"LGPL", "ffmpeg-x/bin/": b"",
                                      "ffmpeg-x/bin/ffmpeg.exe": b"exe", "ffmpeg-x/bin/avcodec-63.dll": b"dll",
                                      "ffmpeg-x/bin/ffplay.exe": b"exe", "ffmpeg-x/include/x.h": b""}),
        )
        self.encoders = ENCODERS
        self.commands = []
        self.downloaded = []

    def pin(self, pin, members):
        path = os.path.join(self.sources, pin.name)
        if members is None:
            with open(path, "wb") as f:
                f.write(b"wheel")
        else:
            with zipfile.ZipFile(path, "w") as z:
                for name, data in members.items():
                    z.writestr(name, data)
        with open(path, "rb") as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        return pin._replace(url=path, sha256=digest)

    def download(self, url, path):
        self.downloaded.append(url)
        with open(url, "rb") as src, open(path, "wb") as out:
            out.write(src.read())

    def run_fake(self, command, **kwargs):
        self.commands.append(command)
        if command[0].endswith("ffmpeg.exe"):
            return subprocess.CompletedProcess(command, 0, self.encoders, "")
        if command[0] == "ISCC.exe":
            version = next(a for a in command if a.startswith("/DVersion=")).split("=", 1)[1]
            out = next(a for a in command if a.startswith("/O"))[2:]
            open(os.path.join(out, f"book-nar-setup-{version}.exe"), "wb").close()
        return subprocess.CompletedProcess(command, 0, "", "")

    def build(self):
        return builder.build("1.2.3", root=self.root, pins=self.pins, iscc="ISCC.exe", download=self.download,
                             run=self.run_fake)

    def installer_folder(self):
        return os.path.join(self.root, "build", "installer")

    def test_a_download_whose_sha256_does_not_match_is_refused_and_nothing_is_written(self):
        self.pins = (self.pins[0], self.pins[1]._replace(sha256="0" * 64), self.pins[2])
        with self.assertRaisesRegex(builder.BuildError, "SHA-256"):
            self.build()
        self.assertFalse(os.path.exists(self.installer_folder()))
        self.assertFalse(os.path.exists(self.installer_folder() + ".tmp"))
        self.assertEqual(os.listdir(os.path.join(self.root, "build", "downloads")), [builder.PYTHON.name])
        self.assertEqual(self.commands, [])

    def test_an_ffmpeg_build_without_libopus_is_refused(self):
        self.encoders = ENCODERS.splitlines()[0] + "\n A..... opus  Opus\n" + ENCODERS.splitlines()[2] + "\n"
        with self.assertRaisesRegex(builder.BuildError, "libopus"):
            self.build()
        self.assertFalse(os.path.exists(self.installer_folder()))
        self.assertFalse(os.path.exists(self.installer_folder() + ".tmp"))
        self.assertFalse(any(c[0] == "ISCC.exe" for c in self.commands))

    def test_an_ffmpeg_build_without_libmp3lame_is_refused(self):
        self.encoders = "".join(ENCODERS.splitlines(True)[:2])
        with self.assertRaisesRegex(builder.BuildError, "libmp3lame"):
            self.build()
        self.assertFalse(os.path.exists(self.installer_folder()))
        self.assertFalse(os.path.exists(self.installer_folder() + ".tmp"))
        self.assertFalse(any(c[0] == "ISCC.exe" for c in self.commands))

    def test_a_build_assembles_the_program_folder_and_compiles_the_installer(self):
        path = self.build()
        self.assertEqual(path, os.path.join(self.root, "dist", "book-nar-setup-1.2.3.exe"))
        folder = self.installer_folder()
        self.assertEqual(sorted(os.listdir(folder)),
                         ["LICENSE", "booknar", "ffmpeg", "installer", "pip", "python.exe", "python313._pth"])
        self.assertEqual(sorted(os.listdir(os.path.join(folder, "ffmpeg"))),
                         ["LICENSE.txt", "SOURCE.txt", "avcodec-63.dll", "ffmpeg.exe"])
        self.assertEqual(os.listdir(os.path.join(folder, "booknar")), ["__init__.py"])
        self.assertEqual(os.listdir(os.path.join(folder, "pip")), [builder.PIP.name])
        self.assertTrue(os.path.isfile(os.path.join(folder, "installer", "requirements.txt")))
        with open(os.path.join(folder, "python313._pth"), encoding="utf-8") as f:
            self.assertEqual(f.read(), builder.pth_text())
        with open(os.path.join(folder, "ffmpeg", "SOURCE.txt"), encoding="utf-8") as f:
            self.assertIn("https://github.com/FFmpeg/FFmpeg/tree/", f.read())
        iscc = self.commands[-1]
        self.assertEqual(iscc[0], "ISCC.exe")
        self.assertIn(f"/DSource={folder}", iscc)
        self.assertIn(f"/DPipWheel={builder.PIP.name}", iscc)

    def test_a_second_build_uses_the_downloads_it_already_checked(self):
        self.build()
        self.downloaded.clear()
        self.build()
        self.assertEqual(self.downloaded, [])


class Layout(unittest.TestCase):
    def test_the_pth_names_the_stdlib_the_booknar_folder_and_the_runtime(self):
        app = r"C:\Users\A B\AppData\Local\Programs\book-nar"
        lines = builder.pth_text().splitlines()
        self.assertEqual(lines[0], "python313.zip")
        self.assertEqual(ntpath.normpath(ntpath.join(app, lines[1])), app)
        self.assertEqual(ntpath.normpath(ntpath.join(app, lines[2])),
                         ntpath.join(r"C:\Users\A B\AppData\Local\book-nar", runtime.RUNTIME, runtime.SITE))
        self.assertEqual(len(lines), 3)

    def test_the_pth_reaches_the_data_folder_the_installer_uses(self):
        app = r"C:\L"
        self.assertEqual(iss_define("AppDir").replace("{localappdata}", app),
                         ntpath.join(app, "Programs", "book-nar"))
        self.assertEqual(iss_define("Data").replace("{localappdata}", app), ntpath.join(app, "book-nar"))
        self.assertEqual(iss_define("Settings"), iss_define("Data") + r"\settings.json")

    def test_the_installed_shortcuts_are_the_ones_desktop_describes(self):
        with open(ISS, encoding="utf-8") as f:
            icons = [line for line in f if line.startswith('Name: "{user')]
        self.assertEqual(len(icons), 2)
        settings_file = r"C:\Users\A B\AppData\Local\book-nar\settings.json"
        app = r"C:\Users\A B\AppData\Local\Programs\book-nar"
        spec = desktop.shortcut(ntpath.join(app, "python.exe"), settings_file, app)
        for line in icons:
            fields = dict(re.findall(r'(\w+): ("(?:[^"]|"")*"|[^;]+)', line))
            value = {k: v.strip()[1:-1].replace('""', '"') if v.strip().startswith('"') else v.strip()
                     for k, v in fields.items()}
            given = value["Parameters"].replace("{#Settings}", settings_file)
            self.assertEqual(given, spec["arguments"])
            self.assertEqual(value["Filename"].replace("{app}", app), spec["target"])
            self.assertEqual(value["WorkingDir"].replace("{app}", app), spec["folder"])


class Inno(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.settings = os.path.join(self.tmp, "data", "settings.json")

    def test_configure_keeps_what_setup_wrote_and_creates_the_books_folder(self):
        os.makedirs(os.path.dirname(self.settings))
        with open(self.settings, "w", encoding="utf-8") as f:
            json.dump({"base_model": "models/b", "books": "old"}, f)
        books = os.path.join(self.tmp, "Bücher")
        code = inno.main(["configure", "--settings", self.settings, "--python", r"C:\P\python.exe",
                          "--pip-wheel", r"C:\P\pip\pip.whl", "--ffmpeg", r"C:\P\ffmpeg\ffmpeg.exe",
                          "--books", books])
        self.assertEqual(code, 0)
        self.assertTrue(os.path.isdir(books))
        with open(self.settings, encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"base_model": "models/b", "books": books, "python": r"C:\P\python.exe",
                                            "pip_wheel": r"C:\P\pip\pip.whl",
                                            "ffmpeg": r"C:\P\ffmpeg\ffmpeg.exe"})

    def test_configure_writes_a_first_settings_file(self):
        books = os.path.join(self.tmp, "books")
        inno.configure(self.settings, python="p", pip_wheel="w", ffmpeg="f", books=books)
        self.assertEqual(settings.Settings(self.settings).books, books)

    def test_books_writes_the_folder_the_settings_name(self):
        os.makedirs(os.path.dirname(self.settings))
        with open(self.settings, "w", encoding="utf-8") as f:
            json.dump({"books": "Bücher"}, f)
        out = os.path.join(self.tmp, "books.txt")
        self.assertEqual(inno.main(["books", "--settings", self.settings, "--out", out]), 0)
        with open(out, encoding="utf-8") as f:
            self.assertEqual(f.read(), os.path.join(self.tmp, "data", "Bücher"))

    def stop(self, answers, pid=None, exits=True):
        state = os.path.join(self.tmp, "state")
        os.makedirs(state, exist_ok=True)
        if pid is not None:
            with open(os.path.join(state, web.LOCK), "w", encoding="utf-8") as f:
                json.dump({"pid": pid, "since": 0}, f)
        answers = list(answers)
        posted, waited, now = [], [], [0.0]

        def check(port):
            return answers.pop(0) if len(answers) > 1 else answers[0]

        def sleep(seconds):
            now[0] += seconds

        def wait(p, seconds):
            waited.append(p)
            return exits

        stopped = inno.stop(state, 8470, check=check, post=posted.append, wait=wait, clock=lambda: now[0],
                            sleep=sleep, timeout=10)
        return stopped, posted, waited

    def test_stop_reads_the_pid_from_a_serving_lock_that_is_held(self):
        state = os.path.join(self.tmp, "state")
        os.makedirs(state)
        with narration.locked(os.path.join(state, web.LOCK), lambda who: who):
            self.assertEqual(inno.serving_pid(state), os.getpid())

    def test_stop_looks_in_the_state_folder_the_settings_name_or_the_one_beside_them(self):
        config = os.path.join(self.tmp, "settings.json")
        for data, folder in (({}, "state"), ({"state": "elsewhere"}, "elsewhere")):
            with self.subTest(data=data):
                with open(config, "w", encoding="utf-8") as f:
                    json.dump(data, f)
                with mock.patch.object(inno, "stop", return_value=True) as stop:
                    self.assertEqual(inno.main(["stop", "--settings", config]), 0)
                stop.assert_called_once_with(os.path.join(self.tmp, folder), desktop.PORT)

    def test_stop_asks_the_server_to_quit_and_waits_for_its_process(self):
        stopped, posted, waited = self.stop(["book-nar", "book-nar", "book-nar", None], pid=4242)
        self.assertEqual((stopped, posted, waited), (True, [8470], [4242]))

    def test_stop_does_nothing_when_no_book_nar_server_answers(self):
        self.assertEqual(self.stop([None]), (True, [], []))
        self.assertEqual(self.stop(["other"]), (True, [], []))

    def test_stop_reports_a_server_that_does_not_quit_in_time(self):
        stopped, posted, _ = self.stop(["book-nar"], pid=4242)
        self.assertEqual((stopped, posted), (False, [8470]))

    def test_stop_reports_a_server_whose_process_does_not_exit(self):
        stopped, _, waited = self.stop(["book-nar", None], pid=4242, exits=False)
        self.assertEqual((stopped, waited), (False, [4242]))


class Release(unittest.TestCase):
    def test_release_attaches_the_installer_and_says_it_is_unsigned(self):
        calls = []

        def gh(command, **kwargs):
            notes = command[command.index("--notes-file") + 1]
            with open(notes, encoding="utf-8") as f:
                calls.append((command, f.read()))
            return subprocess.CompletedProcess(command, 0)

        code = release.publish("v1.2.3", "Install from a release", "- Added: an installer.",
                               release.installer("1.2.3"), run=gh)
        self.assertEqual(code, 0)
        (command, notes), = calls
        self.assertEqual(command[:5], ["gh", "release", "create", "v1.2.3", "--verify-tag"])
        self.assertEqual(command[-1], os.path.join("dist", "book-nar-setup-1.2.3.exe"))
        self.assertTrue(notes.startswith("- Added: an installer.\n"))
        self.assertIn("not code-signed", notes)
        self.assertIn("SmartScreen", notes)
        self.assertFalse(os.path.exists(command[command.index("--notes-file") + 1]))


if __name__ == "__main__":
    unittest.main()
