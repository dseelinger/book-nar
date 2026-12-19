"""A book's work files in this PC's state folder: finding them by the book's ID, and moving those of an
earlier version there."""

import errno
import json
import os
import shutil
import time
import unittest
from unittest import mock

from booknar import (atomic, encode, home, importer, jobs, library, listen, manifest, moving, narration, perpc, runner,
                     web)
from tests.unit.test_encode import Book, Killed
from tests.unit.test_jobs import write_book
from tests.unit.test_runner import Worker, config, wait_for
from tests.unit.test_web import FakeRunner, headers

PC = ("a" * 32, "DESKTOP-1")
OTHER = ("b" * 32, "DESKTOP-2")


def tree(folder):
    """Every file in `folder`: its relative path to its bytes and modification time."""
    found = {}
    for at, _, names in os.walk(folder):
        for name in names:
            path = os.path.join(at, name)
            with open(path, "rb") as f:
                found[os.path.relpath(path, folder)] = f.read(), os.stat(path).st_mtime_ns
    return found


def make_old(book_dir):
    """Puts the book's files where an earlier version kept them."""
    for name in (home.WORK, home.RUNS):
        source = os.path.join(home.folder(book_dir), name)
        if os.path.isdir(source):
            shutil.move(source, os.path.join(book_dir, name))
    shutil.rmtree(home.folder(book_dir), ignore_errors=True)
    os.remove(os.path.join(book_dir, home.FILE))


class State(Book):
    """The book of `Book` in a books folder, and a state folder of the test's own."""

    def setUp(self):
        super().setUp()
        self.state = os.path.join(self.tmp.name, "state")
        self.addCleanup(home.use, home.use(self.state))
        self.be(PC)

    def be(self, pc):
        """Makes the state folder that of the PC `pc`."""
        atomic.write_json(os.path.join(self.state, home.PC), {"id": pc[0], "name": pc[1]})

    def old(self, name=home.WORK):
        return os.path.join(self.book_dir, name)

    def new(self, name=home.WORK):
        return os.path.join(home.folder(self.book_dir), name)

    def make_old(self, **kw):
        """Narrates the book, all of it unless `kw` says otherwise, and encodes the finished chapters, as
        an earlier version. Returns its work files."""
        self.narrate(**kw)
        self.update()
        manifest.write(self.book_dir, model="Base")
        make_old(self.book_dir)
        with open(self.old() + "/" + narration.LOCK, "w", encoding="ascii") as f:
            f.write("{}")
        return {name: file for name, file in tree(self.old()).items() if name != narration.LOCK}

    def made(self):
        """The book folders in the state folder."""
        return os.listdir(os.path.join(self.state, home.BOOKS))

    def move(self, pc=PC, **kw):
        moving.move(self.book_dir, *pc, **kw)

    def other_drive(self):
        """Makes the state folder another drive, where a rename from the book's folder fails."""
        real = atomic.rename

        def rename(source, target):
            if source.startswith(self.book_dir + os.sep) and target.startswith(self.state):
                raise OSError(errno.EXDEV, "another drive")
            real(source, target)

        return mock.patch.object(atomic, "rename", rename)


class Id(State):
    def test_an_import_gives_the_book_an_id_and_no_pc(self):
        folder = os.path.join(self.tmp.name, "imported")
        source = os.path.join(self.tmp.name, "t.txt")
        with open(source, "w", encoding="utf-8") as f:
            f.write("CHAPTER 1.\n\nWords here.\n\nCHAPTER 2.\n\nMore words.\n")
        importer.import_file(source, folder, title="T", author="A")
        with open(os.path.join(folder, "home.json"), encoding="utf-8") as f:
            record = json.load(f)
        self.assertRegex(record.pop("id"), "^[0-9a-f]{32}$")
        self.assertEqual(record, {"format": "booknar-home", "version": 1, "pc": None, "pc_name": None})
        before = home.read(folder)
        importer.import_file(source, folder, title="T", author="A", replace=True)
        self.assertEqual(home.read(folder), before)

    def test_a_renamed_or_moved_book_folder_keeps_its_work_files(self):
        self.narrate()
        for name in ("renamed", os.path.join("elsewhere", "book")):
            target = os.path.join(self.tmp.name, name)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            os.rename(self.book_dir, target)
            self.book_dir = target
            self.assertEqual(self.narrate(), 0)

    def test_the_book_folder_gets_no_work_files_logs_or_locks(self):
        before = set(os.listdir(self.book_dir))
        self.narrate()
        self.assertEqual(set(os.listdir(self.book_dir)), before)
        self.assertEqual(sorted(os.listdir(home.folder(self.book_dir))), [narration.LOCK, "runs", "work"])

    def test_a_process_without_a_state_folder_stops_and_writes_nothing_in_the_book(self):
        before = tree(self.book_dir)
        with home.using(None):
            for call in (self.narrate, self.update, lambda: narration.work_dir(self.book_dir),
                         lambda: narration.holder(self.book_dir), lambda: listen.version(self.book_dir, "c001")):
                with self.subTest(call=call), self.assertRaises(home.NoState):
                    call()
        self.assertEqual(tree(self.book_dir), before)

    def test_a_home_file_that_cannot_be_read_refuses_the_book_and_is_kept(self):
        self.narrate(numbers={1})
        path = os.path.join(self.book_dir, home.FILE)
        record = home.read(self.book_dir)
        no_pc = {key: value for key, value in record.items() if key != "pc"}
        for data in (b"{", b"{}", json.dumps(dict(record, id="../..")).encode(), json.dumps(no_pc).encode()):
            with self.subTest(data=data):
                atomic.write_bytes(path, data)
                with self.assertRaisesRegex(narration.Refused, "home.json"):
                    self.narrate()
                with open(path, "rb") as f:
                    self.assertEqual(f.read(), data)

    def test_an_id_made_by_another_process_meanwhile_is_kept(self):
        os.remove(os.path.join(self.book_dir, home.FILE))
        real, theirs = atomic.create_json, {}

        def create(path, record):
            theirs.update(record, id="c" * 32)
            atomic.write_json(path, theirs)
            return real(path, record)

        with mock.patch.object(atomic, "create_json", create):
            self.assertEqual(home.ensure(self.book_dir)["id"], "c" * 32)
        self.assertEqual([n for n in os.listdir(self.book_dir) if n.endswith(".tmp")], [])


class Move(State):
    def test_a_finished_book_has_nothing_to_narrate_or_encode_after_the_move(self):
        files = self.make_old()
        self.move()
        self.assertFalse(os.path.exists(self.old()))
        self.assertFalse(os.path.exists(self.old(home.RUNS)))
        self.assertEqual(tree(self.new()), files)
        self.assertEqual(len(os.listdir(self.new(home.RUNS))), 1)
        self.assertEqual((self.narrate(), self.update()), (0, []))
        self.assertEqual([c["complete"] for c in manifest.build(self.book_dir, model="Base")["chapters"]],
                         [False, True, True])
        record = home.read(self.book_dir)
        self.assertEqual((record["pc"], record["pc_name"]), PC)

    def test_a_book_with_pending_sentences_makes_only_those_after_the_move(self):
        self.make_old(limit=3)
        self.move()
        self.assertEqual(self.narrate(), 6)

    def test_on_one_drive_the_folder_is_renamed(self):
        self.make_old()
        with mock.patch.object(moving, "_copy", side_effect=AssertionError):
            self.move()
        self.assertTrue(os.path.isdir(self.new()))

    def test_across_drives_the_old_folder_is_removed_only_after_a_whole_copy_has_its_name(self):
        files = self.make_old()
        removed = []
        real = moving._remove

        def remove(folder):
            if folder == self.old():
                removed.append(tree(self.new()))
            real(folder)

        with self.other_drive(), mock.patch.object(moving, "_remove", remove):
            self.move()
        self.assertEqual(removed, [files])
        self.assertEqual(tree(self.new()), files)
        self.assertFalse(os.path.exists(self.old()))
        self.assertEqual(sorted(os.listdir(home.folder(self.book_dir))), ["runs", "work"])
        self.assertEqual((self.narrate(), self.update()), (0, []))
        self.assertEqual(listen.flagged(self.book_dir, "c001"), [])

    def killed_moves(self, across):
        """Moves the book again and again from the start, killed one step later each time, and finishes
        each at the next start. Returns how many steps a move has."""
        files = self.make_old(limit=8)
        backup = os.path.join(self.tmp.name, "backup")
        shutil.copytree(self.book_dir, backup)
        step = 0
        while True:
            shutil.rmtree(self.book_dir)
            shutil.rmtree(self.state, ignore_errors=True)
            self.be(PC)
            shutil.copytree(backup, self.book_dir)
            left = step

            def counted(real):
                def call(*args, **kw):
                    nonlocal left
                    if left == 0:
                        raise Killed()
                    left -= 1
                    return real(*args, **kw)
                return call

            patches = [mock.patch.object(where, name, counted(getattr(where, name)))
                       for where, name in ((os, "replace"), (os, "rename"), (os, "remove"), (os, "unlink"),
                                           (os, "rmdir"), (os, "utime"), (os, "makedirs"))]
            with self.other_drive() if across else mock.patch.object(moving, "_copy", side_effect=AssertionError):
                for p in patches:
                    p.start()
                try:
                    self.move()
                    finished = True
                except Killed:
                    finished = False
                finally:
                    for p in patches:
                        p.stop()
                with self.subTest(step=step):
                    self.move()
                    self.assertEqual(tree(self.new()), files)
                    self.assertFalse(os.path.exists(self.old()))
                    self.assertFalse(os.path.exists(self.old(home.RUNS)))
                    self.assertEqual(home.read(self.book_dir)["pc"], PC[0])
                    self.assertEqual(sorted(os.listdir(home.folder(self.book_dir))), ["runs", "work"])
                    self.assertEqual(self.narrate(), 1)
            if finished:
                return step
            step += 1

    def test_a_rename_killed_at_any_step_finishes_at_the_next_start(self):
        self.assertGreater(self.killed_moves(across=False), 3)

    def test_a_copy_killed_at_any_step_finishes_at_the_next_start(self):
        self.assertGreater(self.killed_moves(across=True), 30)

    def test_two_folders_that_differ_are_both_kept_and_named_in_the_refusal(self):
        self.make_old()
        self.move()
        for change in ("missing", "another size"):
            with self.subTest(change=change):
                shutil.rmtree(self.old(), ignore_errors=True)
                shutil.copytree(self.new(), self.old())
                clip = os.path.join(self.old(), "c001", "c001.p001.s001.flac")
                if change == "missing":
                    os.rename(clip, clip + ".mine")
                else:
                    atomic.write_bytes(clip, b"another size")
                before = tree(self.old()), tree(self.new())
                with self.assertRaises(narration.Refused) as refused:
                    self.move()
                self.assertEqual((tree(self.old()), tree(self.new())), before)
                for message in (str(refused.exception), home.refusal(self.book_dir)):
                    self.assertIn(self.old(), message)
                    self.assertIn(self.new(), message)
                with self.assertRaises(narration.Refused):
                    self.narrate()

    def test_an_old_folder_whose_every_file_was_moved_is_removed(self):
        files = self.make_old()
        shutil.copytree(self.old(), os.path.join(self.tmp.name, "left"))
        self.move()
        shutil.move(os.path.join(self.tmp.name, "left"), self.old())
        os.remove(os.path.join(self.old(), "c001", "done.jsonl"))
        self.move()
        self.assertFalse(os.path.exists(self.old()))
        self.assertEqual(tree(self.new()), files)

    def test_a_full_disk_leaves_the_old_folder_whole_and_no_partial_copy(self):
        files = self.make_old()
        copied = []

        def fsync(fd, real=os.fsync):
            copied.append(fd)
            if len(copied) > 6:
                raise OSError(errno.ENOSPC, "No space left on device")
            real(fd)

        with self.other_drive(), mock.patch.object(os, "fsync", fsync), self.assertRaises(OSError):
            self.move()
        self.assertEqual(tree(self.old()), files)
        self.assertNotIn(moving.TEMP + "work", os.listdir(home.folder(self.book_dir)))
        with self.assertRaises(narration.Refused):
            self.narrate()

    def test_a_book_of_another_pc_is_left_where_it_is(self):
        self.make_old()
        home.ensure(self.book_dir, *OTHER)
        before = tree(self.book_dir)
        self.move()
        self.assertEqual(tree(self.book_dir), before)
        self.assertEqual(self.made(), [])
        self.assertIn("DESKTOP-2", home.refusal(self.book_dir))

    def test_a_folder_with_only_the_lock_is_removed_and_names_no_pc(self):
        os.remove(os.path.join(self.book_dir, home.FILE))
        atomic.write_bytes(os.path.join(self.old(), narration.LOCK), b"{}")
        self.move()
        self.assertFalse(os.path.exists(self.old()))
        self.assertIsNone(home.read(self.book_dir)["pc"])
        self.assertIsNone(home.refusal(self.book_dir))

    def test_a_book_an_earlier_version_is_narrating_is_not_moved(self):
        self.make_old()
        before = tree(self.book_dir)
        with narration.locked(os.path.join(self.old(), narration.LOCK), str):
            with self.assertRaises(narration.Held):
                self.move()
            self.assertIn("is being narrated by", narration.holder(self.book_dir))
        self.assertEqual(set(tree(self.book_dir)), set(before))

    def test_until_it_is_moved_a_book_shows_its_old_files_and_refuses_every_change_to_them(self):
        self.make_old()
        before = tree(self.book_dir)
        self.assertEqual(len([c for c in manifest.build(self.book_dir, model="Base")["chapters"] if c["complete"]]), 2)
        self.assertEqual(listen.chapter(self.book_dir, "c001")["flagged"], [])
        for change in (self.narrate, self.update, lambda: narration.flag(self.book_dir, "c001.p001.s001"),
                       lambda: manifest.write(self.book_dir, model="Other")):
            with self.subTest(change=change), self.assertRaisesRegex(narration.Refused, "still in"):
                change()
        self.assertEqual(tree(self.book_dir), before)


class Twice(State):
    """Two folders with one `home.json`, as a copy made in Explorer has."""

    def setUp(self):
        super().setUp()
        self.narrate()
        self.copy = os.path.join(self.tmp.name, "copy")
        shutil.copytree(self.book_dir, self.copy)

    def test_neither_is_narrated_or_changed_and_the_refusal_names_both(self):
        for folder in (self.book_dir, self.copy):
            with self.subTest(folder=folder), self.assertRaises(narration.Refused) as refused:
                with narration.holding(folder):
                    pass
            self.assertIn(self.book_dir, str(refused.exception))
            self.assertIn(self.copy, str(refused.exception))

    def test_deleting_one_keeps_the_work_files_and_deleting_the_other_removes_them(self):
        books = library.Library(self.tmp.name)
        files = tree(self.new())
        library.empty(books.discard("copy"))
        self.assertEqual(tree(self.new()), files)
        self.assertEqual(self.narrate(), 0)
        work = home.folder(self.book_dir)
        library.empty(books.discard("book"))
        self.assertFalse(os.path.exists(work))


class Deleted(State):
    def test_a_delete_killed_before_the_work_files_are_gone_is_finished_by_the_sweep(self):
        self.narrate()
        work = home.folder(self.book_dir)
        library.Library(self.tmp.name).discard("book")
        self.assertTrue(os.path.isdir(work))
        library.sweep(self.tmp.name)
        self.assertFalse(os.path.exists(work))
        self.assertEqual([n for n in os.listdir(self.tmp.name) if n.startswith(library.TRASH)], [])


class Requests(State):
    def setUp(self):
        super().setUp()
        self.runner = FakeRunner(jobs.Queue(self.tmp.name))
        self.api = web.Api(self.runner)

    def send(self, path, body, method="POST"):
        h = headers(Host="127.0.0.1:8470", Content_Type="application/json")
        status, _, reply, _ = self.api.handle(method, path, h, json.dumps(body).encode())
        return status, reply.decode()

    def test_every_request_that_changes_a_book_not_moved_yet_answers_409_and_changes_nothing(self):
        self.make_old()
        before = tree(self.book_dir)
        sent = [("/api/queue", {"book": "book"}), ("/api/narrate", {"book": "book"}),
                ("/api/flag", {"book": "book", "sentence": "c001.p001.s001"}),
                ("/api/voice/design", {"book": "book", "description": "d", "ref_text": "Some words to read.",
                                       "language": "English"}),
                ("/api/voice/choose", {"book": "book", "seed": 1}), ("/api/voice/reuse", {"book": "book", "from": "x"}),
                *((f"/api/speakers/book/{action}", {"name": "Ahab"}) for action in
                  ("find", "off", "remove", "character", "name", "voice", "voices", "assign", "reassign", "narrator",
                   "group"))]
        for path, body in sent:
            with self.subTest(path=path):
                status, reply = self.send(path, body)
                self.assertEqual(status, 409)
                self.assertIn("still in", reply)
        h = headers(Host="127.0.0.1:8470", Content_Type="application/octet-stream", Content_Length="4")
        self.assertEqual(self.api.handle("POST", "/api/voice/sample?book=book&name=a.wav", h, b"RIFF")[0], 409)
        self.assertEqual((tree(self.book_dir), self.runner.queue.jobs()), (before, []))

    def test_the_library_counts_the_sentences_of_a_book_before_and_after_its_move(self):
        self.make_old()

        def done():
            entry, = self.api.library.view(self.runner.queue_view())["books"]
            return entry["sentences"]["done"]

        self.assertEqual(done(), 9)
        self.move()
        self.assertEqual(done(), 9)

    def test_a_deleted_books_work_files_are_deleted(self):
        self.narrate()
        work = home.folder(self.book_dir)
        self.assertEqual(self.send("/api/books/book", {}, "DELETE")[0], 200)
        self.assertFalse(os.path.exists(work))

    def test_a_book_whose_home_file_cannot_be_read_stays_in_the_library(self):
        atomic.write_bytes(os.path.join(self.book_dir, home.FILE), b"{")
        entry, = self.api.library.view(self.runner.queue_view())["books"]
        self.assertEqual((entry["book"], entry["sentences"]), ("book", {"total": 9, "done": 0}))


class Startup(State):
    """The move in the runner's thread."""

    def runner(self, queue=None):
        self.commands = []

        def start(command):
            self.commands.append((command, os.path.exists(self.old())))
            return Worker()

        self.queue = queue or jobs.Queue(self.tmp.name)
        r = runner.Runner(self.queue, config=config(), start=start, elite_running=lambda: [],
                          gpu_memory=lambda: (16303, 2403), finisher=lambda *a, **kw: (lambda chapter: True), echo=None)
        self.addCleanup(r.close, 5)
        return r

    def test_the_first_start_moves_the_books_and_gives_each_an_id_with_the_queue_stopped(self):
        self.make_old()
        other = os.path.join(self.tmp.name, "other")
        write_book(other)
        os.remove(os.path.join(other, home.FILE))
        self.runner().run()
        wait_for(lambda: home.read(other))
        self.assertEqual(home.read(self.book_dir)["pc"], perpc.pc_id(self.state))
        self.assertIsNone(home.read(other)["pc"])
        self.assertEqual(self.narrate(), 0)

    def test_a_book_whose_home_file_cannot_be_read_does_not_keep_the_next_from_moving(self):
        self.make_old()
        damaged = os.path.join(self.tmp.name, "a-damaged")
        write_book(damaged)
        record = home.read(damaged)
        del record["pc"]
        atomic.write_json(os.path.join(damaged, home.FILE), record)
        atomic.write_bytes(os.path.join(damaged, home.WORK, "c001", narration.DONE), b"")
        self.runner().run()
        wait_for(lambda: home.refusal(self.book_dir) is None)
        self.assertEqual(self.narrate(), 0)
        self.assertTrue(os.path.isfile(os.path.join(damaged, home.WORK, "c001", narration.DONE)))

    def test_a_started_queue_takes_no_job_before_the_books_are_moved(self):
        r = self.runner()
        self.queue.add("book")
        self.make_old()
        self.queue.set_running(True)
        r.run()
        wait_for(lambda: self.commands)
        command, unmoved = self.commands[0]
        self.assertFalse(unmoved)
        self.assertEqual(command[command.index("--state") + 1], self.state)

    def test_a_book_that_cannot_be_moved_fails_its_job_with_the_reason_and_starts_no_worker(self):
        r = self.runner()
        self.queue.add("book")
        self.make_old()
        self.queue.set_running(True)
        with mock.patch.object(moving, "_move", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            r.run()
            wait_for(lambda: r.status()["state"] == "failed")
        self.assertIn("still in", r.status()["error"])
        self.assertEqual(sum("No space left" in line for line in r.log.tail()), 1)
        self.assertEqual(self.commands, [])
        self.assertTrue(r._thread.is_alive())

    def test_a_server_that_closes_during_a_copy_leaves_the_old_folder_whole(self):
        files = self.make_old()
        r = self.runner()
        real = moving._copy

        def copy(old, temp, stopped):
            if old == self.old():
                r.quit()
            real(old, temp, stopped)

        with self.other_drive(), mock.patch.object(moving, "_copy", copy):
            r.run()
            r._thread.join(5)
        self.assertFalse(r._thread.is_alive())
        self.assertEqual(tree(self.old()), files)
        self.assertFalse(os.path.exists(self.new()))

    def test_a_book_is_not_deleted_while_its_files_are_moved(self):
        r = self.runner()
        r._moving = "book"
        with self.assertRaises(runner.Busy):
            r.remove_book("book", self.fail)

    def test_a_pc_whose_card_cannot_narrate_moves_nothing(self):
        self.make_old()
        before = tree(self.book_dir)

        class Server:
            def __init__(self, address, handler_class):
                pass

            def serve_forever(self):
                time.sleep(0.2)

            def server_close(self):
                pass

        with mock.patch("sys.stdout"):
            web.serve("127.0.0.1", 8470, books=self.tmp.name, state=self.state, server_class=Server,
                      card_check=lambda: ("no card", "no card"))
        self.assertEqual(tree(self.book_dir), before)
        self.assertEqual(self.made(), [])


class Flagged(State):
    def test_an_audio_file_with_another_time_flags_no_sentence(self):
        """A sync or a copy may give the audio file any modification time."""
        self.narrate()
        self.update()
        sid = "c001.p001.s002"
        narration.flag(self.book_dir, sid)
        self.narrate()
        audio = self.path(encode.AUDIO, "001.opus")
        for t in (1_000_000_000, 4_000_000_000):
            os.utime(audio, (t, t))
            self.assertEqual(listen.flagged(self.book_dir, "c001"), [sid])


if __name__ == "__main__":
    unittest.main()
