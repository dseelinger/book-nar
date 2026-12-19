"""Runs `run.ps1 serve` twice on a temporary books folder; loads no model. Needs the repository's
`settings.json`."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
import urllib.request

from tests.integration.test_serve_socket import REPO, free_port


class Restart(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.settings = os.path.join(tmp.name, "settings.json")

    def serve(self, port):
        shell = shutil.which("pwsh") or shutil.which("powershell")
        p = subprocess.Popen([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                              os.path.join(REPO, "run.ps1"), "--settings", self.settings, "serve", "--port", str(port)],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.wait, 30)
        self.addCleanup(subprocess.run, ["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
        return p

    def started(self, p, port):
        """The lines printed up to the one that says the server is serving."""
        lines = []
        for line in p.stdout:
            lines.append(line)
            if f"serving http://127.0.0.1:{port}/" in line:
                return "".join(lines)
        self.fail("".join(lines))

    def test_a_second_run_stops_the_first_server_and_takes_its_place(self):
        port = free_port()
        first = self.serve(port)
        self.assertNotIn("stopping", self.started(first, port))
        second = self.serve(port)
        self.assertIn("stopping the server already running", self.started(second, port))
        first.wait(30)
        self.assertIsNone(second.poll())

    def test_a_second_run_finds_the_server_through_the_state_setting(self):
        with open(self.settings, "w", encoding="utf-8") as f:
            json.dump({"state": "elsewhere"}, f)
        port = free_port()
        first = self.serve(port)
        self.started(first, port)
        second = self.serve(port)
        self.assertIn("stopping the server already running", self.started(second, port))
        first.wait(30)
        self.assertIsNone(second.poll())

    def test_a_run_after_the_page_changed_the_books_folder_replaces_the_server(self):
        port = free_port()
        first = self.serve(port)
        self.started(first, port)
        shelf = os.path.join(os.path.dirname(self.settings), "shelf")
        request = urllib.request.Request(f"http://127.0.0.1:{port}/api/books-folder",
                                         data=json.dumps({"folder": shelf}).encode(),
                                         headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=30) as reply:
            self.assertEqual(reply.status, 200)
        second = self.serve(port)
        printed = self.started(second, port)
        self.assertIn("stopping the server already running", printed)
        self.assertIn(os.path.join("state", "queue.json"), printed)
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=30) as reply:
            self.assertEqual(json.load(reply)["books_folder"], os.path.realpath(shelf))
        first.wait(30)
        self.assertIsNone(second.poll())


if __name__ == "__main__":
    unittest.main()
