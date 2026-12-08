import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

from booknar import cli, desktop, settings


class Shortcuts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.python = self.file("venv", "python.exe")
        self.pythonw = self.file("venv", "pythonw.exe")
        self.settings = os.path.join(self.tmp, "my settings.json")
        with open(self.settings, "w", encoding="utf-8") as f:
            json.dump({"python": self.python}, f)
        self.folders = [os.path.join(self.tmp, "Start Menu"), os.path.join(self.tmp, "Desktop")]
        self.made = {}

    def file(self, *parts):
        path = os.path.join(self.tmp, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "wb").close()
        return path

    def make(self, path, spec):
        self.made[path] = spec
        open(path, "wb").close()

    def run_command(self, command):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["--settings", self.settings, command, "--start-menu", self.folders[0],
                             "--desktop", self.folders[1]])
        return code, out.getvalue()

    def links(self):
        return [os.path.join(folder, "book-nar.lnk") for folder in self.folders]

    def test_the_shortcut_launches_from_the_repository_with_the_windowless_python(self):
        spec = desktop.shortcut(self.python, self.settings)
        self.assertEqual(spec["target"], self.pythonw)
        self.assertEqual(spec["arguments"], f'-B -m booknar --settings "{self.settings}" launch')
        self.assertEqual(spec["folder"], settings.REPO)
        self.assertTrue(os.path.isfile(os.path.join(spec["folder"], "run.ps1")))

    def test_install_writes_both_shortcuts_and_uninstall_removes_only_them(self):
        with mock.patch.object(desktop.install, "__defaults__", (self.make,)):
            code, out = self.run_command("install")
        self.assertEqual(code, 0)
        self.assertEqual(list(self.made), self.links())
        self.assertEqual(self.made[self.links()[0]], desktop.shortcut(self.python, self.settings))
        self.assertIn(f"wrote {self.links()[1]}", out)
        other = self.file("Desktop", "other.lnk")
        code, out = self.run_command("uninstall")
        self.assertEqual((code, [os.path.exists(p) for p in self.links()]), (0, [False, False]))
        self.assertIn(f"removed {self.links()[0]}", out)
        self.assertTrue(os.path.isfile(other))

    def test_uninstalling_twice_says_there_is_nothing_to_remove(self):
        self.assertEqual(self.run_command("uninstall"), (0, "no book-nar shortcut to remove\n"))

    def test_a_python_without_a_pythonw_beside_it_writes_no_shortcut(self):
        os.remove(self.pythonw)
        with self.assertRaises(desktop.DesktopError):
            desktop.install(self.folders, desktop.shortcut(self.python, self.settings), self.make)
        self.assertEqual(self.made, {})


class Process:
    def __init__(self, code=None):
        self.code = code

    def poll(self):
        return self.code


class Launch(unittest.TestCase):
    def setUp(self):
        self.answers = []
        self.started = []
        self.opened = []
        self.reported = []
        self.now = 0.0
        self.process = Process()

    def check(self, port):
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]

    def start(self):
        self.started.append(self.now)
        return self.process

    def sleep(self, seconds):
        self.now += seconds

    def launch(self):
        return desktop.launch(self.start, log="serve.log", check=self.check, window=self.opened.append,
                              report=self.reported.append, clock=lambda: self.now, sleep=self.sleep)

    def test_a_running_server_gets_a_window_and_no_second_server(self):
        self.answers = ["book-nar"]
        self.assertEqual(self.launch(), 0)
        self.assertEqual((self.started, self.opened), ([], ["http://127.0.0.1:8470/#listen"]))

    def test_with_nothing_answering_a_server_is_started_and_waited_for(self):
        self.answers = [None, None, None, "book-nar"]
        self.assertEqual(self.launch(), 0)
        self.assertEqual((len(self.started), self.now), (1, 3 * desktop.POLL_S))
        self.assertEqual((self.opened, self.reported), (["http://127.0.0.1:8470/#listen"], []))

    def test_another_program_on_the_port_is_reported_and_nothing_opens(self):
        self.answers = ["other"]
        self.assertEqual(self.launch(), 1)
        self.assertEqual((self.started, self.opened), ([], []))
        self.assertIn("another program is using port 8470", self.reported[0])

    def test_a_server_that_exits_is_reported_with_its_log_without_waiting_the_full_time(self):
        self.answers = [None]
        self.process.code = 1
        self.assertEqual(self.launch(), 1)
        self.assertIn("stopped while starting. See serve.log", self.reported[0])
        self.assertEqual(self.opened, [])
        self.assertLess(self.now, desktop.START_S)

    def test_a_server_that_loses_to_one_still_starting_opens_that_ones_window(self):
        self.answers = [None, None, None, "book-nar"]
        self.process.code = 1
        self.assertEqual(self.launch(), 0)
        self.assertEqual((len(self.opened), self.reported), (1, []))

    def test_a_server_that_never_answers_is_reported(self):
        self.answers = [None]
        self.assertEqual(self.launch(), 1)
        self.assertIn("did not answer within", self.reported[0])
        self.assertEqual(self.opened, [])


if __name__ == "__main__":
    unittest.main()
