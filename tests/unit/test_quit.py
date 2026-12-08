import json
import os
import tempfile
import threading
import unittest
from unittest import mock

from booknar import jobs, runner, web
from tests.unit.test_jobs import write_book
from tests.unit.test_runner import Worker, config, wait_for
from tests.unit.test_web import headers

LOCAL = "http://127.0.0.1:8470"


class Quit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.join(tmp.name, "books")
        write_book(os.path.join(self.root, "typee"), title="Typee")
        self.queue = jobs.Queue(self.root)
        self.gate = threading.Event()
        self.worker = Worker(hold=True, gate=self.gate)
        self.started = []
        self.runner = runner.Runner(self.queue, config=config(), start=self.start, elite_running=lambda: [],
                                    gpu_memory=lambda: (16303, 2403),
                                    finisher=lambda *a, **kw: (lambda chapter: True), echo=None)
        self.addCleanup(self.runner.close, 5)
        self.addCleanup(self.gate.set)
        self.runner.run()
        self.stopped = threading.Event()
        self.api = web.Api(self.runner, stop_server=self.stopped.set)
        patch = mock.patch.object(web, "QUIT_REPLY_S", 0)
        patch.start()
        self.addCleanup(patch.stop)

    def start(self, command):
        self.started.append(command)
        return self.worker

    def post(self, path, body=None, host="127.0.0.1:8470", origin=LOCAL, api=None):
        sent = headers(Host=host, Origin=origin, Content_Type="application/json")
        status, content_type, reply, _ = (api or self.api).handle("POST", path, sent, json.dumps(body or {}).encode())
        return status, json.loads(reply) if content_type == "application/json" else reply.decode()

    def narrating(self):
        self.queue.add("typee")
        self.runner.start()
        wait_for(lambda: self.runner.status()["progress"] is not None)

    def test_quit_stops_the_server_only_once_the_worker_has_finished_its_batch(self):
        self.narrating()
        status, reply = self.post("/api/quit")
        self.assertEqual((status, reply["quitting"], reply["state"]), (202, True, "pausing"))
        self.assertTrue(self.worker.paused)
        self.assertFalse(self.worker.stopped)
        self.assertFalse(jobs.Queue(self.root).running)
        self.assertFalse(self.stopped.wait(0.2))
        self.gate.set()
        self.assertTrue(self.stopped.wait(5))
        self.assertEqual(self.runner.status()["progress"]["line"], "batch 2")
        self.assertEqual([j["book"] for j in jobs.Queue(self.root).jobs()], ["typee"])

    def test_quit_with_nothing_running_stops_the_server_and_leaves_the_queue_waiting(self):
        self.queue.add("typee")
        self.queue.set_running(True)
        wait_for(lambda: self.runner.status()["state"] == "idle")
        self.assertEqual(self.post("/api/quit")[0], 202)
        self.assertTrue(self.stopped.wait(5))
        self.assertFalse(jobs.Queue(self.root).running)
        self.assertEqual(self.started, [])

    def test_quit_stops_the_server_when_the_job_fails_after_it(self):
        self.worker = Worker(gate=self.gate)
        self.runner._finisher = lambda *a, **kw: (lambda chapter: False)
        self.narrating()
        self.post("/api/quit")
        self.gate.set()
        self.assertTrue(self.stopped.wait(5))

    def test_nothing_starts_again_while_quitting(self):
        self.narrating()
        self.post("/api/quit")
        self.assertEqual(self.post("/api/start"), (409, "book-nar is quitting\n"))
        design = {"book": "typee", "description": "A calm voice.", "ref_text": "Call me Ishmael.",
                  "language": "English"}
        self.assertEqual(self.post("/api/voice/design", design), (409, "book-nar is quitting\n"))
        self.assertEqual(len(self.queue.jobs()), 1)
        self.gate.set()
        self.assertTrue(self.stopped.wait(5))
        self.assertEqual((len(self.started), jobs.Queue(self.root).running), (1, False))

    def test_quit_from_another_host_or_origin_is_refused_and_pauses_nothing(self):
        self.narrating()
        self.assertEqual(self.post("/api/quit", origin="http://example.com")[0], 403)
        self.assertEqual(self.post("/api/quit", host="example.com:8470", origin="http://example.com:8470")[0], 403)
        self.assertFalse(self.worker.paused)
        self.assertTrue(jobs.Queue(self.root).running)
        self.assertFalse(self.runner.status()["quitting"])

    def test_a_server_that_cannot_be_stopped_has_no_quit(self):
        self.assertEqual(self.post("/api/quit", api=web.Api(self.runner))[0], 404)


if __name__ == "__main__":
    unittest.main()
