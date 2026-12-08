"""Binds loopback sockets; loads no model."""

import http.server
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest

from booknar import web

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ExclusivePort(unittest.TestCase):
    def bound(self, server_class, port=0):
        server = server_class(("127.0.0.1", port), http.server.BaseHTTPRequestHandler)
        self.addCleanup(server.server_close)
        return server, server.server_address[1]

    def test_the_server_refuses_a_port_its_own_class_holds(self):
        _, port = self.bound(web.Server)
        with self.assertRaises(OSError):
            self.bound(web.Server, port)

    def test_the_server_refuses_a_port_another_program_holds(self):
        _, port = self.bound(http.server.ThreadingHTTPServer)
        with self.assertRaises(OSError):
            self.bound(web.Server, port)

    def test_another_program_cannot_bind_the_servers_port(self):
        _, port = self.bound(web.Server)
        with self.assertRaises(OSError):
            self.bound(http.server.ThreadingHTTPServer, port)

    def test_a_port_is_free_again_after_the_server_has_answered_and_closed(self):
        server, port = self.bound(web.Server)
        server.RequestHandlerClass = web.handler(None)
        thread = threading.Thread(target=server.handle_request)
        thread.start()
        with socket.create_connection(("127.0.0.1", port), timeout=10) as client:
            client.sendall(b"GET / HTTP/1.0\r\nContent-Length: -1\r\n\r\n")
            while client.recv(4096):
                pass
        thread.join(10)
        server.server_close()
        self.bound(web.Server, port)


class SecondServe(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = tmp.name
        self.env = dict(os.environ, PYTHONPATH=REPO, PYTHONDONTWRITEBYTECODE="1")

    def command(self, port, folder):
        return [sys.executable, "-B", "-m", "booknar", "--settings", os.path.join(folder, "settings.json"),
                "serve", "--port", str(port)]

    def run_in(self, folder, port):
        return subprocess.run(self.command(port, folder), cwd=folder, env=self.env, capture_output=True, text=True,
                              timeout=30)

    def test_a_second_serve_exits_with_code_1_while_the_first_keeps_running(self):
        port = free_port()
        first = subprocess.Popen(self.command(port, self.folder), cwd=self.folder, env=self.env, stdout=subprocess.PIPE,
                                 text=True)
        self.addCleanup(first.stdout.close)
        self.addCleanup(first.wait)
        self.addCleanup(first.kill)
        self.assertIn(f"serving http://127.0.0.1:{port}/", first.stdout.readline())
        # Not `first.pid`: a venv's python.exe runs the interpreter as a child process.
        with open(os.path.join(self.folder, "books", web.LOCK), encoding="utf-8") as f:
            holder = json.load(f)["pid"]
        for other in (port, free_port()):
            second = self.run_in(self.folder, other)
            self.assertEqual(second.returncode, 1, second.stderr)
            self.assertIn(f"is being served by process {holder}, since ", second.stderr)
        with tempfile.TemporaryDirectory() as elsewhere:
            second = self.run_in(elsewhere, port)
        self.assertEqual(second.returncode, 1, second.stderr)
        self.assertIn(f"cannot listen on 127.0.0.1:{port}", second.stderr)
        self.assertIsNone(first.poll())
