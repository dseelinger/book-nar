import os
import tempfile
import unittest
from unittest import mock

from booknar import atomic, jobs, library, manifest, narration, narrator, web
from tests.unit.test_jobs import write_book
from tests.unit.test_web import FakeRunner, headers

SENTENCES = {"c000": ["c000.p001.s001"], "c001": ["c001.p001.s001", "c001.p001.s002"], "c002": ["c002.p001.s001"]}


class CountingRunner(FakeRunner):
    probes = 0

    def status(self):
        self.probes += 1
        return super().status()


def give_narrator(folder, sha="voice"):
    atomic.write_json(os.path.join(folder, narrator.FOLDER, narrator.FILE), {"narrator_hash": sha})


def finish(folder, chapter, sha="voice"):
    """Records every sentence of the chapter as done with the narrator `sha`."""
    b = narration.load_book(folder)
    work = os.path.join(narration.work_dir(folder), chapter)
    log = narration.JsonLines(os.path.join(work, narration.DONE))
    for c in b["chapters"]:
        if c["id"] == chapter:
            for s in (s for p in c["paragraphs"] for s in p["sentences"]):
                atomic.write_bytes(os.path.join(work, f"{s['id']}.flac"), b"x")
                log.append({"id": s["id"], "text_sha": s["sha256"], "narrator_sha": sha})


def write_manifest(folder, complete):
    """A manifest in which the chapters of `complete`, ID to duration, are complete."""
    chapters = [dict({"id": c, "title": c, "front_matter": c == "c000", "complete": c in complete},
                     **({"duration_s": complete[c]} if c in complete else {})) for c in SENTENCES]
    atomic.write_json(os.path.join(folder, manifest.FILE), {"format": manifest.FORMAT, "version": manifest.VERSION, "chapters": chapters})


class Library(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.join(self.tmp.name, "books")
        os.makedirs(self.root)
        self.state = os.path.join(self.tmp.name, "state")
        self.runner = CountingRunner(jobs.Queue(self.root, folder=self.state))
        self.api = web.Api(self.runner)

    def book(self, name, title, *, voice=True, done=(), complete=None):
        folder = os.path.join(self.root, name)
        write_book(folder, title=title)
        if voice:
            give_narrator(folder)
        for chapter in done:
            finish(folder, chapter)
        if complete is not None:
            write_manifest(folder, complete)
        return folder

    def library(self):
        status, content_type, data, _ = self.api.handle("GET", "/api/library", headers(Host="127.0.0.1:8470"))
        self.assertEqual((status, content_type), (200, "application/json"))
        return web.json.loads(data)

    def books(self):
        return {b["book"]: b for b in self.library()["books"]}

    def test_a_book_with_no_narrator_and_no_manifest_counts_nothing(self):
        self.book("typee", "Typee", voice=False)
        self.assertEqual(self.books()["typee"], {
            "book": "typee", "title": "Typee", "author": "Herman Melville", "has_narrator": False,
            "chapters": {"total": 2, "complete": 0, "duration_s": 0}, "sentences": {"total": 3, "done": 0},
            "review": 0, "play_only": None, "elsewhere": False, "queue": None, "active": False, "finding": False,
            "copying": False, "refused": False})

    def test_a_book_with_a_narrator_and_no_manifest_is_not_an_error(self):
        self.book("typee", "Typee", done=["c001"])
        b = self.books()["typee"]
        self.assertEqual((b["has_narrator"], b["chapters"]["complete"], b["sentences"]["done"]), (True, 0, 2))

    def test_a_finished_book_sums_its_chapters_without_the_front_matter(self):
        self.book("moby-dick", "Moby-Dick", done=["c000", "c001", "c002"],
                  complete={"c000": 99.0, "c001": 60.5, "c002": 30.25})
        b = self.books()["moby-dick"]
        self.assertEqual(b["chapters"], {"total": 2, "complete": 2, "duration_s": 90.75})
        self.assertEqual(b["sentences"], {"total": 3, "done": 3})

    def test_a_partly_narrated_book_counts_only_its_complete_chapters(self):
        self.book("omoo", "Omoo", done=["c001"], complete={"c001": 12.0})
        b = self.books()["omoo"]
        self.assertEqual((b["chapters"], b["sentences"], b["queue"]),
                         ({"total": 2, "complete": 1, "duration_s": 12.0}, {"total": 3, "done": 2}, None))

    def test_queued_books_come_first_in_queue_order_with_the_active_one_marked(self):
        for name, title in (("a", "Zebra"), ("b", "Yak"), ("c", "Bee"), ("d", "Ant")):
            self.book(name, title)
        self.runner.queue.add_design("b", "a voice", "one line to read", "English")
        self.runner.queue.add("a")
        self.runner.queue.add("b")
        self.runner.active = 2
        view = self.library()
        self.assertEqual([b["book"] for b in view["books"]], ["b", "a", "d", "c"])
        b = {x["book"]: x for x in view["books"]}
        self.assertEqual((b["b"]["queue"], b["b"]["active"]), ({"position": 1, "job": 1}, False))
        self.assertEqual((b["a"]["queue"], b["a"]["active"]), ({"position": 2, "job": 2}, True))
        self.assertEqual((view["active"], b["d"]["queue"], b["d"]["active"]), (2, None, False))

    def test_a_running_design_job_does_not_mark_its_book_active(self):
        self.book("a", "A")
        self.runner.queue.add_design("a", "a voice", "one line to read", "English")
        self.runner.active = 1
        self.assertFalse(self.books()["a"]["active"])

    def test_the_library_never_probes_the_runner(self):
        self.book("a", "A")
        self.library()
        self.assertEqual(self.runner.probes, 0)

    def test_a_change_on_disk_shows_in_the_next_reading(self):
        folder = self.book("a", "A")
        self.assertEqual(self.books()["a"]["sentences"]["done"], 0)
        finish(folder, "c001")
        write_manifest(folder, {"c001": 5.0})
        b = self.books()["a"]
        self.assertEqual((b["sentences"]["done"], b["chapters"]["complete"]), (2, 1))
        give_narrator(folder, "another voice")
        self.assertEqual(self.books()["a"]["sentences"]["done"], 0)

    def test_a_book_with_unreadable_files_does_not_hide_the_others(self):
        folder = self.book("broken", "Broken")
        atomic.write_bytes(os.path.join(folder, narrator.FOLDER, narrator.FILE), b"{")
        atomic.write_bytes(os.path.join(folder, manifest.FILE), b"{")
        atomic.write_bytes(os.path.join(self.root, "junk", "book.json"), b"{")
        self.book("a", "A")
        books = self.books()
        self.assertEqual(sorted(books), ["a", "broken"])
        self.assertEqual((books["broken"]["has_narrator"], books["broken"]["chapters"]["complete"]), (False, 0))


class Delete(unittest.TestCase):
    setUp = Library.setUp
    book = Library.book
    library = Library.library
    books = Library.books

    def delete(self, name):
        fields = headers(Host="127.0.0.1:8470", Origin="http://127.0.0.1:8470", Content_Type="application/json")
        status, content_type, data, _ = self.api.handle("DELETE", f"/api/books/{name}", fields, b"{}")
        return status, web.json.loads(data) if content_type == "application/json" else data.decode()

    def test_a_deleted_book_leaves_the_books_folder_the_library_and_the_queue(self):
        self.book("omoo", "Omoo", done=["c001"], complete={"c001": 12.0})
        self.book("typee", "Typee")
        self.runner.queue.add_design("omoo", "a voice", "one line to read", "English")
        self.runner.queue.add("typee")
        self.runner.queue.add("omoo", "1")
        self.assertEqual(sorted(self.books()), ["omoo", "typee"])
        status, view = self.delete("omoo")
        self.assertEqual((status, [b["book"] for b in view["books"]]), (200, ["typee"]))
        self.assertEqual(sorted(os.listdir(self.root)), ["typee"])
        self.assertEqual(os.listdir(self.state), ["queue.json"])
        self.assertEqual([j["book"] for j in jobs.Queue(self.root, folder=self.state).jobs()], ["typee"])
        self.assertEqual(self.delete("omoo")[0], 404)

    def test_a_book_added_again_under_a_deleted_books_name_starts_with_nothing_done(self):
        self.book("omoo", "Omoo", done=["c001"], complete={"c001": 12.0})
        self.assertEqual(self.books()["omoo"]["sentences"]["done"], 2)
        self.delete("omoo")
        self.book("omoo", "Omoo")
        b = self.books()["omoo"]
        self.assertEqual((b["sentences"]["done"], b["chapters"]["complete"]), (0, 0))

    def test_a_book_is_not_deleted_while_one_of_its_jobs_runs(self):
        folder = self.book("omoo", "Omoo", done=["c001"])
        for job in (self.runner.queue.add("omoo"),
                    self.runner.queue.add_design("omoo", "a voice", "one line to read", "English")):
            with self.subTest(job=job["id"]):
                self.runner.active = job["id"]
                self.assertEqual(self.delete("omoo")[0], 409)
                self.assertTrue(os.path.isfile(os.path.join(narration.work_dir(folder), "c001", narration.DONE)))
                self.assertEqual(len(self.runner.queue.jobs()), 2)

    def test_a_book_another_process_narrates_is_not_deleted(self):
        folder = self.book("omoo", "Omoo")
        self.runner.queue.add("omoo")
        with narration.holding(folder):
            status, message = self.delete("omoo")
        self.assertEqual(status, 409)
        self.assertIn("is being narrated by", message)
        self.assertEqual((sorted(self.books()), len(self.runner.queue.jobs())), (["omoo"], 1))

    def test_a_book_whose_folder_cannot_be_renamed_is_left_whole_and_queued(self):
        self.book("omoo", "Omoo", done=["c001"])
        self.runner.queue.add("omoo")
        before = self.books()
        with mock.patch.object(library.os, "rename", side_effect=PermissionError(13, "Access is denied")):
            status, message = self.delete("omoo")
        self.assertEqual((status, message), (400, "omoo was not deleted: Access is denied. "
                                                  "Close any program that has one of its files open.\n"))
        self.assertEqual(sorted(os.listdir(self.root)), ["omoo"])
        self.assertEqual((self.books(), len(self.runner.queue.jobs())), (before, 1))

    def test_only_a_book_folder_can_be_deleted(self):
        self.book("omoo", "Omoo")
        self.runner.queue.add("omoo")
        atomic.write_bytes(os.path.join(self.root, "notes", "a.txt"), b"x")
        for name in ("notes", "queue.json", "..", "%2e%2e", "typee", ".omoo", "omoo/audio"):
            with self.subTest(name=name):
                self.assertEqual(self.delete(name)[0], 404)
        self.assertEqual(sorted(os.listdir(self.root)), ["notes", "omoo"])

    def test_the_sweep_removes_only_what_a_killed_delete_left(self):
        self.book("omoo", "Omoo")
        atomic.write_bytes(os.path.join(self.root, library.TRASH + "x", "book", "book.json"), b"{}")
        library.sweep(self.root)
        self.assertEqual(os.listdir(self.root), ["omoo"])


if __name__ == "__main__":
    unittest.main()
