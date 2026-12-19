import json
import os
import tempfile
import unittest
from unittest import mock

from booknar import atomic, jobs, narration, settings, web
from tests.unit.test_web import FakeRunner, headers

OTHERS = {"python": os.path.join("venv", "python.exe"), "base_model": "models/Base",
          "guarded_programs": ["EliteDangerous64.exe", "Other Game.exe"], "unknown": {"kept": [1, 2.5, None, "é"]}}


class BooksFolder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        self.old = os.path.join(self.tmp, "books")
        self.new = os.path.join(self.tmp, "elsewhere", "shelf")
        os.makedirs(self.old)
        self.path = os.path.join(self.tmp, "settings.json")
        self.write(dict(OTHERS, books="books"))
        self.runner = FakeRunner(jobs.Queue(self.old))
        self.api = web.Api(self.runner, config=settings.Settings(self.path))

    def write(self, data):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(data if isinstance(data, str) else json.dumps(data))

    def bytes(self):
        with open(self.path, "rb") as f:
            return f.read()

    def saved(self):
        return json.loads(self.bytes())

    def call(self, method, target, body=None, origin="http://127.0.0.1:8470"):
        fields = {"Host": "127.0.0.1:8470"}
        if method != "GET":
            fields.update(Content_Type="application/json", Origin=origin)
        status, content_type, reply, _ = self.api.handle(method, target, headers(**fields),
                                                         json.dumps(body or {}).encode())
        return status, json.loads(reply) if content_type == "application/json" else reply.decode()

    def save(self, folder, **kwargs):
        return self.call("POST", "/api/books-folder", {"folder": folder}, **kwargs)

    def assert_refused(self, status, folder, words, **kwargs):
        before = self.bytes()
        code, message = self.save(folder, **kwargs)
        self.assertEqual(code, status, message)
        self.assertIn(words, message)
        self.assertEqual(self.bytes(), before)

    def test_saving_keeps_every_other_key_and_its_value(self):
        self.assertEqual(self.save(self.new)[0], 200)
        self.assertEqual(self.saved(), dict(OTHERS, books=self.new))
        self.assertEqual(list(self.saved()), [*OTHERS, "books"])

    def test_saving_keeps_a_setting_edited_by_hand_while_serving(self):
        self.assertEqual(self.api.config.guarded_programs, OTHERS["guarded_programs"])
        self.write({"guarded_programs": ["Added.exe"]})
        self.assertEqual(self.save(self.new)[0], 200)
        self.assertEqual(self.saved(), {"guarded_programs": ["Added.exe"], "books": self.new})

    def test_a_failure_before_the_rename_leaves_the_old_settings_file_unchanged(self):
        before = self.bytes()
        with mock.patch.object(atomic.os, "replace", side_effect=OSError("disk full")):
            status, message = self.save(self.new)
        self.assertEqual(status, 400, message)
        self.assertEqual(self.bytes(), before)
        self.assertEqual(sorted(os.listdir(self.tmp)), ["books", "elsewhere", "settings.json"])

    def test_a_path_that_is_not_absolute_is_refused(self):
        folders = ["shelf", os.path.join("..", "shelf"), "C:shelf", "", "  ", None, 7, self.new + "\0"]
        if os.name == "nt":
            folders.append("\\shelf")  # on the current drive
        for folder in folders:
            with self.subTest(folder=folder):
                self.assert_refused(400, folder, "full path")

    def test_a_path_that_names_a_file_is_refused(self):
        self.assert_refused(400, self.path, "is a file")

    def test_a_folder_that_cannot_be_created_is_refused(self):
        self.assert_refused(400, os.path.join(self.path, "shelf"), "settings.json")

    def test_a_change_while_the_queue_is_started_is_refused(self):
        self.runner.queue.set_running(True)
        self.assert_refused(409, self.new, "the queue is started")
        self.assertFalse(os.path.exists(self.new))

    def test_a_change_while_a_job_is_running_is_refused(self):
        self.runner.active = 1
        self.assert_refused(409, self.new, "a job is running")
        self.assertFalse(os.path.exists(self.new))

    def test_a_change_from_another_origin_is_refused(self):
        self.assert_refused(403, self.new, "cross-origin", origin="http://evil.example")

    def test_a_settings_file_that_cannot_be_read_is_left_as_it_is(self):
        for broken in ('{"guarded_programs": [', "[]"):
            with self.subTest(broken=broken):
                self.write(broken)
                self.assert_refused(400, self.new, "settings.json")

    def test_a_missing_folder_is_created_and_a_quoted_path_is_accepted(self):
        self.assertEqual(self.save(f'  "{self.new}" ')[0], 200)
        self.assertTrue(os.path.isdir(self.new))
        self.assertEqual(self.saved()["books"], self.new)

    def test_after_a_save_status_reports_the_folder_in_use_and_the_saved_one(self):
        _, view = self.call("GET", "/api/status")
        self.assertEqual((view["books_folder"], view["saved_books_folder"]), (self.old, self.old))
        _, view = self.save(self.new)
        self.assertEqual((view["books_folder"], view["saved_books_folder"]), (self.old, self.new))
        _, view = self.call("GET", "/api/status")
        self.assertEqual((view["books_folder"], view["saved_books_folder"]), (self.old, self.new))
        self.assertEqual(self.runner.queue.root, self.old)

    def test_saving_a_folder_leaves_nothing_in_it(self):
        self.assertEqual(self.save(self.new)[0], 200)
        self.assertEqual(os.listdir(self.new), [])

    def test_a_folder_that_cannot_be_written_is_refused(self):
        real = open

        def refuse(path, mode="r", *args, **kwargs):
            if ".booknar-write-" in str(path):
                raise PermissionError(13, "Access is denied")
            return real(path, mode, *args, **kwargs)

        with mock.patch.object(web, "open", refuse, create=True):
            self.assert_refused(400, self.new, "Access is denied")

    def test_a_folder_another_server_holds_is_refused(self):
        os.makedirs(self.new)
        with narration.locked(os.path.join(self.new, web.LOCK), str):
            self.assert_refused(409, self.new, "is being served by")

    def test_a_network_folder_is_refused_when_other_machines_can_reach_the_server(self):
        self.api.loopback = False
        with mock.patch.object(web.os, "makedirs") as makedirs:
            folders = ["//host/share/books"]
            if os.name == "nt":
                folders += ["\\\\host\\share\\books", "/\\host\\share", "\\/host/share"]
            for folder in folders:
                with self.subTest(folder=folder):
                    self.assert_refused(400, folder, "network folder")
        makedirs.assert_not_called()

    def test_the_folder_in_use_can_be_saved_again(self):
        with narration.locked(os.path.join(self.old, web.LOCK), str):
            self.assertEqual(self.save(self.old)[0], 200)
        self.assertEqual(self.saved()["books"], self.old)


if __name__ == "__main__":
    unittest.main()
