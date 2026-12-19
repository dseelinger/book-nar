"""Copying a book into a second one with its own ID and work files."""

import contextlib
import errno
import json
import os
import shutil
import threading
import unittest
from unittest import mock

from booknar import (atomic, book, cast, copying, encode, export, home, jobs, library, listen, manifest, moving,
                     narration, record, runner, sentences, speakers, upload, web)
from tests.unit.test_encode import Killed
from tests.unit.test_home import OTHER, PC, tree
from tests.unit.test_jobs import write_book
from tests.unit.test_no_card import call
from tests.unit.test_runner import Worker, config, wait_for
from tests.unit.test_two_pcs import TwoPcs

TITLE = "T (copy)"
LOCKS = {narration.LOCK, speakers.LOCK}


def json_of(*path):
    with open(os.path.join(*path), encoding="utf-8") as f:
        return json.load(f)


class Copying(TwoPcs):
    """The book `book` in a books folder, `home.state()` being this PC's state folder."""

    def copy(self, title=TITLE, **kw):
        """Copies the book and returns the new folder's path."""
        return os.path.join(self.books, copying.copy(self.books, self.book_dir, title, pc=PC[0], **kw))

    @contextlib.contextmanager
    def at(self, folder):
        """Makes `folder` the book that `narrate`, `update` and the others work on."""
        before, self.book_dir = self.book_dir, folder
        try:
            yield
        finally:
            self.book_dir = before

    def both(self, folder):
        """The files of the book `folder` and its work files, without the lock files."""
        found = {("book", name): file for name, file in tree(folder).items()}
        found.update({("state", name): file for name, file in tree(home.folder(folder)).items()
                      if name not in LOCKS})
        return found

    def everything(self):
        """Every file in the books folder and the state folder but the lock files, and the folders there."""
        files = {name: file for root in (self.books, home.state()) for name, file in tree(root).items()
                 if os.path.basename(name) not in LOCKS}
        return files, sorted(os.listdir(self.books)), sorted(self.work_files(PC))

    def pending(self, folder):
        b = narration.load_book(folder)
        voice, _ = narration.load_narrator(folder)
        return [part.id for planned in narration.plan(b, b["chapters"], folder, narration.resolver(folder, voice),
                                                      encode.EXTENSION) for _, _, part in planned.pending]

    def same_but_titles(self, folder):
        """Asserts that the copy `folder` is whole."""
        renamed = {home.FILE, book.FILE, manifest.FILE}
        own = {("book", name) for name in renamed}
        copied, original = self.both(folder), self.both(self.book_dir)
        self.assertEqual({k: v for k, v in copied.items() if k not in own},
                         {k: v for k, v in original.items() if k not in own and not k[1].startswith(home.RUNS)})
        for name in renamed:
            self.assertEqual(("book", name) in copied, ("book", name) in original, name)


class Copy(Copying):
    def test_a_copy_of_a_finished_book_has_nothing_to_narrate_or_encode(self):
        self.finish()
        folder = self.copy()
        self.assertEqual(self.pending(folder), self.pending(self.book_dir))
        with self.at(folder):
            self.assertEqual((self.narrate(), self.update()), (0, []))
            self.assertEqual(self.ready(), ["c001", "c002"])
            self.assertEqual([listen.flagged(folder, c) for c in ("c001", "c002")], [[], []])
        self.assertEqual(home.refusal(folder), None)

    def test_a_copy_of_a_half_narrated_book_has_the_same_sentences_pending(self):
        self.queue().add("book")
        self.narrate(limit=4)
        waiting = self.pending(self.book_dir)
        self.assertGreater(len(waiting), 4)
        folder = self.copy()
        self.assertEqual(self.pending(folder), waiting)
        with self.at(folder):
            made = self.narrate()
        self.assertEqual(self.narrate(), made)
        self.assertGreater(made, 0)

    def test_the_copy_shows_the_same_sentences_as_flagged(self):
        self.finish()
        narration.flag(self.book_dir, "c001.p001.s002")
        narration.flag(self.book_dir, "c002.p001.s003")
        self.narrate(numbers={2})  # its new clip is newer than the chapter's file, which still has the old one
        shown = [listen.flagged(self.book_dir, c) for c in ("c001", "c002")]
        self.assertEqual(shown, [["c001.p001.s002"], ["c002.p001.s003"]])
        folder = self.copy()
        self.assertEqual([listen.flagged(folder, c) for c in ("c001", "c002")], shown)

    def test_changing_narrating_or_deleting_one_book_leaves_the_other_as_it_was(self):
        self.finish(numbers={1})
        cast.add_character(self.book_dir, "Ahab")
        folder = self.copy()
        original = self.book_dir

        def change():
            cast.add_character(self.book_dir, "Ishmael")
            narration.flag(self.book_dir, "c001.p001.s001")
            self.narrate()
            self.update()
            manifest.write(self.book_dir, model="Other")
            self.write_narrator("Other reference words.")

        books = library.Library(self.books)
        for changed, kept in ((folder, original), (original, folder)):
            with self.subTest(changed=os.path.basename(changed)), self.at(changed):
                before = self.both(kept)
                change()
                self.assertEqual(self.both(kept), before)
        third = self.copy("Third")
        before = self.both(original)
        work = home.folder(third)
        library.empty(books.discard(os.path.basename(third)))
        self.assertFalse(os.path.exists(work))
        self.assertEqual(self.both(original), before)
        before = self.both(folder)
        library.empty(books.discard("book"))
        self.assertEqual(self.both(folder), before)

    def test_a_book_with_no_narrator_or_no_work_files_is_copied(self):
        write_book(os.path.join(self.books, "typee"), title="Typee")
        source = os.path.join(self.books, "typee")
        for give_id in (True, False):
            with self.subTest(give_id=give_id):
                if not give_id:
                    os.remove(os.path.join(source, home.FILE))
                name = copying.copy(self.books, source, "Typee (copy)", pc=PC[0])
                folder = os.path.join(self.books, name)
                self.assertEqual(narration.load_book(folder)["title"], "Typee (copy)")
                self.assertEqual((home.read(folder)["pc"], home.refusal(folder)), (None, None))
                self.assertFalse(os.path.exists(narration.work_dir(folder)))
        self.assertIsNone(home.refusal(self.copy()))  # a narrator, and no work files

    def test_the_title_is_the_only_change_in_the_book_and_its_manifest(self):
        self.finish()
        folder = self.copy("Moby–Dick: “a copy”")
        self.assertEqual(os.path.basename(folder), "moby-dick-a-copy")
        b, m = json_of(folder, book.FILE), json_of(folder, manifest.FILE)
        self.assertEqual((b["title"], m["book"]["title"]), ("Moby–Dick: “a copy”",) * 2)
        self.assertEqual(dict(b, title="T"), json_of(self.book_dir, book.FILE))
        self.assertEqual(dict(m, book=dict(m["book"], title="T")), json_of(self.book_dir, manifest.FILE))

    def test_the_copy_has_its_own_id_the_same_pc_and_no_logs_locks_or_exports(self):
        self.finish()
        atomic.write_bytes(os.path.join(self.book_dir, export.FOLDER, "001.mp3"), b"mp3")
        atomic.write_bytes(os.path.join(self.book_dir, cast.SPEAKERS, speakers.LOCK), b"{}")
        folder = self.copy()
        ids = [home.read(f) for f in (self.book_dir, folder)]
        self.assertNotEqual(ids[0]["id"], ids[1]["id"])
        self.assertEqual(dict(ids[0], id=None), dict(ids[1], id=None))
        self.assertEqual(ids[1]["pc"], PC[0])
        self.assertEqual(sorted(os.listdir(home.folder(folder))), [home.WORK])
        self.assertEqual(set(os.listdir(self.book_dir)) - set(os.listdir(folder)), {export.FOLDER, cast.SPEAKERS})
        self.assertEqual([j["book"] for j in self.queue().jobs()], ["book"])

    def test_a_taken_folder_name_is_numbered(self):
        self.assertEqual([os.path.basename(self.copy()) for _ in range(3)], ["t-copy", "t-copy-2", "t-copy-3"])
        self.assertEqual(sorted(os.listdir(self.books)), ["book", "t-copy", "t-copy-2", "t-copy-3"])

    def test_a_manifest_that_cannot_be_read_is_copied_as_it_is(self):
        atomic.write_bytes(os.path.join(self.book_dir, manifest.FILE), b"{")
        with open(os.path.join(self.copy(), manifest.FILE), "rb") as f:
            self.assertEqual(f.read(), b"{")

    def test_a_chapter_encoded_during_the_copy_is_encoded_again_in_it(self):
        """A command-line run encodes its last chapter after it has released the narration lock."""
        self.finish()
        narration.flag(self.book_dir, "c001.p001.s002")
        self.narrate()
        real, encoded = moving.copy_files, []

        def copy_files(*args):
            real(*args)
            if not encoded:
                encoded.append(self.update())

        with mock.patch.object(moving, "copy_files", copy_files):
            folder = self.copy()
        self.assertEqual(encoded, [["c001"]])
        with self.at(folder):
            self.assertEqual(self.update(), ["c001"])

    def test_a_full_disk_leaves_the_original_whole_and_no_part_of_the_copy(self):
        self.finish()
        before = self.everything()
        real, step, failed = os.fsync, 0, 0
        while True:
            left = step

            def fsync(fd):
                nonlocal left
                if left == 0:
                    raise OSError(errno.ENOSPC, "No space left on device")
                left -= 1
                real(fd)

            with mock.patch.object(os, "fsync", fsync):
                try:
                    self.copy()
                    break
                except OSError:
                    failed += 1
            self.assertEqual(self.everything(), before, f"step {step}")
            step += 1
        self.assertGreater(failed, 15)

    def test_a_copy_killed_at_any_step_is_whole_or_gone_after_the_next_start(self):
        self.finish()
        before = self.everything()
        step = whole = 0
        finished = False
        while not finished:
            left = step

            def counted(real):
                def run(*args, **kw):
                    nonlocal left
                    if left == 0:
                        raise Killed()
                    left -= 1
                    return real(*args, **kw)
                return run

            patches = [mock.patch.object(os, name, counted(getattr(os, name)))
                       for name in ("replace", "rename", "remove", "unlink", "rmdir", "utime", "makedirs", "mkdir",
                                    "fsync")]
            for p in patches:
                p.start()
            try:
                self.copy()
                finished = True
            except Killed:
                pass
            finally:
                for p in patches:
                    p.stop()
            with self.subTest(step=step):
                upload.sweep(self.books, PC[0])
                self.assertIn(len(os.listdir(self.books)), (1, 2))
                folder = os.path.join(self.books, "t-copy")
                if os.path.isdir(folder):
                    whole += 1
                    self.same_but_titles(folder)
                    library.empty(library.Library(self.books).discard("t-copy"))
                self.assertEqual(self.everything(), before)
            step += 1
        self.assertGreater(step, 60)
        self.assertGreater(whole, 1)  # a kill after the copy has its name keeps it

    def test_work_files_that_cannot_be_removed_are_removed_at_the_next_start(self):
        self.finish()
        before = self.everything()
        mine = home.folder(self.book_dir)
        real = shutil.rmtree

        def copied():
            parent = os.path.dirname(mine)
            return any(tree(os.path.join(parent, n)) for n in os.listdir(parent) if n != os.path.basename(mine))

        def rmtree(path, *args, **kw):
            if not path.startswith(home.state()):
                real(path, *args, **kw)

        with mock.patch.object(shutil, "rmtree", rmtree), self.assertRaises(moving.Stopped):
            self.copy(stopped=copied)
        self.assertEqual(len(self.work_files(PC)), 2)
        upload.sweep(self.books, PC[0])
        self.assertEqual(self.everything(), before)

    def test_a_failed_copy_whose_home_json_is_in_use_is_removed_at_the_next_start(self):
        self.finish()
        before = self.everything()
        real, held = home._load, []

        def load(path):
            if held and upload.STAGING in path:
                raise PermissionError(errno.EACCES, "in use", path)
            return real(path)

        def copied(*args):
            real_copy(*args)
            held.append(True)
            raise OSError(errno.ENOSPC, "No space left on device")

        real_copy = moving.copy_files
        with mock.patch.object(home, "_load", load), mock.patch.object(moving, "copy_files", copied), \
                self.assertRaises(OSError):
            self.copy()
        self.assertEqual(len(self.work_files(PC)), 2)
        upload.sweep(self.books, PC[0])
        self.assertEqual(self.everything(), before)

    def test_the_sweep_keeps_the_work_files_of_a_copy_that_has_its_place(self):
        self.finish()
        folder = self.copy()
        held = upload.staging(self.books, PC[0])
        shutil.copytree(folder, os.path.join(held, upload.STAGED))
        before = self.both(folder)
        upload.sweep(self.books, PC[0])
        self.assertEqual(self.both(folder), before)
        self.assertFalse(os.path.exists(held))


class Requests(Copying):
    """The request, with a real `Runner` whose workers are fakes."""

    def setUp(self):
        super().setUp()
        write_book(os.path.join(self.books, "typee"), title="Typee")
        self.q = self.queue()
        self.commands = []
        self.runner = runner.Runner(self.q, config=config(), start=self.start, elite_running=lambda: [],
                                    gpu_memory=lambda: (16303, 2403),
                                    finisher=lambda *a, **kw: (lambda chapter: True), echo=None)
        self.addCleanup(self.runner.close, 5)
        self.web = web.Api(self.runner, pc=PC[0])

    def start(self, command):
        self.commands.append(os.path.basename(command[command.index("--book") + 1]))
        return Worker()

    def ask(self, title=TITLE, name="book"):
        return call(self.web, "POST", f"/api/books/{name}/copy", {"title": title})

    def entry(self, name="book"):
        return next(b for b in call(self.web, "GET", "/api/library")[1]["books"] if b["book"] == name)

    @contextlib.contextmanager
    def held_copy(self):
        """Holds a copy of the book before its first file for the `with` block. Gives a list that has the
        reply after it."""
        reached, go, replies = threading.Event(), threading.Event(), []
        real = moving.copy_files

        def copy_files(*args):
            reached.set()
            go.wait(10)
            real(*args)

        thread = threading.Thread(target=lambda: replies.append(self.ask()))
        with mock.patch.object(moving, "copy_files", copy_files):
            thread.start()
            try:
                self.assertTrue(reached.wait(10))
                yield replies
            finally:
                go.set()
                thread.join(10)

    def test_the_copy_is_in_the_library_and_not_in_the_queue(self):
        self.finish()
        self.q = None
        self.assertEqual(self.ask("  T \n (copy) "), (201, {"book": "t-copy", "title": TITLE}))
        original, copied = self.entry(), self.entry("t-copy")
        self.assertEqual(copied["title"], TITLE)
        for key in ("chapters", "sentences", "has_narrator", "play_only", "refused", "copying"):
            self.assertEqual(copied[key], original[key], key)
        self.assertIsNone(copied["queue"])

    def test_a_blank_or_too_long_title_is_refused(self):
        before = self.everything()
        for title in ("", "  \n", None, 7, "x" * (sentences.MOST_TITLE_CHARACTERS + 1)):
            with self.subTest(title=title):
                self.assertEqual(self.ask(title)[0], 409)
        self.assertEqual(self.everything(), before)
        self.assertEqual(self.ask("x" * sentences.MOST_TITLE_CHARACTERS)[0], 201)

    def refused(self, why, name="book"):
        before = self.everything()
        status, reply = self.ask(name=name)
        self.assertEqual((status, self.everything()), (409, before))
        self.assertIn(why, reply)

    def test_a_copy_is_refused_while_a_job_of_the_book_runs_or_its_files_are_moved(self):
        job = self.q.add("book")
        self.runner._job, self.runner._shown = job["id"], job
        self.refused("a job for the book is running")
        self.runner._job = None
        self.runner._moving = "book"
        self.refused("being moved")
        self.runner._moving = None
        self.assertEqual(self.ask()[0], 201)

    def test_a_copy_is_refused_while_another_process_holds_the_book(self):
        for hold, why in ((narration.holding, "being narrated by"), (speakers.holding, "being attributed by")):
            with self.subTest(why=why), hold(self.book_dir):
                self.refused(why)
        self.assertEqual(self.ask()[0], 201)

    def test_a_copy_is_refused_while_the_book_is_changed_or_a_voice_is_recorded_for_it(self):
        with self.runner.changing("book"), self.runner.changing("book"):
            self.refused("being changed")
        with mock.patch.object(self.web.recorder, "status",
                               return_value={"state": record.RECORDING, "book": "book"}):
            self.refused("being recorded")
            self.assertEqual(self.ask(name="typee")[0], 201)
        self.assertEqual(self.ask()[0], 201)

    def test_a_book_that_this_pc_must_not_change_is_not_copied_and_the_library_says_so(self):
        self.assertFalse(self.entry()["refused"])
        twin = os.path.join(self.books, "twin")
        shutil.copytree(self.book_dir, twin)
        self.refused("are copies of one book")
        self.assertEqual([self.entry(n)["refused"] for n in ("book", "twin", "typee")], [True, True, False])
        shutil.rmtree(twin)
        self.assertFalse(self.entry()["refused"])
        atomic.write_bytes(os.path.join(self.book_dir, home.WORK, "c001", narration.DONE), b"")
        self.refused("still in")
        self.assertTrue(self.entry()["refused"])
        shutil.rmtree(os.path.join(self.book_dir, home.WORK))
        home.claim(self.book_dir, *OTHER)
        self.refused("narrated on DESKTOP-2")
        self.assertTrue(self.entry()["refused"])

    def test_a_narrated_book_without_its_work_files_is_not_copied(self):
        self.finish()
        shutil.rmtree(home.folder(self.book_dir))
        self.refused("its work files are not on this PC")

    def test_a_failed_copy_answers_why_and_leaves_nothing(self):
        self.finish()
        before = self.everything()
        with mock.patch.object(os, "fsync", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            self.assertEqual(self.ask(), (400, "book was not copied: No space left on device\n"))
        self.assertEqual(self.everything(), before)
        self.assertFalse(self.entry()["copying"])

    def test_during_the_copy_the_original_plays_and_every_change_to_it_is_refused(self):
        self.finish()
        with self.held_copy() as replies:
            self.assertTrue(self.entry()["copying"])
            before = self.both(self.book_dir)
            for method, path, body in [
                    ("POST", "/api/books/book/copy", {"title": "Another"}), ("DELETE", "/api/books/book", {}),
                    ("POST", "/api/queue", {"book": "book"}), ("POST", "/api/narrate", {"book": "book"}),
                    ("POST", "/api/flag", {"book": "book", "sentence": "c001.p001.s001"}),
                    ("POST", "/api/voice/choose", {"book": "book", "seed": 1}),
                    ("POST", "/api/speakers/book/character", {"name": "Ahab"}),
                    ("POST", "/api/speakers/book/assign", {"quotation": "c001.p001.q1"})]:
                with self.subTest(path=path):
                    self.assertEqual(call(self.web, method, path, body), (409, runner.COPIED + "\n"))
            self.assertEqual(self.both(self.book_dir), before)
            self.assertEqual(call(self.web, "GET", "/api/listen/book")[0], 200)
            self.assertEqual(call(self.web, "GET", "/api/listen/book/c001")[0], 200)
            self.assertTrue(narration.holder(self.book_dir) and speakers.holder(self.book_dir))
        self.assertEqual(replies, [(201, {"book": "t-copy", "title": TITLE})])
        self.assertFalse(self.entry()["copying"])
        self.assertEqual(call(self.web, "POST", "/api/speakers/book/character", {"name": "Ahab"})[0], 200)

    def test_the_status_and_changes_to_other_books_are_answered_during_the_copy(self):
        with self.held_copy() as replies:
            for method, path, body in [("GET", "/api/status", None), ("GET", "/api/queue", None),
                                       ("POST", "/api/speakers/typee/character", {"name": "Toby"}),
                                       ("POST", "/api/queue", {"book": "typee"}),
                                       ("DELETE", "/api/books/typee", {})]:
                with self.subTest(path=path):
                    self.assertIn(call(self.web, method, path, body)[0], (200, 201))
            self.assertEqual(replies, [])

    def test_a_job_of_the_original_waits_for_the_copy_and_then_runs(self):
        self.q.add("book")
        self.q.add("typee")
        with self.held_copy():
            self.q.set_running(True)
            self.runner.run()
            wait_for(lambda: self.runner.status()["state"] == "copying")
            self.assertEqual((self.commands, self.q.running, len(self.q.jobs())), ([], True, 2))
        wait_for(lambda: not self.q.jobs())
        self.assertEqual(self.commands, ["book", "typee"])
        self.assertIsNone(self.runner.status()["error"])

    def test_a_queue_paused_while_it_waits_for_the_copy_stays_paused_after_it(self):
        self.q.add("book")
        with self.held_copy():
            self.q.set_running(True)
            self.runner.run()
            wait_for(lambda: self.runner.status()["state"] == "copying")
            self.runner.pause()
            self.assertEqual(self.runner.status()["state"], "paused")
        self.assertEqual((self.commands, self.q.running), ([], False))
        self.runner.start()
        wait_for(lambda: self.commands == ["book"])

    def test_a_design_job_of_another_book_runs_while_the_queue_waits_for_the_copy(self):
        self.q.add("book")
        with self.held_copy():
            self.q.set_running(True)
            self.runner.run()
            wait_for(lambda: self.runner.status()["state"] == "copying")
            self.runner.add_design("typee", "A calm voice", "One two three four five.", "English", 1)
            wait_for(lambda: self.commands == ["typee"] and self.runner.status()["state"] == "copying")
        wait_for(lambda: self.commands == ["typee", "book"])

    def test_a_copy_stops_when_the_server_quits_and_leaves_nothing(self):
        self.finish()
        before = self.everything()
        with self.held_copy() as replies:
            self.runner.quit()
        self.assertEqual(replies, [(409, "book-nar is quitting; book was not copied\n")])
        self.assertEqual(self.everything(), before)
        self.assertEqual(self.ask(), (409, "book-nar is quitting\n"))


if __name__ == "__main__":
    unittest.main()
