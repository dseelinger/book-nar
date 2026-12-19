"""Writes a shortcut into a temporary folder with PowerShell and starts a real `serve` on a spare
port; loads no model, opens no window and writes nothing to the Start menu or desktop."""

import ctypes
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request

from booknar import desktop, jobs
from tests.integration.test_serve_socket import free_port

READ = ("[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:BOOKNAR_LINK); "
        "@($s.TargetPath, $s.Arguments, $s.WorkingDirectory) | ConvertTo-Json")

# Started as the server is, it starts a child as `supervisor.Process` starts a worker. The child
# reports the processes attached to its console.
PARENT = """
import os, subprocess, sys
child = ("import ctypes; ids = (ctypes.c_uint * 64)(); "
         "n = ctypes.windll.kernel32.GetConsoleProcessList(ids, 64); "
         "w = ctypes.windll.kernel32.GetConsoleWindow(); "
         "print(list(ids[:n]), bool(w and ctypes.windll.user32.IsWindowVisible(w)))")
done = subprocess.run([sys.executable, "-B", "-c", child], capture_output=True, text=True)
print(os.getpid(), done.stdout.strip() or done.stderr, flush=True)
"""


@unittest.skipUnless(os.name == "nt", "Windows only")
class Windows(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name

    def test_the_shortcut_holds_the_target_arguments_and_folder_with_spaces_and_quotes(self):
        folder = os.path.join(self.tmp, "it's a $folder")
        os.makedirs(folder)
        link = os.path.join(folder, desktop.NAME)
        spec = {"target": sys.executable, "arguments": f'-B -m booknar --settings "{folder}\\s.json" launch',
                "folder": folder}
        desktop.make_link(link, spec)
        done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", READ],
                              env=dict(os.environ, BOOKNAR_LINK=link), capture_output=True, encoding="utf-8")
        target, arguments, working = json.loads(done.stdout)
        self.assertEqual(os.path.normcase(os.path.realpath(target)), os.path.normcase(os.path.realpath(spec["target"])))
        self.assertEqual(arguments, spec["arguments"])
        self.assertEqual(os.path.normcase(os.path.realpath(working)), os.path.normcase(os.path.realpath(folder)))

    def test_the_known_folders_exist(self):
        for folder in desktop.known_folders():
            self.assertTrue(os.path.isdir(folder), folder)

    def test_a_worker_of_the_hidden_server_shares_its_windowless_console(self):
        log = os.path.join(self.tmp, "serve.log")
        process = desktop.start_server([sys.executable, "-B", "-c", PARENT], log, self.tmp)
        self.assertEqual(process.wait(30), 0)
        with open(log, encoding="utf-8") as f:
            parent, _, rest = f.read().strip().partition(" ")
        attached, _, visible = rest.rpartition(" ")
        self.assertIn(int(parent), json.loads(attached))
        self.assertEqual(visible, "False")

    def test_the_launcher_starts_a_server_that_logs_and_quit_ends_it(self):
        port = free_port()
        config = os.path.join(self.tmp, "settings.json")
        books = os.path.join(self.tmp, "books")
        state = os.path.join(self.tmp, "state")
        log = os.path.join(state, desktop.LOG)
        with open(config, "w", encoding="utf-8") as f:
            json.dump({"python": sys.executable, "guarded_programs": []}, f)
        started, opened, reported = [], [], []

        def start():
            command = desktop.server_command(sys.executable, config, port)
            started.append(desktop.start_server(command, log, self.tmp))
            self.addCleanup(started[-1].wait)
            self.addCleanup(started[-1].kill)
            return started[-1]

        for _ in range(2):
            code = desktop.launch(start, port=port, log=log, window=opened.append, report=reported.append)
            self.assertEqual((code, reported), (0, []))
        self.assertEqual((len(started), len(opened)), (1, 2))

        url = f"http://127.0.0.1:{port}/api/quit"
        request = urllib.request.Request(url, data=b"{}", headers={"Content-Type": "application/json"})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=20) as reply:
            self.assertTrue(json.load(reply)["quitting"])
        self.assertEqual(started[0].wait(30), 0)
        self.assertIsNone(desktop.check(port))
        self.assertFalse(jobs.Queue(books, folder=state).running)
        with open(log, encoding="utf-8") as f:
            self.assertIn(f"serving http://127.0.0.1:{port}/", f.read())


if __name__ == "__main__":
    unittest.main()
