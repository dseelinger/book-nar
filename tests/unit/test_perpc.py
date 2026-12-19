"""The state folder: what one PC keeps apart from a books folder that others share."""

import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

from booknar import atomic, desktop, gutenberg, jobs, narration, perpc, runtime, upload, web
from tests.unit.test_jobs import write_book
from tests.unit.test_serve import FakeRunner


class PerPc(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.books = os.path.join(tmp.name, "books")
        self.state = os.path.join(tmp.name, "state")
        write_book(os.path.join(self.books, "moby-dick"))

    def serve(self, state=None, during=lambda api: None, card=(None, None)):
        class Server:
            def __init__(self, address, handler_class):
                pass

            def serve_forever(server):
                during(server.RequestHandlerClass.api)

            def server_close(self):
                pass

        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            web.serve("127.0.0.1", 8470, books=self.books, state=state or self.state, server_class=Server,
                      runner_class=FakeRunner, card_check=lambda: card)
        return printed.getvalue()

    def old_files(self):
        """What a version before the state folder left in the books folder."""
        queue = jobs.Queue(self.books)
        queue.add("moby-dick")
        catalog = os.path.join(self.books, gutenberg.CATALOG_FILE)
        atomic.write_bytes(catalog, b"catalog")
        os.utime(catalog, (1_000_000, 1_000_000))
        for name in (web.LOCK, desktop.LOG):
            atomic.write_bytes(os.path.join(self.books, name), b"{}")
        return sorted(os.listdir(self.books))

    def test_two_pcs_on_one_books_folder_keep_their_own_queues_and_staging_folders(self):
        other = os.path.join(self.tmp, "other")
        made = []

        def first(api):
            api.queue.set_running(True)
            made.append(upload.staging(self.books, api.pc))

            def second(theirs):
                self.assertNotEqual(theirs.pc, api.pc)
                self.assertFalse(theirs.queue.running)
                self.assertTrue(os.path.isdir(made[0]))
                theirs.queue.add("moby-dick")

            self.serve(state=other, during=second)
            self.assertEqual(api.queue.jobs(), [])

        self.serve(during=first)
        self.assertTrue(jobs.Queue(self.books, folder=self.state).running)
        self.assertEqual(len(jobs.Queue(self.books, folder=other).jobs()), 1)

    def test_a_start_removes_the_staging_folders_this_pc_left(self):
        os.makedirs(self.state)
        left = upload.staging(self.books, perpc.pc_id(self.state))
        self.serve()
        self.assertFalse(os.path.exists(left))

    def test_an_uploads_staging_folder_carries_the_pcs_id(self):
        def during(api):
            with mock.patch.object(upload, "staging", wraps=upload.staging) as staging:
                api.add_book({"name": ["a.txt"], "title": ["A"], "author": ["B"]},
                             {"Content-Length": "6"}, b"Words.")
            staging.assert_called_once_with(api.queue.root, perpc.pc_id(self.state))

        self.serve(during=during)

    def test_the_first_start_moves_the_queue_and_the_catalog_and_removes_the_old_lock_and_log(self):
        self.old_files()
        self.serve()
        self.assertEqual(os.listdir(self.books), ["moby-dick"])
        self.assertEqual(len(jobs.Queue(self.books, folder=self.state).jobs()), 1)
        catalog = os.path.join(self.state, gutenberg.CATALOG_FILE)
        with open(catalog, "rb") as f:
            self.assertEqual(f.read(), b"catalog")
        self.assertEqual(os.stat(catalog).st_mtime, 1_000_000)

    def test_a_queue_the_state_folder_has_is_not_replaced(self):
        jobs.Queue(self.books, folder=self.state).set_running(True)
        self.old_files()
        self.serve()
        kept = jobs.Queue(self.books, folder=self.state)
        self.assertEqual((kept.running, kept.jobs()), (True, []))
        self.assertIn(jobs.FILE, os.listdir(self.books))

    def test_a_pc_that_cannot_narrate_moves_and_removes_nothing(self):
        before = self.old_files()
        self.serve(card=("no card", "no card"))
        self.assertEqual(sorted(os.listdir(self.books)), before)
        self.assertNotIn(jobs.FILE, os.listdir(self.state))

    def test_an_old_serving_lock_that_a_server_holds_refuses_the_start(self):
        self.old_files()
        with narration.locked(os.path.join(self.books, web.LOCK), str):
            with self.assertRaises(narration.Held) as refused:
                self.serve()
        self.assertIn(f"is being served by process {os.getpid()}", str(refused.exception))
        self.assertIn(jobs.FILE, os.listdir(self.books))

    def test_a_queued_job_whose_book_is_not_in_the_books_folder_is_dropped_at_startup(self):
        write_book(os.path.join(self.books, "typee"), title="Typee")
        queue = jobs.Queue(self.books, folder=self.state)
        queue.add("moby-dick")
        queue.add("typee")
        os.remove(os.path.join(self.books, "typee", "book.json"))
        printed = self.serve()
        self.assertIn("no book typee", printed)
        self.assertEqual([j["book"] for j in jobs.Queue(self.books, folder=self.state).jobs()], ["moby-dick"])

    def test_the_pc_id_is_made_once(self):
        self.serve()
        with open(os.path.join(self.state, perpc.PC), encoding="utf-8") as f:
            made = json.load(f)
        self.serve()
        self.assertEqual(perpc.pc_id(self.state), made["id"])
        self.assertIsInstance(made["name"], str)

    def test_a_pc_file_without_an_id_is_refused_and_left(self):
        path = os.path.join(self.state, perpc.PC)
        atomic.write_bytes(path, b"{}")
        with self.assertRaises(OSError):
            self.serve()
        with open(path, "rb") as f:
            self.assertEqual(f.read(), b"{}")


if __name__ == "__main__":
    unittest.main()
