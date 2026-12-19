"""Two PCs, each with a state folder of its own, on one books folder: one of them changes a book, and the
other plays it."""

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from booknar import (atomic, cast, cli, describe, design, encode, engine, export, home, importer, jobs, listen,
                     manifest, narration, narrator, runner, speakers, web)
from tests.unit.test_cast import make_book
from tests.unit.test_design import run_design
from tests.unit.test_encode import RATE, Book, FlacNamedWav
from tests.unit.test_home import OTHER, PC, tree
from tests.unit.test_jobs import write_book
from tests.unit.test_no_card import call
from tests.unit.test_runner import Worker, config, wait_for
from tests.unit.test_web import FakeRunner, headers

ELSEWHERE = "This book is narrated on DESKTOP-1. Change it there."
LINE = "The stars were bright tonight, and the long road home ran on beneath them, quiet and cold."


def lose(book_dir):
    """The synced `home.json` of the PC `OTHER`, which claimed the book at the same time."""
    home.claim(book_dir, *OTHER)


class TwoPcs(Book):
    """The PCs `PC`, where the test starts, and `OTHER` on the books folder that holds the book of `Book`."""

    def setUp(self):
        super().setUp()
        self.books = os.path.join(self.tmp.name, "books")
        os.mkdir(self.books)
        target = os.path.join(self.books, "book")
        os.rename(self.book_dir, target)
        self.book_dir = target
        self.states = {}
        for pc in (PC, OTHER):
            self.states[pc] = os.path.join(self.tmp.name, pc[1])
            atomic.write_json(os.path.join(self.states[pc], home.PC), {"id": pc[0], "name": pc[1]})
        self.addCleanup(home.use, home.use(self.states[PC]))

    def other(self):
        return home.using(self.states[OTHER])

    def queue(self):
        return jobs.Queue(self.books, folder=home.state())

    def api(self, **kw):
        kw.setdefault("encoder", lambda source, output, tags, duration_s: shutil.copyfile(source, output))
        return web.Api(FakeRunner(self.queue()), **kw)

    def get(self, path, **fields):
        return self.api().handle("GET", path, headers(Host="127.0.0.1:8470", **fields))

    def book(self):
        """The book as this PC's Library lists it."""
        return next(b for b in self.api().library.view({"running": False, "active": None, "jobs": []})["books"]
                    if b["book"] == "book")

    def ready(self):
        return [c["id"] for c in listen.contents(self.book_dir)["chapters"] if c["complete"]]

    def finish(self, **kw):
        """Narrates the book on this PC, from its queue, and encodes it."""
        self.queue().add("book")
        self.narrate(**kw)
        self.update()
        manifest.write(self.book_dir, model="Base")

    def work_files(self, pc):
        """The books whose work files the PC has."""
        folder = os.path.join(self.states[pc], home.BOOKS)
        return os.listdir(folder) if os.path.isdir(folder) else []

    def pc_of_the_book(self):
        found = home.read(self.book_dir)
        return found["pc"], found["pc_name"]


class Claim(TwoPcs):
    def test_the_first_job_of_each_kind_makes_the_book_this_pcs(self):
        kinds = {"narrate": lambda q: q.add("book"), "speakers": lambda q: q.add_speakers("book"),
                 "design": lambda q: q.add_design("book", "Warm.", LINE, "English"),
                 "voices": lambda q: q.add_voices("book")}
        cast.add_character(self.book_dir, "Ahab")
        unclaimed = home.read(self.book_dir)
        for kind, add in kinds.items():
            with self.subTest(kind=kind):
                atomic.write_json(os.path.join(self.book_dir, home.FILE), unclaimed)
                saved = []
                queue = self.queue()
                with mock.patch.object(queue, "_save", lambda: saved.append(self.pc_of_the_book())):
                    self.assertTrue(add(queue))
                self.assertEqual(saved, [PC])

    def test_a_refused_job_and_a_queue_that_is_not_kept_leave_the_book_without_a_pc(self):
        with self.assertRaises(jobs.QueueError):
            self.queue().add("book", "99")
        with self.assertRaises(jobs.QueueError):
            jobs.Queue(self.books, stored=False).add("book")
        self.assertEqual(self.pc_of_the_book(), (None, None))

    def test_both_pcs_change_a_book_that_has_no_pc(self):
        for name, pc in (("Ahab", PC), ("Ishmael", OTHER)):
            with home.using(self.states[pc]):
                self.assertEqual(call(self.api(), "POST", "/api/speakers/book/character", {"name": name})[0], 200)
                self.assertIsNone(self.book()["play_only"])
        self.assertEqual(self.pc_of_the_book(), (None, None))

    def test_a_job_queued_by_an_earlier_version_claims_its_book_before_its_worker_starts(self):
        queue = self.queue()
        unclaimed = home.read(self.book_dir)
        queue.add("book")
        atomic.write_json(os.path.join(self.book_dir, home.FILE), unclaimed)
        queue.set_running(True)
        seen = []

        def start(command):
            seen.append(self.pc_of_the_book())
            return Worker()

        r = self.runner(queue, start)
        r.run()
        wait_for(lambda: not queue.jobs())
        self.assertEqual(seen, [PC])

    def runner(self, queue, start):
        r = runner.Runner(queue, config=config(), start=start, elite_running=lambda: [],
                          gpu_memory=lambda: (16303, 2403), finisher=lambda *a, **kw: (lambda chapter: True), echo=None)
        self.addCleanup(r.close, 5)
        return r

    def test_a_queued_job_whose_book_now_names_another_pc_starts_no_worker_and_can_be_removed(self):
        queue = self.queue()
        job = queue.add("book")
        lose(self.book_dir)
        queue.set_running(True)
        r = self.runner(queue, self.fail)
        r.run()
        wait_for(lambda: r.status()["state"] == "failed")
        self.assertIn("This book is narrated on DESKTOP-2. Change it there.", r.status()["error"])
        self.assertEqual(self.pc_of_the_book(), OTHER)
        status, view = call(web.Api(r), "DELETE", f"/api/queue/{job['id']}")
        self.assertEqual((status, view["jobs"]), (200, []))


class Replaced(TwoPcs):
    def test_a_home_file_being_replaced_is_read_once_the_replace_is_done(self):
        path, real, refused = os.path.join(self.book_dir, home.FILE), open, []

        def busy(name, *args, **kw):
            if name == path and len(refused) < 3:
                refused.append(name)
                raise PermissionError(13, "Permission denied")
            return real(name, *args, **kw)

        with mock.patch("builtins.open", busy):
            self.assertIsNone(home.refusal(self.book_dir))
        self.assertEqual(len(refused), 3)

    def test_a_home_file_that_stays_refused_is_a_reason_not_to_change_the_book(self):
        with mock.patch.object(home, "READ_S", 0.0), \
                mock.patch("builtins.open", side_effect=PermissionError(13, "Permission denied")):
            self.assertIn("Permission denied", home.refusal(self.book_dir))


class Lost(TwoPcs):
    """The claim is lost while a job runs."""

    def narrate_and_lose(self, after):
        batches = []

        def report(kind, text, line):
            if kind == "batch":
                batches.append(line)
                if len(batches) == after:
                    lose(self.book_dir)

        with self.assertRaisesRegex(narration.Refused, "narrated on DESKTOP-2"):
            narration.narrate(self.book_dir, open_engine=lambda: engine.FakeEngine(sample_rate=RATE),
                              writer=FlacNamedWav(), elite_running=lambda: False, batch=1, report=report)
        return batches

    def test_narration_stops_at_the_next_batch_and_keeps_its_clips(self):
        self.queue().add("book")
        self.assertEqual(len(self.narrate_and_lose(after=3)), 3)
        done = narration.read_done(self.work("c001", narration.DONE))
        self.assertEqual(len(done), 3)
        for part_id, line in done.items():
            self.assertTrue(os.path.isfile(narration.clip_path(self.work("c001"), part_id, line, encode.EXTENSION)))
        lost = []
        finish = cli.finisher(self.book_dir, None, "Base", out=io.StringIO(), err=io.StringIO(), ffmpeg="none")
        lost.append(finish("c001"))
        lost.append(finish(None))
        self.assertEqual(lost, [False, False])
        self.assertEqual({encode.AUDIO, manifest.FILE} & set(os.listdir(self.book_dir)), set())

    def test_a_claim_lost_while_a_chapter_is_encoded_leaves_its_audio_and_the_manifest_as_they_were(self):
        self.finish(numbers={1})
        self.narrate()
        before = {name: data for name, data in tree(self.book_dir).items() if name != home.FILE}

        def ffmpeg(args):
            if "s16le" in args:
                lose(self.book_dir)
            return self.ffmpeg(args)

        clips = tree(self.work("c002"))
        with self.assertRaisesRegex(narration.Refused, "narrated on DESKTOP-2"):
            self.update(ffmpeg=ffmpeg)
        with self.assertRaises(narration.Refused):
            manifest.write(self.book_dir, model="Other")
        self.assertEqual({name: data for name, data in tree(self.book_dir).items() if name != home.FILE}, before)
        self.assertEqual(tree(self.work("c002")), clips)

    def test_a_design_job_writes_no_sample_after_it(self):
        self.queue().add_design("book", "Warm.", LINE, "English")
        designer = engine.FakeDesigner()
        real = designer.design

        def make(*args):
            if len(designer.calls) == 1:
                lose(self.book_dir)
            return real(*args)

        designer.design = make
        with self.assertRaises(narration.Refused):
            run_design(self.book_dir, [1, 2, 3], designer)
        self.assertEqual([c["seed"] for c in design.candidates(self.book_dir)], [1])

    def test_a_home_file_that_a_sync_is_replacing_does_not_end_the_run(self):
        self.queue().add("book")
        real, failed = home.elsewhere, []

        def elsewhere(book_dir):
            if len(failed) < 2:
                failed.append(book_dir)
                raise PermissionError(13, "in use")
            return real(book_dir)

        with mock.patch.object(home, "elsewhere", elsewhere):
            narration.keep(self.book_dir)
        with mock.patch.object(home, "elsewhere", side_effect=PermissionError(13, "in use")), \
                mock.patch.object(atomic, "RETRY_S", 0.0), self.assertRaises(PermissionError):
            narration.keep(self.book_dir)


class LostToGemma(unittest.TestCase):
    """The claim is lost while the language model answers."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.book_dir, _ = make_book(tmp.name)
        self.model_folder = os.path.join(tmp.name, "gemma")
        atomic.write_json(os.path.join(self.model_folder, "installed.json"), {"repo": "google/x", "revision": "abc"})
        cast.set_speakers(self.book_dir, True)

    def losing(self, reply):
        def answer(prompt, limit):
            lose(self.book_dir)
            return reply
        return speakers.FakeModel(answer)

    def test_a_speakers_job_writes_no_chapter_after_it(self):
        model = self.losing('{"narrators": [], "lines": {}}')
        with self.assertRaisesRegex(narration.Refused, "narrated on DESKTOP-2"):
            speakers.attribute(self.book_dir, model_folder=self.model_folder, open_model=lambda: model, numbers={4},
                               elite_running=lambda: [], report=lambda *a: None)
        self.assertFalse(os.path.exists(cast.speakers_path(self.book_dir, "c004")))

    def test_a_voices_job_writes_no_description_after_it(self):
        character = cast.add_character(self.book_dir, "Mr. Lorry")
        model = self.losing('{"voice": "A dry, precise man."}')
        with self.assertRaisesRegex(narration.Refused, "narrated on DESKTOP-2"):
            describe.describe(self.book_dir, {character: [1]}, model_folder=self.model_folder,
                              open_model=lambda: model, elite_running=lambda: [], report=lambda *a: None)
        self.assertIsNone(cast.read_description(self.book_dir, character))


class Finished(TwoPcs):
    """The book is narrated on `PC`, and the tests run on `OTHER`."""

    def setUp(self):
        super().setUp()
        self.finish()
        self.files = tree(self.book_dir)
        self.addCleanup(home.use, home.use(self.states[OTHER]))

    def unchanged(self):
        self.assertEqual(tree(self.book_dir), self.files)
        self.assertEqual(self.work_files(OTHER), [])

    def sent(self):
        """Every request that changes a book."""
        yield "DELETE", "/api/books/book", {}
        for path, body in (
                ("/api/queue", {"book": "book"}), ("/api/narrate", {"book": "book"}),
                ("/api/flag", {"book": "book", "sentence": "c001.p001.s001"}),
                ("/api/voice/design", {"book": "book", "description": "d", "ref_text": LINE, "language": "English"}),
                ("/api/voice/choose", {"book": "book", "seed": 1}),
                ("/api/voice/reuse", {"book": "book", "from": "mine"}),
                *((f"/api/speakers/book/{action}", {"name": "Ahab"}) for action in
                  ("find", "off", "remove", "character", "name", "voice", "voices", "assign", "reassign", "narrator",
                   "group"))):
            yield "POST", path, body

    def refuses_every_request(self, reason, but=()):
        api = self.api(recorder=mock.Mock(supported=True))
        for method, path, body in self.sent():
            if path not in but:
                with self.subTest(path=path):
                    self.assertEqual(call(api, method, path, body), (409, reason + "\n"))
        h = headers(Host="127.0.0.1:8470", Content_Type="application/octet-stream", Content_Length="4")
        sample = api.handle("POST", "/api/voice/sample?book=book&name=a.wav", h, b"RIFF")
        h = headers(Host="127.0.0.1:8470", Content_Type="application/json")
        recorded = api.handle("POST", "/api/record", h, b'{"book": "book"}', local=True)
        for reply in (sample, recorded):
            self.assertEqual((reply[0], reply[2].decode()), (409, reason + "\n"))
        api.recorder.start.assert_not_called()
        self.assertEqual(api.queue.jobs(), [])


class OnTheOtherPc(Finished):
    def test_every_request_that_changes_the_book_answers_409_and_changes_nothing(self):
        self.refuses_every_request(ELSEWHERE)
        self.unchanged()

    def test_a_recording_that_ends_after_the_claim_is_lost_makes_no_sample(self):
        with self.assertRaisesRegex(narration.Refused, "narrated on DESKTOP-1"):
            self.api().make_recorded("book", None, [0] * 10)
        self.unchanged()

    def test_the_queue_refuses_the_book_in_a_folder_inside_another(self):
        os.mkdir(os.path.join(self.books, "shelf"))
        shutil.copytree(self.book_dir, os.path.join(self.books, "shelf", "book"))
        status, reply = call(self.api(), "POST", "/api/queue", {"book": "shelf/book"})
        self.assertEqual((status, reply), (409, ELSEWHERE + "\n"))

    def run_command(self, *argv):
        path = os.path.join(self.tmp.name, "settings.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"state": self.states[OTHER], "python": "python.exe", "base_model": "Base",
                       "speakers_model": "gemma"}, f)
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            code = cli.main(["--settings", path, *argv])
        return code, err.getvalue()

    def test_every_command_that_changes_the_book_exits_one_and_changes_nothing(self):
        source = os.path.join(self.tmp.name, "t.txt")
        with open(source, "w", encoding="utf-8") as f:
            f.write("CHAPTER 1.\n\nWords here.\n\nCHAPTER 2.\n\nMore words.\n")
        with mock.patch("booknar.supervisor.supervise", side_effect=AssertionError("started")):
            for argv in (["import", source, "--replace", "--title", "T", "--author", "A"],
                         ["voice", "import", "--wav", self.wav, "--ref-text", "Words.", "--description", "d",
                          "--seed", "1", "--model", "m"],
                         ["narrate"], ["speakers"], ["speakers", "assign", "c001.p001.q1", "narrator"],
                         ["encode"], ["encode", "--force"], ["manifest"], ["export"], ["export", "--whole"]):
                with self.subTest(command=argv[0]):
                    self.assertEqual(self.run_command(*argv, "--book", self.book_dir),
                                     (1, f"booknar: {ELSEWHERE}\n"))
        self.unchanged()

    def test_the_library_and_listen_show_the_book_from_its_manifest_and_audio(self):
        with home.using(self.states[PC]):
            there = self.book()
            owned = listen.contents(self.book_dir)
        here = self.book()
        self.assertEqual((here["play_only"], here["elsewhere"], here["review"]), (ELSEWHERE, True, 0))
        for key in ("chapters", "sentences", "has_narrator"):
            self.assertEqual(here[key], there[key])
        self.assertEqual(here["sentences"], {"total": 9, "done": 9})
        self.assertEqual(listen.contents(self.book_dir), owned)
        status, contents = call(self.api(), "GET", "/api/listen/book")
        self.assertEqual((status, contents["play_only"]), (200, ELSEWHERE))
        status, chapter = call(self.api(), "GET", "/api/listen/book/c001")
        self.assertEqual((status, chapter["complete"], chapter["flagged"], chapter["speakers"]), (200, True, [], None))
        self.assertEqual(chapter["version"], owned["chapters"][1]["version"])
        self.unchanged()

    def test_the_audio_and_the_mp3_of_a_chapter_are_served(self):
        version = listen.contents(self.book_dir)["chapters"][1]["version"]
        self.assertTrue(version)
        path = "/api/listen/book/audio/001.opus"
        self.assertEqual(self.get(f"{path}?v={version}")[:3], (200, "audio/ogg", b"OggS part"))
        self.assertEqual(self.get(f"{path}?v={'0' * 64}")[0], 412)
        self.assertEqual(self.get("/api/listen/book/mp3/001.mp3")[:3], (200, "audio/mpeg", b"OggS part"))
        self.assertEqual(self.get("/api/listen/book/mp3/000.mp3")[0], 404)
        self.unchanged()

    def test_the_voice_and_speakers_pages_say_why_the_book_cannot_be_changed(self):
        for path in ("/api/voice/book", "/api/speakers/book"):
            with self.subTest(path=path):
                status, view = call(self.api(), "GET", path)
                self.assertEqual((status, view["play_only"]), (200, ELSEWHERE))
        self.unchanged()

    def test_its_voice_reads_a_book_of_this_pc(self):
        mine = os.path.join(self.books, "mine")
        write_book(mine)
        self.assertEqual(call(self.api(), "POST", "/api/voice/reuse", {"book": "mine", "from": "book"})[0], 200)
        self.assertEqual(narration.load_narrator(mine)[0]["narrator_hash"],
                         narration.load_narrator(self.book_dir)[0]["narrator_hash"])
        self.assertEqual(tree(self.book_dir), self.files)

    def test_a_flagged_sentence_and_its_redo_are_the_owners_and_not_shown_here(self):
        with home.using(self.states[PC]):
            narration.flag(self.book_dir, "c001.p001.s002")
            self.assertEqual(listen.chapter(self.book_dir, "c001")["flagged"], ["c001.p001.s002"])
        self.assertEqual(listen.chapter(self.book_dir, "c001")["flagged"], [])


class Added(TwoPcs):
    def test_a_book_added_on_one_pc_and_narrated_on_the_other_plays_on_the_first(self):
        source = os.path.join(self.tmp.name, "t.txt")
        with open(source, "w", encoding="utf-8") as f:
            f.write("CHAPTER 1.\n\nWords here.\n\nCHAPTER 2.\n\nMore words.\n")
        self.book_dir = os.path.join(self.books, "added")
        importer.import_file(source, self.book_dir, title="T", author="A")
        narrator.import_voice(self.book_dir, self.wav, ref_text="Words.", description="Warm.", seed=7, model="V")
        cast.set_speakers(self.book_dir, False)  # leaves this PC a state folder for the book, with no clip in it
        with self.other():
            self.queue().add("added")
            self.narrate()
            self.update()
            manifest.write(self.book_dir, model="Base")
        self.assertEqual(len(self.ready()), 2)
        self.assertIn("DESKTOP-2", home.play_only(self.book_dir))
        self.assertEqual(listen.chapter(self.book_dir, self.ready()[0])["flagged"], [])


class Arriving(TwoPcs):
    """A sync brings the manifest before the audio."""

    def setUp(self):
        super().setUp()
        self.finish()
        self.audio = self.path(encode.AUDIO, "001.opus")
        self.addCleanup(home.use, home.use(self.states[OTHER]))

    def test_a_chapter_whose_file_is_missing_or_has_another_size_is_not_ready_until_it_arrives(self):
        version = listen.version(self.book_dir, "c001")
        with open(self.audio, "rb") as f:
            data = f.read()
        books = self.api().library
        view = {"running": False, "active": None, "jobs": []}
        for change in (lambda: os.remove(self.audio), lambda: atomic.write_bytes(self.audio, data + b"more")):
            change()
            with self.subTest(size=os.path.exists(self.audio) and os.path.getsize(self.audio)):
                self.assertEqual(self.ready(), ["c002"])
                self.assertFalse(listen.chapter(self.book_dir, "c001")["complete"])
                self.assertNotIn("version", listen.chapter(self.book_dir, "c001"))
                self.assertIsNone(listen.version(self.book_dir, "c001"))
                self.assertEqual(books.view(view)["books"][0]["chapters"]["complete"], 1)
                self.assertIn(self.get(f"/api/listen/book/audio/001.opus?v={version}")[0], (404, 412))
                self.assertEqual(self.get("/api/listen/book/mp3/001.mp3")[0], 404)
                with self.assertRaises(export.ExportError):
                    export.plan(listen.contents(self.book_dir), {1})
        atomic.write_bytes(self.audio, data)
        self.assertEqual(self.ready(), ["c001", "c002"])
        self.assertEqual(books.view(view)["books"][0]["chapters"]["complete"], 2)

    def test_a_manifest_without_the_new_fields_plays(self):
        path = self.path(manifest.FILE)
        with open(path, encoding="utf-8") as f:
            m = json.load(f)
        for c in m["chapters"]:
            c.pop("audio_id", None)
            c.pop("file_bytes", None)
        atomic.write_json(path, m)
        self.assertEqual(self.ready(), ["c001", "c002"])
        self.assertTrue(listen.chapter(self.book_dir, "c001")["complete"])
        self.assertEqual(self.get("/api/listen/book/audio/001.opus?v=")[0], 200)
        self.assertEqual(self.get("/api/listen/book/mp3/001.mp3")[0], 200)


class NoWorkFiles(Finished):
    """The book names no other PC, but its folder is not in this PC's state folder."""

    def setUp(self):
        super().setUp()
        self.missing = os.path.join(self.states[OTHER], home.BOOKS, home.read(self.book_dir)["id"])

    def name(self, pc):
        atomic.write_json(os.path.join(self.book_dir, home.FILE),
                          dict(home.read(self.book_dir), pc=pc[0], pc_name=pc[1]))
        self.files = tree(self.book_dir)

    def reason(self):
        return (f"This book is narrated, but its work files are not on this PC: the folder {self.missing} is "
                f"missing. It can only be played here.")

    def test_narration_and_changes_are_refused_and_name_the_missing_folder(self):
        for pc in ((None, None), OTHER):
            with self.subTest(pc=pc):
                self.name(pc)
                self.refuses_every_request(self.reason(), but=("/api/books/book",))
                for change in (self.narrate, self.update, lambda: manifest.write(self.book_dir, model="Other"),
                               lambda: narration.take(self.book_dir)):
                    with self.assertRaises(narration.Refused) as refused:
                        change()
                    self.assertEqual(str(refused.exception), self.reason())
                self.unchanged()

    def test_the_book_plays_and_can_be_deleted(self):
        self.name((None, None))
        book = self.book()
        self.assertEqual((book["play_only"], book["elsewhere"], book["chapters"]["complete"]),
                         (self.reason(), False, 2))
        self.assertEqual(self.ready(), ["c001", "c002"])
        self.assertEqual(listen.chapter(self.book_dir, "c001")["flagged"], [])
        self.assertEqual(call(self.api(), "DELETE", "/api/books/book")[0], 200)
        self.assertFalse(os.path.exists(self.book_dir))

    def test_a_copied_state_folder_lets_the_book_be_narrated(self):
        self.name((None, None))
        books = self.api().library
        view = {"running": False, "active": None, "jobs": []}
        self.assertTrue(books.view(view)["books"][0]["play_only"])
        shutil.copytree(os.path.join(self.states[PC], home.BOOKS), os.path.join(self.states[OTHER], home.BOOKS))
        self.assertIsNone(books.view(view)["books"][0]["play_only"])
        self.assertEqual(self.narrate(), 0)

    def test_a_book_without_a_home_file_is_refused_too(self):
        os.remove(self.path(home.FILE))
        with self.assertRaisesRegex(narration.Refused, "no home.json"):
            self.narrate()
        self.assertEqual(self.ready(), ["c001", "c002"])


if __name__ == "__main__":
    unittest.main()
