import json
import os
import tempfile
import unittest
from unittest import mock

from booknar import atomic, book, cast, home, jobs, speakers


def write_book(folder, title="Moby-Dick"):
    b = book.from_chapters_json({"frontMatter": True, "chapters": [
        {"index": 0, "title": "Front", "paragraphs": [["Title words."]]},
        {"index": 1, "title": "Loomings", "paragraphs": [["Call me Ishmael.", "Some years ago."]]},
        {"index": 2, "title": "The Carpet-Bag", "paragraphs": [["I stuffed a shirt or two."]]}]},
        title=title, author="Herman Melville", source="S", source_sha256="0" * 64)
    atomic.write_json(os.path.join(folder, book.FILE), b)
    home.ensure(folder)


class Queue(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.join(self.tmp.name, "books")
        write_book(os.path.join(self.root, "moby-dick"))
        write_book(os.path.join(self.root, "typee"), title="Typee")
        self.state = os.path.join(self.tmp.name, "state")
        os.makedirs(self.state)
        self.q = jobs.Queue(self.root, folder=self.state)

    def ids(self, q=None):
        return [j["id"] for j in (q or self.q).jobs()]

    def test_jobs_keep_their_order_and_settings_across_a_restart(self):
        self.q.add("moby-dick", "1-2", 4)
        self.q.add("typee")
        self.q.set_running(True)
        again = jobs.Queue(self.root, folder=self.state)
        self.assertEqual(again.jobs(), [
            {"id": 1, "book": "moby-dick", "title": "Moby-Dick", "chapters": "1-2", "batch": 4},
            {"id": 2, "book": "typee", "title": "Typee", "chapters": None, "batch": None}])
        self.assertTrue(again.running)
        self.assertEqual(again.add("typee")["id"], 3)

    def test_a_reordered_queue_is_saved_in_its_new_order(self):
        for name in ("moby-dick", "typee", "moby-dick"):
            self.q.add(name)
        self.q.move(3, 0)
        self.assertEqual(self.ids(), [3, 1, 2])
        self.q.move(3, 99)
        self.assertEqual(self.ids(), [1, 2, 3])
        self.q.remove(2)
        self.assertEqual(self.ids(jobs.Queue(self.root, folder=self.state)), [1, 3])

    def test_removing_a_book_removes_each_of_its_jobs_and_no_other(self):
        self.q.add("moby-dick")
        self.q.add("typee")
        self.q.add("moby-dick", "1")
        self.q.add_design("moby-dick", "A calm voice", "One two three four five.", "English", 1)
        self.q.remove_book("moby-dick")
        self.assertEqual(self.ids(), [2])
        self.assertEqual(self.ids(jobs.Queue(self.root, folder=self.state)), [2])
        self.assertEqual(self.q.add("typee")["id"], 5)

    def test_the_queue_file_is_replaced_whole_and_leaves_no_temporary_file(self):
        self.q.add("moby-dick")
        self.assertEqual(sorted(os.listdir(self.root)), ["moby-dick", "typee"])
        self.assertEqual(os.listdir(self.state), ["queue.json"])
        with open(os.path.join(self.state, "queue.json"), encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual((saved["format"], saved["version"]), (jobs.FORMAT, jobs.VERSION))

    def test_a_book_is_found_from_the_current_folder_or_the_books_folder(self):
        here = os.getcwd()
        os.chdir(self.tmp.name)
        try:
            self.assertEqual(self.q.add("books/typee")["book"], "typee")
            self.assertEqual(self.q.add(os.path.join(self.root, "typee"))["book"], "typee")
        finally:
            os.chdir(here)
        self.assertEqual(self.q.add("typee")["book"], "typee")

    def test_a_folder_outside_the_books_folder_is_refused(self):
        outside = os.path.join(self.tmp.name, "elsewhere")
        write_book(outside)
        for folder in (outside, "../elsewhere", "moby-dick/../../elsewhere", ".", ""):
            with self.subTest(folder=folder), self.assertRaises(jobs.QueueError):
                self.q.add(folder)
        self.assertEqual(self.q.jobs(), [])

    def test_a_unc_path_is_refused_without_being_opened(self):
        with mock.patch("os.path.realpath", side_effect=AssertionError("opened")), \
                mock.patch("os.path.isfile", side_effect=AssertionError("opened")):
            for folder in (r"\\attacker\share\book", "//attacker/share/book"):
                with self.subTest(folder=folder), self.assertRaises(jobs.QueueError):
                    self.q.add(folder)

    def test_a_job_added_without_a_batch_size_is_saved_as_automatic(self):
        self.q.add("moby-dick")
        with open(self.q.path, encoding="utf-8") as f:
            [job] = json.load(f)["jobs"]
        self.assertIsNone(job["batch"])

    def test_a_queue_file_with_batch_sizes_loads_them_unchanged(self):
        saved = [{"id": 1, "book": "moby-dick", "title": "Moby-Dick", "chapters": None, "batch": 8},
                 {"id": 2, "book": "typee", "title": "Typee", "chapters": "1", "batch": 1}]
        with open(self.q.path, "w", encoding="utf-8") as f:
            json.dump({"format": jobs.FORMAT, "version": jobs.VERSION, "running": False, "next_id": 3,
                       "jobs": saved}, f)
        self.assertEqual(jobs.Queue(self.root, folder=self.state).jobs(), saved)

    def test_bad_chapters_or_batch_sizes_are_refused_and_nothing_is_saved(self):
        for chapters, batch in (("7", 8), ("x", 8), ("1", 0), ("1", 9), ("1", "8"), ("1", True), (19, 8)):
            with self.subTest(chapters=chapters, batch=batch), self.assertRaises(jobs.QueueError):
                self.q.add("moby-dick", chapters, batch)
        self.assertFalse(os.path.exists(os.path.join(self.state, "queue.json")))

    def test_an_unknown_job_is_not_found(self):
        with self.assertRaises(jobs.NotFound):
            self.q.remove(5)
        with self.assertRaises(jobs.NotFound):
            self.q.move(5, 0)

    def test_a_queue_file_of_another_format_is_refused(self):
        atomic.write_json(os.path.join(self.state, "queue.json"), {"format": "other", "version": 1})
        with self.assertRaises(jobs.QueueError):
            jobs.Queue(self.root, folder=self.state)
        atomic.write_bytes(os.path.join(self.state, "queue.json"), b"{not json")
        with self.assertRaises(jobs.QueueError):
            jobs.Queue(self.root, folder=self.state)

    def test_books_lists_each_book_folder_with_its_chapters(self):
        self.q.add("typee")
        found = self.q.books()
        self.assertEqual([b["book"] for b in found], ["moby-dick", "typee"])
        self.assertEqual([(c["number"], c["title"], c["sentences"], c["front_matter"]) for c in found[0]["chapters"]],
                         [(0, "Front", 1, True), (1, "Loomings", 2, False), (2, "The Carpet-Bag", 1, False)])



class SpeakersJobs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.join(self.tmp.name, "books")
        self.moby = os.path.join(self.root, "moby-dick")
        write_book(self.moby)
        write_book(os.path.join(self.root, "typee"), title="Typee")
        cast.set_speakers(self.moby, True)
        self.q = jobs.Queue(self.root)

    def queued(self, q=None):
        return [(j["id"], jobs.kind(j), j["book"], j.get("chapters")) for j in (q or self.q).jobs()]

    def attribute(self, number):
        with open(os.path.join(self.moby, book.FILE), encoding="utf-8") as f:
            chapter = json.load(f)["chapters"][number]
        atomic.write_json(cast.speakers_path(self.moby, chapter["id"]), speakers.record(
            chapter, speakers.identity("gemma"), {}, [], "2026-12-10T02:14:00Z"))

    def test_a_speakers_job_goes_directly_ahead_of_the_books_narration_job(self):
        self.q.add("typee")
        job = self.q.add("moby-dick", "1-2", 4)
        self.assertEqual(self.queued(jobs.Queue(self.root)), [
            (1, jobs.NARRATE, "typee", None), (2, jobs.SPEAKERS, "moby-dick", "1-2"),
            (3, jobs.NARRATE, "moby-dick", "1-2")])
        self.assertEqual(job["id"], 3)
        self.assertEqual(self.q.jobs()[1], {"id": 2, "kind": "speakers", "book": "moby-dick", "title": "Moby-Dick",
                                            "chapters": "1-2"})

    def test_no_speakers_job_is_added_while_a_queued_one_selects_every_chapter_that_waits(self):
        self.q.add("moby-dick")
        self.q.add("moby-dick", "2")
        self.assertEqual([k for _, k, _, _ in self.queued()], [jobs.SPEAKERS, jobs.NARRATE, jobs.NARRATE])

    def test_a_queued_speakers_job_for_fewer_chapters_does_not_stop_a_new_one(self):
        self.q.add("moby-dick", "1")
        self.q.add("moby-dick")
        self.assertEqual(self.queued(), [(1, jobs.SPEAKERS, "moby-dick", "1"), (2, jobs.NARRATE, "moby-dick", "1"),
                                         (3, jobs.SPEAKERS, "moby-dick", None), (4, jobs.NARRATE, "moby-dick", None)])

    def test_no_speakers_job_is_added_for_a_book_with_speakers_off_or_its_chapters_ready(self):
        self.q.add("typee")
        cast.set_speakers(self.moby, False)
        self.q.add("moby-dick")
        cast.set_speakers(self.moby, True)
        self.attribute(1)
        self.q.add("moby-dick", "1")
        self.assertEqual([k for _, k, _, _ in self.queued()], [jobs.NARRATE] * 3)
        self.q.add("moby-dick", "1-2")
        self.assertEqual([k for _, k, _, _ in self.queued()][3:], [jobs.SPEAKERS, jobs.NARRATE])

    def test_front_matter_does_not_wait_for_speakers_unless_named(self):
        self.attribute(1)
        self.attribute(2)
        self.q.add("moby-dick")
        self.assertEqual([k for _, k, _, _ in self.queued()], [jobs.NARRATE])

    def test_a_design_job_goes_ahead_of_a_speakers_job(self):
        self.q.add("moby-dick")
        self.q.add_design("typee", "A calm voice", "One two three four five.", "English", 1)
        self.assertEqual([k for _, k, _, _ in self.queued()], [jobs.DESIGN, jobs.SPEAKERS, jobs.NARRATE])


if __name__ == "__main__":
    unittest.main()
