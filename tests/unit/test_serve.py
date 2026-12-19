import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

from booknar import cli, jobs, narration, runtime, web


class FakeServer:
    made = []

    def __init__(self, address, handler_class):
        self.closed = False
        FakeServer.made.append(self)

    def serve_forever(self):
        raise KeyboardInterrupt

    def server_close(self):
        self.closed = True


class TakenPort:
    def __init__(self, address, handler_class):
        raise OSError(10048, "only one usage of each socket address is permitted")


class FakeRunner:
    made = []

    def __init__(self, queue, config=None, model=None):
        self.queue = queue
        self.closed = False
        FakeRunner.made.append(self)

    def run(self):
        pass

    def close(self, timeout=None):
        self.closed = True


class Serve(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.books = os.path.join(tmp.name, "books")
        os.makedirs(self.books)
        self.state = os.path.join(tmp.name, "state")
        os.makedirs(self.state)
        FakeServer.made, FakeRunner.made = [], []
        card = mock.patch.object(runtime, "serve_refusals", return_value=(None, None))
        card.start()
        self.addCleanup(card.stop)

    def serve(self, port=8470, server_class=FakeServer, state=None):
        with contextlib.redirect_stdout(io.StringIO()):
            return web.serve("127.0.0.1", port, books=self.books, state=state or self.state,
                             server_class=server_class, runner_class=FakeRunner)

    def queue(self, **kwargs):
        return jobs.Queue(self.books, folder=self.state, **kwargs)

    def lock(self):
        return narration.locked(os.path.join(self.state, web.LOCK), lambda who: who)

    def test_a_second_serve_with_one_state_folder_names_the_holder_and_leaves_the_queue_alone(self):
        self.queue().set_running(True)
        queue = os.path.join(self.state, jobs.FILE)
        with open(queue, "rb") as f:
            before = f.read()
        with self.lock():
            for port in (8470, 8471):
                with self.assertRaises(narration.Held) as refused:
                    self.serve(port)
                self.assertIn(f"is being served by process {os.getpid()}, since ", str(refused.exception))
        self.assertEqual((FakeServer.made, FakeRunner.made), ([], []))
        with open(queue, "rb") as f:
            self.assertEqual(f.read(), before)

    def test_a_port_in_use_is_named_and_creates_no_runner(self):
        with self.assertRaises(OSError) as refused:
            self.serve(server_class=TakenPort)
        self.assertIn("cannot listen on 127.0.0.1:8470: only one usage", str(refused.exception))
        self.assertEqual(FakeRunner.made, [])
        with self.lock():
            pass

    def test_the_state_folder_is_held_while_serving_and_free_afterwards(self):
        refused = []

        def second():
            with self.assertRaises(narration.Held):
                self.serve(8471)
            refused.append(True)

        class Serving(FakeServer):
            def serve_forever(self):
                second()
                raise KeyboardInterrupt

        self.assertEqual(self.serve(server_class=Serving), 0)
        self.assertEqual(refused, [True])
        self.assertTrue(FakeServer.made[0].closed and FakeRunner.made[0].closed)
        with self.lock():
            pass

    def test_an_unreadable_queue_closes_the_server_and_frees_the_state_folder(self):
        with open(os.path.join(self.state, jobs.FILE), "w", encoding="utf-8") as f:
            f.write("not json")
        with self.assertRaises(jobs.QueueError):
            self.serve()
        self.assertTrue(FakeServer.made[0].closed)
        with self.lock():
            pass

    def test_serve_exits_with_code_1_when_the_state_folder_is_held(self):
        err = io.StringIO()
        config = os.path.join(os.path.dirname(self.books), "settings.json")
        fakes = mock.patch.dict(web.serve.__kwdefaults__,
                                {"server_class": FakeServer, "runner_class": FakeRunner})
        with fakes, self.lock(), contextlib.redirect_stderr(err):
            self.assertEqual(cli.main(["--settings", config, "serve"]), 1)
        self.assertIn("is being served by process", err.getvalue())

    def test_serve_finds_a_relative_books_folder_beside_the_settings_file(self):
        folder = os.path.dirname(self.books)
        config = os.path.join(folder, "settings.json")
        with open(config, "w", encoding="utf-8") as f:
            json.dump({"books": "shelf"}, f)
        fakes = mock.patch.dict(web.serve.__kwdefaults__,
                                {"server_class": FakeServer, "runner_class": FakeRunner})
        with fakes, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["--settings", config, "serve"]), 0)
        self.assertEqual(FakeRunner.made[0].queue.root, os.path.realpath(os.path.join(folder, "shelf")))


if __name__ == "__main__":
    unittest.main()
