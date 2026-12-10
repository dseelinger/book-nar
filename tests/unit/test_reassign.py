import json
import os
import unittest

from booknar import cast, encode, jobs, listen, manifest, web
from tests.unit.test_cast import LORRY_LINE
from tests.unit.test_encode import FakeFfmpeg
from tests.unit.test_voiced_parts import PROSS_LINE, VoicedBook
from tests.unit.test_web import FakeRunner, headers


class Reassign(VoicedBook):
    """c004 narrated in the cast's voices and encoded, served over the API."""

    def setUp(self):
        super().setUp()
        self.cast_lorry_and_pross()
        self.record()
        self.runner = FakeRunner(jobs.Queue(os.path.join(self.root, "books")))
        self.api = web.Api(self.runner)

    def record(self):
        """What a narration job does: narrates, encodes and writes the manifest."""
        made = self.narrate()
        encode.update(self.book_dir, ids={"c004"}, ffmpeg=FakeFfmpeg())
        manifest.write(self.book_dir, model="Base")
        return made

    def reassign(self, quotation, character):
        h = headers(Host="127.0.0.1:8470", Content_Type="application/json")
        body = json.dumps({"quotation": quotation, "character": character}).encode()
        status, _, reply, _ = self.api.handle("POST", "/api/speakers/tale/reassign", h, body)
        return status, json.loads(reply) if status == 200 else reply.decode()

    def chapter_page(self):
        status, _, reply, _ = self.api.handle("GET", "/api/listen/tale/c004", headers(Host="127.0.0.1:8470"))
        self.assertEqual(status, 200, reply)
        return json.loads(reply)

    def flagged(self):
        return listen.flagged(self.book_dir, "c004")

    def jobs(self):
        return [(j["book"], j["chapters"]) for j in self.runner.queue.jobs()]

    def said(self, sentence_id):
        found = self.chapter_page()["speakers"]["sentences"][sentence_id]
        return [(q["id"], q["character"], q["name"]) for q in found]

    def test_listen_gives_the_speaker_of_each_quotation_in_a_sentence(self):
        self.assertEqual(self.said(LORRY_LINE), [("c004.p099.q1", "k1", "Mr. Lorry"),
                                                 ("c004.p099.q2", "k1", "Mr. Lorry")])
        self.assertEqual(self.said(PROSS_LINE), [("c004.p100.q1", "k2", "Miss Pross")])
        speakers = self.chapter_page()["speakers"]
        self.assertEqual(speakers["sentences"][PROSS_LINE][0]["text"], "“A likely thing, too!”")
        self.assertEqual(speakers["characters"], [{"id": "k1", "name": "Mr. Lorry"},
                                                  {"id": "k2", "name": "Miss Pross"}])
        self.assertEqual(self.chapter_page()["flagged"], [])

    def test_a_chapter_still_opens_when_a_voice_record_is_missing(self):
        os.remove(os.path.join(self.book_dir, cast.VOICES, f"{self.pross}.json"))
        page = self.chapter_page()
        self.assertEqual((page["complete"], page["flagged"], page["speakers"]), (True, [], None))

    def test_a_book_with_speakers_off_names_no_speakers(self):
        cast.set_speakers(self.book_dir, False)
        self.assertIsNone(self.chapter_page()["speakers"])

    def test_assigning_a_quotation_leaves_only_its_parts_pending(self):
        status, reply = self.reassign("c004.p099.q1", "k2")
        self.assertEqual((status, reply["flagged"]), (200, [LORRY_LINE]))
        self.assertEqual(self.pending(), [f"{LORRY_LINE}.part1"])
        self.assertEqual(self.said(LORRY_LINE)[0], ("c004.p099.q1", "k2", "Miss Pross"))
        self.assertEqual(self.jobs(), [("tale", "4")])

    def test_a_reassigned_sentence_is_shown_until_the_chapters_file_holds_its_new_parts(self):
        self.reassign("c004.p099.q1", "k2")
        self.assertEqual(self.chapter_page()["flagged"], [LORRY_LINE])
        self.assertEqual(self.narrate(), 1)
        self.assertEqual(self.flagged(), [LORRY_LINE])
        self.record()
        self.assertEqual(self.flagged(), [])

    def test_a_quotation_given_back_to_the_narrator_is_shown_though_its_old_clip_serves(self):
        status, reply = self.reassign("c004.p100.q1", cast.NARRATOR)
        self.assertEqual((status, reply["flagged"]), (200, [PROSS_LINE]))
        self.assertEqual(self.pending(), [])
        self.assertEqual(self.jobs(), [("tale", "4")])
        self.assertEqual(self.record(), 0)
        self.assertEqual(self.flagged(), [])
        self.assertEqual(self.said(PROSS_LINE), [("c004.p100.q1", cast.NARRATOR, None)])

    def test_a_change_of_speaker_in_the_same_voice_waits_for_nothing(self):
        self.reassign("c004.p100.q1", cast.NARRATOR)
        self.record()
        self.runner.queue.remove(self.runner.queue.jobs()[0]["id"])
        cast.add_character(self.book_dir, "Jerry")
        status, reply = self.reassign("c004.p100.q1", "k3")
        self.assertEqual((status, reply, self.jobs()), (200, {"flagged": [], "job": None}, []))
        self.assertEqual(self.said(PROSS_LINE), [("c004.p100.q1", "k3", "Jerry")])

    def assigned_elsewhere(self, quotation, character):
        """An assignment that queues nothing, then another chapter's job rewriting the manifest."""
        cast.assign_line(self.book_dir, quotation, character)
        manifest.write(self.book_dir, model="Base")

    def test_a_stale_page_queues_a_chapter_whose_file_lacks_a_joined_sentence(self):
        self.assigned_elsewhere("c004.p100.q1", cast.NARRATOR)
        status, reply = self.reassign("c004.p100.q1", cast.NARRATOR)
        self.assertEqual((status, self.pending(), self.jobs()), (200, [], [("tale", "4")]))
        self.assertEqual(self.record(), 0)
        self.assertTrue(self.chapter_page()["complete"])

    def test_assigning_back_queues_a_chapter_the_manifest_lists_as_incomplete(self):
        self.assigned_elsewhere("c004.p099.q1", "k2")
        status, _ = self.reassign("c004.p099.q1", "k1")
        self.assertEqual((status, self.pending(), self.jobs()), (200, [], [("tale", "4")]))
        self.assertEqual(self.record(), 0)
        self.assertTrue(self.chapter_page()["complete"])

    def test_assigning_back_before_a_run_generates_nothing(self):
        self.reassign("c004.p099.q1", "k2")
        status, reply = self.reassign("c004.p099.q1", "k1")
        self.assertEqual((status, reply["flagged"], self.pending()), (200, [], []))
        self.assertEqual(self.narrate(), 0)

    def test_two_assignments_in_a_chapter_queue_one_job(self):
        self.reassign("c004.p099.q1", "k2")
        self.reassign("c004.p100.q1", "k1")
        self.assertEqual(self.jobs(), [("tale", "4")])

    def test_an_unknown_quotation_or_character_is_refused_and_queues_nothing(self):
        self.assertEqual(self.reassign("c004.p099.q9", "k2")[0], 404)
        self.assertEqual(self.reassign(None, "k2")[0], 404)
        self.assertEqual(self.reassign("c004.p099.q1", "k9")[0], 404)
        self.assertEqual((self.flagged(), self.jobs()), ([], []))


if __name__ == "__main__":
    unittest.main()
