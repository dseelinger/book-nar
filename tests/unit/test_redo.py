import array
import json
import os
import unittest
from unittest import mock

from booknar import engine, jobs, listen, manifest, narration, web
from tests.unit.test_encode import RATE, Book, FlacNamedWav, Killed
from tests.unit.test_web import FakeRunner, headers


class SeededLength(engine.FakeEngine):
    """Adds `seed % 7` hundredths of a second to every clip, so a new seed changes a clip's length."""

    def generate(self, texts, seed, voices):
        g = super().generate(texts, seed, voices)
        extra = round(seed % 7 * 0.01 * self.sample_rate)
        return g._replace(clips=[array.array("f", bytes(4 * (len(c) + extra))) for c in g.clips])


class RedoBook(Book):
    def narrate(self, **kw):
        self.engine = SeededLength(sample_rate=RATE)
        kw.setdefault("report", lambda *a: None)
        return narration.narrate(self.book_dir, open_engine=lambda: self.engine, writer=FlacNamedWav(),
                                 elite_running=lambda: False, **kw)

    def generated(self):
        return [(texts, seed) for texts, seed in self.engine.calls]

    def text(self, sid):
        return next(s["text"] for p in self.chapter(sid.split(".")[0])["paragraphs"] for s in p["sentences"]
                    if s["id"] == sid)

    def seeds(self, sid):
        lines = narration.read_lines(self.path("work", sid.split(".")[0], "done.jsonl"))
        return [r["seed"] for r in lines if r["id"] == sid]

    def offsets(self, m, cid):
        c = next(c for c in m["chapters"] if c["id"] == cid)
        return [(s["id"], s["start_s"], s["end_s"]) for p in c["paragraphs"] for s in p["sentences"]]

    def ids(self, m):
        return [[s["id"] for p in c["paragraphs"] for s in p["sentences"]] for c in m["chapters"]]


class Redo(RedoBook):
    def test_a_flagged_sentence_alone_is_made_again_and_the_offsets_after_it_move(self):
        self.narrate()
        self.update()
        before = self.manifest()
        sid = "c001.p001.s002"
        self.assertEqual(narration.flag(self.book_dir, sid)[0], 1)

        batches = []
        self.assertEqual(self.narrate(report=lambda kind, text, record: batches.append(record)), 1)
        self.assertEqual((batches[-1]["chapter_done"], batches[-1]["chapter_total"]), (5, 5))
        self.assertEqual(self.generated(), [([self.text(sid)], 1236)])
        self.assertEqual(self.seeds(sid), [1235, 1236])
        self.assertEqual(self.update(), ["c001"])
        after = self.manifest()

        self.assertEqual(self.ids(after), self.ids(before))
        old, new = self.offsets(before, "c001"), self.offsets(after, "c001")
        self.assertEqual(new[0], old[0])
        self.assertEqual(new[1][:2], old[1][:2])
        moved = round(new[1][2] - old[1][2], 3)
        self.assertNotEqual(moved, 0)
        for (_, start, end), (_, old_start, old_end) in zip(new[2:], old[2:]):
            self.assertEqual((round(start - old_start, 3), round(end - old_end, 3)), (moved, moved))
        self.assertEqual(self.offsets(after, "c002"), self.offsets(before, "c002"))
        self.assertIn(f"{sid}.1236.flac", [os.path.basename(p) for p in self.ffmpeg.listing])
        self.assertTrue(os.path.isfile(self.path("work", "c001", f"{sid}.flac")))
        self.assertEqual(self.narrate(), 0)

    def test_a_second_flag_makes_a_seed_unlike_every_earlier_one(self):
        self.narrate()
        sid = "c002.p001.s003"
        for _ in range(3):
            narration.flag(self.book_dir, sid)
            self.narrate()
        self.assertEqual(self.seeds(sid), [1240, 1241, 1242, 1243])

    def test_flagging_twice_before_a_run_makes_the_sentence_once(self):
        self.narrate()
        narration.flag(self.book_dir, "c002.p001.s001")
        narration.flag(self.book_dir, "c002.p001.s001")
        self.assertEqual(self.narrate(), 1)

    def test_a_flagged_sentence_is_made_alone_and_the_pending_ones_keep_their_batch_seed(self):
        self.narrate(numbers={1}, limit=2)
        narration.flag(self.book_dir, "c001.p001.s001")
        self.narrate(numbers={1})
        self.assertEqual([(len(texts), seed) for texts, seed in self.generated()], [(1, 1236), (3, 1237)])

    def test_a_sentence_not_yet_narrated_or_not_in_the_book_is_refused(self):
        self.narrate(numbers={1})
        for sid in ("c002.p001.s001", "c001.p009.s001", "nonsense", None):
            with self.subTest(sid=sid), self.assertRaises(narration.NarrationError):
                narration.flag(self.book_dir, sid)
        self.assertFalse(os.path.exists(self.path("work", "c002", "redo.jsonl")))

    def test_a_done_line_without_a_seed_cannot_be_flagged(self):
        self.narrate(numbers={1})
        sid = "c001.p001.s001"
        done = narration.read_done(self.path("work", "c001", "done.jsonl"))[sid]
        del done["seed"]
        narration.JsonLines(self.path("work", "c001", "done.jsonl")).append(done)
        with self.assertRaisesRegex(narration.NarrationError, "no seed"):
            narration.flag(self.book_dir, sid)

    def test_a_kill_after_a_redo_clips_rename_keeps_the_old_clip_in_use_and_the_rerun_makes_only_it(self):
        self.narrate()
        self.update()
        first, second = "c001.p001.s001", "c001.p002.s001"
        narration.flag(self.book_dir, first)
        narration.flag(self.book_dir, second)
        real = narration.JsonLines.append

        def append(log, record):
            if record.get("id") == second:
                raise Killed()
            real(log, record)

        with mock.patch.object(narration.JsonLines, "append", append), self.assertRaises(Killed):
            self.narrate()
        self.assertTrue(os.path.isfile(self.path("work", "c001", f"{second}.1236.flac")))
        self.assertEqual(self.update(), ["c001"])
        listed = [os.path.basename(p) for p in self.ffmpeg.listing if not os.path.basename(p).startswith("gap")]
        self.assertEqual(listed, [f"{first}.1236.flac", "c001.p001.s002.flac", "c001.p001.s003.flac",
                                  f"{second}.flac", "c001.p002.s002.flac"])

        self.assertEqual(self.narrate(), 1)
        self.assertEqual(self.generated(), [([self.text(second)], 1236)])
        self.assertEqual((self.seeds(first), self.seeds(second)), ([1235, 1236], [1235, 1236]))
        self.assertEqual(self.update(), ["c001"])
        self.assertEqual(self.narrate(), 0)


class Shown(RedoBook):
    def test_a_flag_is_shown_until_its_new_clip_is_encoded(self):
        self.narrate()
        self.update()
        manifest.write(self.book_dir, model="Base")
        sid = "c001.p002.s002"
        self.assertEqual(listen.flagged(self.book_dir, "c001"), [])
        narration.flag(self.book_dir, sid)
        self.assertEqual(listen.chapter(self.book_dir, "c001")["flagged"], [sid])
        self.narrate()
        self.assertEqual(listen.flagged(self.book_dir, "c001"), [sid])
        self.update()
        self.assertEqual(listen.flagged(self.book_dir, "c001"), [])

    def test_a_flag_already_encoded_is_not_shown_while_another_waits_for_its_encode(self):
        self.narrate()
        self.update()
        first, second = "c001.p001.s001", "c001.p002.s001"
        narration.flag(self.book_dir, first)
        self.narrate()
        self.update()
        narration.flag(self.book_dir, second)
        self.narrate()
        self.assertEqual(listen.flagged(self.book_dir, "c001"), [second])

    def test_the_contents_give_each_complete_chapter_a_version_that_changes_when_it_is_encoded_again(self):
        self.narrate()
        self.update()
        manifest.write(self.book_dir, model="Base")
        before = listen.contents(self.book_dir)["chapters"]
        self.assertEqual([(c["number"], c["complete"]) for c in before], [(0, False), (1, True), (2, True)])
        narration.flag(self.book_dir, "c002.p001.s001")
        self.narrate()
        self.update()
        after = listen.contents(self.book_dir)["chapters"]
        self.assertEqual(after[1]["version"], before[1]["version"])
        self.assertNotEqual(after[2]["version"], before[2]["version"])


class FlagApi(RedoBook):
    def setUp(self):
        super().setUp()
        self.narrate()
        self.runner = FakeRunner(jobs.Queue(self.tmp.name))
        self.api = web.Api(self.runner)

    def flag(self, body):
        h = headers(Host="127.0.0.1:8470", Content_Type="application/json")
        status, _, reply, _ = self.api.handle("POST", "/api/flag", h, json.dumps(body).encode())
        return status, reply.decode()

    def test_a_flag_records_a_redo_line_and_queues_its_chapter_once(self):
        status, reply = self.flag({"book": "book", "sentence": "c002.p001.s002"})
        self.assertEqual(status, 201)
        self.assertEqual(json.loads(reply)["job"]["chapters"], "2")
        self.assertEqual(list(narration.read_done(self.path("work", "c002", "redo.jsonl"))), ["c002.p001.s002"])
        self.assertEqual(self.flag({"book": "book", "sentence": "c002.p001.s003"})[0], 200)
        self.assertEqual([(j["book"], j["chapters"], j["batch"]) for j in self.runner.queue.jobs()],
                         [("book", "2", 1)])

    def test_a_flag_while_its_chapters_job_runs_queues_another(self):
        self.flag({"book": "book", "sentence": "c002.p001.s002"})
        self.runner.active = self.runner.queue.jobs()[0]["id"]
        self.assertEqual(self.flag({"book": "book", "sentence": "c002.p001.s003"})[0], 201)
        self.assertEqual(len(self.runner.queue.jobs()), 2)

    def test_a_flag_on_no_such_book_or_sentence_is_refused(self):
        self.assertEqual(self.flag({"book": "..", "sentence": "c002.p001.s002"})[0], 404)
        self.assertEqual(self.flag({"book": "nobook", "sentence": "c002.p001.s002"})[0], 404)
        self.assertEqual(self.flag({"book": "book", "sentence": "c009.p001.s001"})[0], 400)
        self.assertEqual(self.runner.queue.jobs(), [])


if __name__ == "__main__":
    unittest.main()
