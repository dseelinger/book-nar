import contextlib
import io
import json
import os
import tempfile
import unittest
import urllib.parse

from booknar import (atomic, cast, cli, clips, design, home, jobs, library, narration, narrator, parts, runner,
                     runtime, settings, speakers_worker, web)
from tests.unit.test_cast import REAL, make_book, wav
from tests.unit.test_design import run_design
from tests.unit.test_jobs import write_book
from tests.unit.test_runtime import FakeProcess
from tests.unit.test_web import FakeRunner, headers

PROPOSED = {"c004.p016.q1": "Mr. Lorry", "c004.p099.q1": "Mr. Lorry", "c004.p099.q2": "Mr. Lorry",
            "c004.p100.q1": "the strong woman", "c004.p100.q2": "Miss Pross"}


class Case(unittest.TestCase):
    """A Tale of Two Cities' chapter c004 with every sentence narrated in the narrator's voice."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.book_dir, self.voice = make_book(self.tmp)
        self.root = os.path.join(self.tmp, "books")
        self.book = narration.load_book(self.book_dir)
        self.chapter = self.book["chapters"][4]
        self.runner = FakeRunner(jobs.Queue(self.root))
        self.api = web.Api(self.runner)

    def call(self, method, target, body=None, host="127.0.0.1:8470", api=None):
        fields = {"Host": host}
        data = b""
        if method != "GET":
            fields["Content-Type"] = "application/json"
            data = json.dumps(body or {}).encode()
        status, content_type, reply, _ = (api or self.api).handle(method, target, headers(**fields), data)
        if content_type == "application/json":
            return status, json.loads(reply)
        return status, reply if content_type == web.WAV else reply.decode()

    def post(self, action, **body):
        return self.call("POST", f"/api/speakers/tale/{action}", body)

    def view(self):
        status, view = self.call("GET", "/api/speakers/tale")
        self.assertEqual(status, 200, view)
        return view

    def unattributed(self):
        status, review = self.call("GET", "/api/speakers/tale/review")
        self.assertEqual(status, 200, review)
        return [line["id"] for c in review["chapters"] for line in c["lines"]]

    def speakers(self, lines=PROPOSED, chapter=None, narrators=()):
        c = chapter or self.chapter
        atomic.write_json(cast.speakers_path(self.book_dir, c["id"]), {
            "format": "booknar-speakers", "version": 1, "chapter": c["id"], "chapter_sha": c["sha256"],
            "input_sha": "i", "backend": "fake", "model": "fake", "revision": "r", "quantization": None,
            "prompt_version": 3, "made_at": "2026-12-10T02:14:00Z",
            "lines": {q: {"speaker": n} for q, n in lines.items()},
            "narrators": [{"from": f, "name": n} for f, n in narrators]})

    def give(self, character_id, name):
        return cast.give_voice(self.book_dir, character_id, wav(self.tmp, f"{name}.wav"), ref_text=f"{name} speaks.",
                               description=name, seed=1, model="VoiceDesign")

    def cast_lorry(self):
        """Speakers on, with Mr. Lorry a character with a voice and the proposals of `PROPOSED`."""
        cast.add_character(self.book_dir, "Mr. Lorry")
        voice = self.give("k1", "lorry")
        cast.set_speakers(self.book_dir, True)
        self.speakers()
        return voice

    def resolver(self):
        return parts.Resolver(self.book_dir, self.voice)

    def pending(self):
        (planned,) = narration.plan(self.book, [self.chapter], self.book_dir, self.resolver(), "flac")
        return [part.id for _, _, part in planned.pending]

    def narrate(self):
        """Records every part of c004 as done in the voice it now has."""
        folder = os.path.join(narration.work_dir(self.book_dir), "c004")
        log = narration.JsonLines(os.path.join(folder, narration.DONE))
        for _, wanted in self.resolver().chapter(self.chapter).sentences:
            for part in wanted:
                with open(narration.clip_path(folder, part.id, None, clips.FlacWriter.extension), "wb") as f:
                    f.write(b"x")
                log.append({"id": part.id, **parts.stamp(part)})


class SpeakersOnAndOff(Case):
    def test_finding_speakers_turns_them_on_and_queues_a_job_ahead_of_the_books_narration(self):
        self.call("POST", "/api/queue", {"book": "tale"})
        status, reply = self.post("find")
        self.assertEqual((status, reply["setup"], reply["job"]["kind"]), (201, False, "speakers"))
        self.assertTrue(cast.is_on(cast.read(self.book_dir)))
        self.assertEqual([j.get("kind", "narrate") for j in self.runner.queue.jobs()], ["speakers", "narrate"])
        self.post("find")
        self.assertEqual(len(self.runner.queue.jobs()), 2)
        self.assertEqual([j["id"] for j in self.view()["jobs"]], [reply["job"]["id"]])

    def test_finding_queues_no_job_when_every_chapter_has_speakers(self):
        for chapter in self.book["chapters"]:
            self.speakers({}, chapter)
        status, reply = self.post("find")
        self.assertEqual((status, reply["job"], self.runner.queue.jobs()), (201, None, []))
        self.assertTrue(self.view()["on"])

    def test_turning_speakers_off_needs_the_count_of_sentences_to_be_generated_again(self):
        self.cast_lorry()
        self.narrate()
        status, preview = self.post("off", preview=True)
        self.assertEqual((status, preview["regenerate"]), (200, 2))  # the sentences of p016 and p099
        self.assertTrue(self.view()["on"])
        status, message = self.post("off", confirm=1)
        self.assertEqual(status, 409)
        self.assertIn("2 sentences", message)
        self.assertTrue(self.view()["on"])
        self.assertEqual(self.post("off", confirm=2), (200, {"regenerate": 2}))
        self.assertFalse(self.view()["on"])

    def test_speakers_stay_on_while_the_book_is_narrated(self):
        self.post("find")
        with narration.holding(self.book_dir):
            status, message = self.post("off")
        self.assertEqual(status, 409)
        self.assertIn("is being narrated", message)
        self.assertTrue(self.view()["on"])

    def test_the_new_endpoints_answer_only_this_computer(self):
        for method, target in (("GET", "/api/speakers/tale"), ("GET", "/api/speakers/tale/review"),
                               ("POST", "/api/speakers/tale/find")):
            with self.subTest(target=target):
                self.assertEqual(self.call(method, target, host="evil.example")[0], 403)
        self.assertIsNone(cast.read(self.book_dir))

    def test_a_book_that_does_not_exist_has_no_speakers(self):
        self.assertEqual(self.call("GET", "/api/speakers/none")[0], 404)
        self.assertEqual(self.call("POST", "/api/speakers/none/character", {"name": "A"})[0], 404)


class CastList(Case):
    def rows(self):
        return [(r["id"], r["name"], r["lines"]) for r in self.view()["cast"]]

    def test_names_that_no_character_has_are_listed_with_their_lines_most_first(self):
        self.speakers()
        self.assertEqual(self.rows(), [(None, "Mr. Lorry", 3), (None, "Miss Pross", 1),
                                       (None, "the strong woman", 1)])

    def test_a_name_is_made_a_character_and_another_name_added_to_it(self):
        self.speakers()
        status, reply = self.post("character", name="Miss Pross")
        self.assertEqual((status, reply["character"]), (200, "k1"))
        self.assertEqual(self.post("name", character="k1", name="the strong woman")[0], 200)
        self.assertEqual(self.rows(), [(None, "Mr. Lorry", 3), ("k1", "Miss Pross", 2)])
        self.assertEqual(self.view()["cast"][1]["aliases"], ["Miss Pross", "the strong woman"])

    def test_adding_a_name_of_a_character_with_a_voice_says_how_many_parts_are_generated_again(self):
        cast.add_character(self.book_dir, "Miss Pross")
        self.give("k1", "pross")
        cast.set_speakers(self.book_dir, True)
        self.speakers()
        self.narrate()
        status, reply = self.post("name", character="k1", name="the strong woman")
        self.assertEqual(status, 200)
        self.assertEqual(reply["again"], len(self.pending()))
        self.assertGreater(reply["again"], 0)
        self.assertEqual({p.split(".")[1] for p in self.pending()}, {"p100"})

    def test_a_name_another_character_has_and_an_unknown_character_are_refused(self):
        self.post("character", name="Mr. Lorry")
        self.post("character", name="Miss Pross")
        self.assertEqual(self.post("name", character="k2", name="mr. lorry")[0], 400)
        self.assertEqual(self.post("character", name="  ")[0], 400)
        self.assertEqual(self.post("name", character="k9", name="Jarvis")[0], 404)


class Voices(Case):
    def setUp(self):
        super().setUp()
        run_design(self.book_dir, [1, 2])
        cast.add_character(self.book_dir, "Mr. Lorry")
        cast.set_speakers(self.book_dir, True)
        self.speakers()

    def hash_of(self, seed):
        return design.candidate_hash(design.read(self.book_dir, seed))

    def voices(self):
        return [(v["from"], v["voice"]) for v in cast.read(self.book_dir)["characters"][0]["voices"]]

    def test_a_voices_request_naming_one_of_two_characters_without_a_voice_queues_only_that_one(self):
        cast.add_character(self.book_dir, "Jerry")
        status, reply = self.post("voices", characters=["k2"])
        self.assertEqual((status, [c["id"] for c in reply["job"]["characters"]]), (201, ["k2"]))
        self.assertEqual([[c["id"] for c in j["characters"]] for j in self.runner.queue.jobs()], [["k2"]])

    def test_a_voices_request_whose_characters_are_not_a_list_of_ids_is_refused(self):
        self.assertEqual(self.post("voices", characters="k1")[0], 400)

    def test_the_voice_page_lists_the_candidates_for_a_character(self):
        run_design(self.book_dir, [3, 4], character="k1")
        status, view = self.call("GET", "/api/voice/tale?character=k1")
        self.assertEqual((status, view["character"]["name"], view["narrator"]), (200, "Mr. Lorry", None))
        self.assertEqual([(c["seed"], c["current"]) for c in view["candidates"]], [(3, False), (4, False)])
        self.assertEqual(self.call("GET", "/api/voice/tale?character=k9")[0], 404)

    def listed(self, query=""):
        status, view = self.call("GET", f"/api/voice/tale{query}")
        self.assertEqual(status, 200, view)
        return [c["seed"] for c in view["candidates"]], [j["id"] for j in view["jobs"]]

    def design_job(self, character):
        return self.call("POST", "/api/voice/design", {"book": "tale", "description": "A voice.",
                                                       "ref_text": "A line to read.", "language": "English",
                                                       "character": character})

    def test_each_voice_page_lists_only_the_samples_made_for_its_speaker(self):
        cast.add_character(self.book_dir, "Miss Pross")
        run_design(self.book_dir, [3], character="k1")
        run_design(self.book_dir, [4], character="k2")
        self.assertEqual([self.listed(q)[0] for q in ("", "?character=k1", "?character=k2")],
                         [[1, 2], [3], [4]])

    def test_a_design_job_shows_only_on_the_page_of_its_speaker(self):
        cast.add_character(self.book_dir, "Miss Pross")
        status, job = self.design_job("k1")
        self.assertEqual((status, job["character"]), (201, "k1"))
        self.assertEqual([self.listed(q)[1] for q in ("", "?character=k1", "?character=k2")],
                         [[], [job["id"]], []])

    def test_a_design_job_for_a_character_the_cast_does_not_have_is_refused(self):
        self.assertEqual(self.design_job("k9")[0], 404)
        self.assertEqual(self.runner.queue.jobs(), [])

    def test_the_speakers_and_voice_pages_name_the_books_author(self):
        self.assertTrue(self.book["author"])
        for target in ("/api/speakers/tale", "/api/voice/tale", "/api/voice/tale?character=k1"):
            with self.subTest(target=target):
                status, view = self.call("GET", target)
                self.assertEqual((status, view["author"]), (200, self.book["author"]))

    def test_a_voice_change_needs_the_count_of_parts_to_be_generated_again(self):
        status, preview = self.post("voice", character="k1", seed=1, preview=True)
        self.assertEqual(status, 200)
        count = preview["regenerate"]
        self.assertGreater(count, 0)
        self.assertEqual(self.voices(), [])
        status, message = self.post("voice", character="k1", seed=1)
        self.assertEqual(status, 409)
        self.assertIn(f"{count} narrated parts", message)
        self.assertEqual(self.voices(), [])
        status, reply = self.post("voice", character="k1", seed=1, confirm=count)
        self.assertEqual((status, reply["regenerate"]), (200, count))
        self.assertEqual(self.voices(), [(None, self.hash_of(1))])
        self.assertEqual(len(self.pending()), count)
        self.assertEqual({p.split(".")[1] for p in self.pending()}, {"p016", "p099"})

    def test_a_second_voice_takes_the_paragraph_it_starts_from(self):
        count = self.post("voice", character="k1", seed=1, preview=True)[1]["regenerate"]
        self.post("voice", character="k1", seed=1, confirm=count)
        self.narrate()
        body = {"character": "k1", "seed": 2, "from": "c004.p099"}
        count = self.post("voice", preview=True, **body)[1]["regenerate"]
        self.assertEqual(self.post("voice", confirm=count, **body)[0], 200)
        self.assertEqual(self.voices(), [(None, self.hash_of(1)), ("c004.p099", self.hash_of(2))])
        self.assertEqual({p.split(".")[1] for p in self.pending()}, {"p099"})
        self.assertEqual(self.post("voice", character="k1", seed=1, **{"from": "c004.p999"})[0], 404)

    def test_a_voice_change_is_refused_while_the_book_is_narrated(self):
        with narration.holding(self.book_dir):
            status, message = self.post("voice", character="k1", seed=1, confirm=1)
        self.assertEqual(status, 409)
        self.assertIn("is being narrated", message)
        self.assertEqual(self.voices(), [])

    def test_a_voice_that_does_not_exist_is_refused(self):
        self.assertEqual(self.post("voice", character="k1", seed=9)[0], 404)
        self.assertEqual(self.post("voice", character="k9", seed=1)[0], 404)
        self.assertEqual(self.post("voice", character="k1", seed="1")[0], 400)

    def test_a_character_takes_another_books_narrator_or_character_voice(self):
        other = os.path.join(self.root, "moby-dick")
        write_book(other)
        record = narrator.import_voice(other, wav(self.tmp, "ahab.wav"), ref_text="Call me Ishmael.",
                                       description="Salty.", seed=3, model="VoiceDesign")
        cast.add_character(other, "Ahab")
        cast.give_voice(other, "k1", wav(self.tmp, "captain.wav"), ref_text="Thar she blows.", description="Loud.",
                        seed=4, model="VoiceDesign")
        reuse = self.call("GET", "/api/voice/tale?character=k1")[1]["reuse"]
        self.assertEqual([(r["book"], r["character"], r["voice"] == "narrator") for r in reuse],
                         [("moby-dick", None, True), ("moby-dick", "Ahab", False)])
        body = {"character": "k1", "book": "moby-dick", "voice": reuse[1]["voice"]}
        count = self.post("voice", preview=True, **body)[1]["regenerate"]
        self.assertEqual(self.post("voice", confirm=count, **body)[0], 200)
        self.assertEqual(self.voices(), [(None, reuse[1]["voice"])])
        status, clip = self.call("GET", f"/api/voice/tale/voices/{reuse[1]['voice']}.wav")
        self.assertEqual((status, clip[:4]), (200, b"RIFF"))
        count = self.post("voice", character="k1", book="moby-dick", voice="narrator", preview=True)[1]["regenerate"]
        status, reply = self.post("voice", character="k1", book="moby-dick", voice="narrator", confirm=count)
        self.assertEqual((status, reply["voice"]), (200, record["narrator_hash"]))
        self.assertEqual(self.post("voice", character="k1", book="moby-dick", voice="0" * 64)[0], 404)


class LinesAndNarrators(Case):
    def test_an_assigned_line_is_no_longer_unattributed_and_only_its_parts_are_pending(self):
        self.cast_lorry()
        self.narrate()
        self.assertIn("c004.p022.q1", self.unattributed())
        self.assertEqual(self.pending(), [])
        status, reply = self.post("assign", quotation="c004.p022.q1", character="k1")
        self.assertEqual((status, reply["assigned"]), (200, 1))
        self.assertNotIn("c004.p022.q1", self.unattributed())
        self.assertEqual(reply["again"], len(self.pending()))
        self.assertGreater(reply["again"], 0)
        self.assertEqual({p.split(".")[1] for p in self.pending()}, {"p022"})

    def test_a_chapters_unattributed_lines_are_assigned_at_once(self):
        self.cast_lorry()
        waiting = self.unattributed()
        self.assertGreater(len(waiting), 1)
        status, reply = self.post("assign", chapter="c004", character=cast.NARRATOR)
        self.assertEqual((status, reply["assigned"], reply["again"]), (200, len(waiting), 0))
        self.assertEqual(self.unattributed(), [])
        self.assertEqual(self.post("assign", chapter="c099", character=cast.NARRATOR)[0], 404)

    def test_an_unknown_quotation_is_refused(self):
        self.cast_lorry()
        for quotation in ("c004.p022.q9", "c009.p001.q1", None, 7):
            with self.subTest(quotation=quotation):
                self.assertEqual(self.post("assign", quotation=quotation, character="k1")[0], 404)
        self.assertEqual(self.post("assign", quotation="c004.p022.q1", character="k9")[0], 404)
        self.assertFalse(os.path.exists(cast.assigned_path(self.book_dir)))

    def test_a_narrator_is_marked_from_a_paragraph(self):
        self.cast_lorry()
        self.narrate()
        status, reply = self.post("narrator", paragraph="c004.p100", character="k1")
        self.assertEqual(status, 200)
        self.assertEqual(reply["again"], len(self.pending()))
        self.assertGreater(reply["again"], 0)
        self.assertEqual({p.split(".")[1] for p in self.pending()}, {"p100", "p101"})
        (chapter,) = self.view()["chapters"]
        self.assertEqual(chapter["marks"], [{"from": "c004.p100", "character": "k1"}])
        self.assertEqual(self.post("narrator", paragraph="c004.p999", character="k1")[0], 404)

    def names_lines(self, name):
        status, reply = self.call("GET", f"/api/speakers/tale/names/{urllib.parse.quote(name)}")
        self.assertEqual(status, 200, reply)
        return [line["id"] for c in reply["chapters"] for line in c["lines"]]

    def row(self, name):
        return next(r for r in self.view()["cast"] if r["name"] == name)

    def test_a_proposed_line_is_listed_under_its_name_and_assigned_from_the_list(self):
        self.cast_lorry()
        self.assertEqual(self.names_lines("The  Strong Woman"), ["c004.p100.q1"])
        self.assertEqual(self.row("the strong woman")["lines"], 1)
        status, reply = self.call("GET", "/api/speakers/tale/names/the%20strong%20woman")
        line = reply["chapters"][0]["lines"][0]
        self.assertEqual(set(line), {"id", "before", "text"})
        self.assertTrue(any(inside for _, inside in line["text"]))
        status, reply = self.post("assign", quotation="c004.p100.q1", character="k1")
        self.assertEqual(status, 200)
        self.assertEqual(self.names_lines("the strong woman"), [])
        self.assertEqual(self.row("the strong woman")["lines"], 0)
        self.assertEqual(self.row("Mr. Lorry")["lines"], 4)

    def test_every_line_of_a_name_is_assigned_at_once(self):
        self.cast_lorry()
        self.assertEqual(self.names_lines("Miss Pross"), ["c004.p100.q2"])
        status, reply = self.post("assign", name="miss pross", character=cast.NARRATOR)
        self.assertEqual((status, reply["assigned"]), (200, 1))
        self.assertEqual(self.names_lines("Miss Pross"), [])
        self.assertEqual(self.names_lines("the strong woman"), ["c004.p100.q1"])
        self.assertEqual(self.post("assign", name="Miss Pross", character="k9")[0], 404)

    def test_a_name_a_character_has_lists_no_lines(self):
        self.cast_lorry()
        self.assertEqual(self.names_lines("Mr. Lorry"), [])

    def test_the_review_gives_each_line_with_its_paragraph_and_the_one_before(self):
        self.cast_lorry()
        (chapter,) = self.call("GET", "/api/speakers/tale/review")[1]["chapters"]
        line = next(x for x in chapter["lines"] if x["id"] == "c004.p022.q1")
        self.assertEqual(line["before"], " ".join(REAL[21]))
        self.assertEqual(line["text"], [[REAL[22][0], True]])
        status, reply = self.call("GET", "/api/speakers/tale/chapters/c004")
        self.assertEqual((status, reply["paragraphs"][0]), (200, {"id": "c004.p001", "text": REAL[1][0]}))


class LibraryCards(Case):
    def card(self):
        queue = self.runner.queue_view()
        (card,) = library.Library(self.root).view(queue)["books"]
        return card

    def test_a_card_counts_the_lines_to_review_while_speakers_are_on(self):
        self.speakers()
        self.assertEqual(self.card()["review"], 0)
        cast.set_speakers(self.book_dir, True)
        waiting = len(self.unattributed())
        self.assertEqual(self.card()["review"], waiting)
        cast.assign_line(self.book_dir, "c004.p022.q1", cast.NARRATOR)
        self.assertEqual(self.card()["review"], waiting - 1)

    def test_a_book_is_active_and_finding_while_its_speakers_job_runs(self):
        _, reply = self.post("find")
        self.assertEqual((self.card()["active"], self.card()["finding"]), (False, False))
        self.runner.active = reply["job"]["id"]
        self.assertEqual((self.card()["active"], self.card()["finding"]), (True, True))


class CommandLine(Case):
    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(["--settings", os.path.join(self.tmp, "settings.json"), *argv])
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def assigned(self):
        return {key[0] if isinstance(key, tuple) else key: record["character"]
                for key, record in cast.read_assigned(self.book_dir).items()}

    def test_speakers_assign_takes_a_characters_name_or_the_narrator(self):
        cast.add_character(self.book_dir, "Miss Pross", ["Miss Pross", "the strong woman"])
        code, out, err = self.run_cli("speakers", "assign", "--book", self.book_dir, "c004.p022.q1",
                                      "THE strong woman")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Miss Pross", out)
        code, out, err = self.run_cli("speakers", "--book", self.book_dir, "assign", "c004.p021.q1", "Narrator")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(sorted(self.assigned().values()), ["k1", cast.NARRATOR])

    def test_speakers_assign_refuses_a_name_no_character_has_and_an_unknown_quotation(self):
        cast.add_character(self.book_dir, "Miss Pross")
        code, _, err = self.run_cli("speakers", "assign", "--book", self.book_dir, "c004.p022.q1", "Mr. Lorry")
        self.assertEqual(code, 1)
        self.assertIn("Miss Pross", err)
        code, _, err = self.run_cli("speakers", "assign", "--book", self.book_dir, "c004.p022.q9", "Miss Pross")
        self.assertEqual(code, 1)
        self.assertIn("c004.p022.q9", err)
        self.assertEqual(self.assigned(), {})

    def test_speakers_still_needs_a_book(self):
        code, _, err = self.run_cli("speakers")
        self.assertEqual(code, 2)
        self.assertIn("--book", err)

    def test_a_speakers_job_whose_model_is_not_installed_says_so(self):
        err = io.StringIO()
        model = os.path.join(self.tmp, "models", "gemma")
        with contextlib.redirect_stderr(err):
            code = speakers_worker.main(["--state", home.state(), "--book", self.book_dir, "--model", model])
        self.assertEqual(code, 1)
        self.assertIn("the speaker model is not installed", err.getvalue())


class Setup(Case):
    """Finding speakers, and Gemma describing a voice, while `setup --llm` is pending."""

    def setUp(self):
        super().setUp()
        self.data = os.path.join(self.tmp, "data")
        self.requirements = os.path.join(self.tmp, "requirements.txt")
        with open(self.requirements, "w") as f:
            f.write("x==1 --hash=sha256:" + "a" * 64 + "\n")
        self.spawned = []
        config = settings.Settings(os.path.join(self.data, "settings.json"), data={"python": "python"})

        def job(llm=None):
            def spawn(command):
                self.spawned.append(command)
                self.process = FakeProcess(["setting up"])
                return self.process
            return runtime.SetupJob(self.data, ["setup"] + (["--llm"] if llm else []), log=runner.Log(),
                                    requirements=self.requirements, llm_requirements=llm, spawn=spawn,
                                    kill=lambda p: p.released.set(), config=config)

        self.setup_job, self.llm = job(), job(self.requirements)
        self.api = web.Api(self.runner, setup=self.setup_job, llm_setup=self.llm)

    def narration_installed(self):
        """Writes the records of narration's steps."""
        atomic.write_json(os.path.join(self.data, runtime.RUNTIME, runtime.RECORD),
                          {"requirements_sha256": runtime.requirements_sha256(self.requirements)})
        for model in runtime.MODELS:
            atomic.write_json(os.path.join(runtime.model_folder(self.data, model), runtime.RECORD),
                              {"repo": model.repo, "revision": model.revision})

    def finish(self, code=0):
        self.process.code = code
        self.process.released.set()
        self.llm.wait(5)

    def design(self, **fields):
        return self.call("POST", "/api/voice/design", dict(
            {"book": "tale", "description": " ", "ref_text": "Words to read.", "language": "English"}, **fields))

    def test_an_empty_description_is_refused_until_gemma_is_installed(self):
        status, message = self.design()
        self.assertEqual(status, 409)
        self.assertIn("type a description, or run `python -m booknar setup --data <folder> --llm`", message)
        self.assertEqual(self.runner.queue.jobs(), [])
        self.assertEqual(self.design(description="A calm voice.")[0], 201)
        self.api.config = settings.Settings(os.path.join(self.data, "settings.json"),
                                            data={"python": "python", "speakers_setup": "other"})
        status, job = self.design(description=None)
        self.assertEqual((status, job["description"]), (201, ""))

    def test_with_speakers_setup_naming_an_install_finding_speakers_runs_no_setup(self):
        self.api.config = settings.Settings(os.path.join(self.data, "settings.json"),
                                            data={"python": "python", "speakers_setup": "other"})
        self.runner.queue.set_running(True)
        self.assertIsNone(self.view()["setup"])
        status, reply = self.post("find")
        self.assertEqual((status, reply["setup"], self.spawned), (201, False, []))
        self.assertEqual(reply["job"]["book"], "tale")

    def test_setup_llm_runs_after_a_confirmation_and_then_the_speakers_job_is_queued(self):
        self.narration_installed()
        status, message = self.post("find")
        self.assertEqual((status, self.spawned), (409, []))
        self.assertEqual(self.post("find", confirm=True), (202, {"setup": True, "job": None}))
        self.assertEqual(self.spawned, [["setup", "--llm"]])
        view = self.view()
        self.assertEqual((view["setup"]["running"], view["awaiting"], view["on"]), (True, True, False))
        self.finish()
        self.assertTrue(cast.is_on(cast.read(self.book_dir)))
        self.assertEqual([jobs.kind(j) for j in self.runner.queue.jobs()], [jobs.SPEAKERS])

    def test_setup_llm_starts_while_the_queue_is_started_and_narration_setup_does_not(self):
        self.narration_installed()
        self.runner.queue.set_running(True)
        self.assertEqual(self.post("find", confirm=True)[0], 202)
        self.assertTrue(self.llm.running)
        self.assertEqual(self.call("POST", "/api/start")[0], 200)  # narration does not read what it writes
        status, message = self.call("POST", "/api/setup")
        self.assertEqual(status, 409)
        self.assertIn("the queue is started", message)
        self.assertEqual(len(self.spawned), 1)
        self.finish()

    def test_setup_llm_that_installs_narration_too_is_refused_while_the_queue_is_started(self):
        self.runner.queue.set_running(True)
        status, message = self.post("find", confirm=True)
        self.assertEqual((status, self.spawned), (409, []))
        self.assertIn("the queue is started", message)
        self.runner.queue.set_running(False)
        self.assertEqual(self.post("find", confirm=True)[0], 202)
        self.assertEqual(self.call("POST", "/api/start")[0], 409)
        self.finish()

    def test_a_failed_setup_leaves_speakers_off(self):
        self.narration_installed()
        self.post("find", confirm=True)
        self.finish(code=1)
        view = self.view()
        self.assertEqual((view["setup"]["state"], view["awaiting"], view["on"], view["jobs"]),
                         ("failed", False, False, []))


class Removal(Case):
    def test_a_removed_characters_lines_are_read_in_the_narration_voice(self):
        self.cast_lorry()
        self.narrate()
        status, preview = self.post("remove", character="k1", preview=True)
        self.assertEqual((status, preview["regenerate"]), (200, 2))
        self.assertEqual(self.pending(), [])
        self.assertEqual(self.post("remove", character="k1", confirm=2), (200, {"regenerate": 2}))
        self.assertEqual(self.pending(), ["c004.p016.s001", "c004.p016.s002"])
        for _, wanted in self.resolver().chapter(self.chapter).sentences:
            for part in wanted:
                if part.id.startswith(("c004.p016.", "c004.p099.")):
                    self.assertEqual((part.speaker, part.voice["narrator_hash"]),
                                     (None, self.voice["narrator_hash"]))
        stored = cast.read(self.book_dir)
        self.assertEqual(stored["characters"], [])
        self.assertEqual(stored["version"], 1)

    def test_a_removed_name_is_not_listed_after_reload(self):
        self.speakers()
        self.assertEqual(self.post("remove", name="Miss Pross"), (200, {"regenerate": 0}))
        self.assertNotIn("Miss Pross", [r["name"] for r in self.view()["cast"]])
        self.assertEqual(cast.read(self.book_dir)["removed"], ["miss pross"])

    def test_a_removed_character_stays_off_the_list_under_every_one_of_its_names(self):
        self.cast_lorry()
        cast.add_name(self.book_dir, "k1", "Jarvis")
        self.speakers({**PROPOSED, "c004.p016.q1": "Jarvis"})
        self.post("remove", character="k1")
        names = [r["name"] for r in self.view()["cast"]]
        self.assertNotIn("Mr. Lorry", names)
        self.assertNotIn("Jarvis", names)
        self.assertIn("the strong woman", names)

    def test_a_removed_characters_assignments_and_marks_name_the_narrator(self):
        self.cast_lorry()
        self.post("assign", quotation="c004.p022.q1", character="k1")
        self.post("narrator", paragraph="c004.p100", character="k1")
        self.post("assign", quotation="c004.p099.q2", character="k1")
        cast.assign_lines(self.book_dir, ["c004.p099.q2"], cast.NARRATOR)
        self.post("remove", character="k1")
        assigned = cast.read_assigned(self.book_dir)
        self.assertEqual({i: r["character"] for i, r in assigned.items()},
                         {"c004.p022.q1": cast.NARRATOR, "c004.p100": cast.NARRATOR,
                          "c004.p099.q2": cast.NARRATOR})
        paragraph = next(p for p in self.chapter["paragraphs"] if p["id"] == "c004.p022")
        self.assertEqual(assigned["c004.p022.q1"]["paragraph_sha"], paragraph["sha256"])
        (chapter,) = self.view()["chapters"]
        self.assertEqual(chapter["marks"], [{"from": "c004.p100", "character": cast.NARRATOR}])

    def test_making_a_character_of_a_removed_name_lists_it_again(self):
        self.cast_lorry()
        self.post("remove", character="k1")
        self.post("remove", name="Miss Pross")
        self.assertNotIn("Mr. Lorry", [r["name"] for r in self.view()["cast"]])
        self.assertEqual(self.post("character", name="Mr. Lorry")[1]["character"], "k2")
        cast.add_name(self.book_dir, "k2", "Miss Pross")
        rows = {r["name"]: r for r in self.view()["cast"]}
        self.assertEqual(rows["Mr. Lorry"]["id"], "k2")
        self.assertEqual(rows["Mr. Lorry"]["voices"], [])
        self.assertEqual(cast.read(self.book_dir)["removed"], [])

    def test_removal_is_refused_while_the_book_is_narrated_and_when_confirm_is_wrong(self):
        self.cast_lorry()
        self.narrate()
        with narration.holding(self.book_dir):
            status, message = self.post("remove", character="k1", confirm=2)
        self.assertEqual(status, 409)
        self.assertIn("is being narrated", message)
        status, message = self.post("remove", character="k1", confirm=1)
        self.assertEqual(status, 409)
        self.assertIn("2 narrated parts", message)
        self.assertEqual([c["id"] for c in cast.read(self.book_dir)["characters"]], ["k1"])

    def test_a_character_a_queued_job_makes_samples_for_is_not_removed(self):
        self.cast_lorry()
        self.call("POST", "/api/voice/design", {"book": "tale", "description": "A voice.",
                                                "ref_text": "A line to read.", "language": "English",
                                                "character": "k1"})
        status, message = self.post("remove", character="k1")
        self.assertEqual(status, 409)
        self.assertIn("making samples", message)

    def test_an_unknown_character_and_a_name_a_character_has_are_refused(self):
        self.cast_lorry()
        self.assertEqual(self.post("remove", character="k9")[0], 404)
        self.assertEqual(self.post("remove", name="Mr. Lorry")[0], 400)
        self.assertEqual(self.post("remove", name=" ")[0], 400)
        self.assertEqual(self.post("remove", character=7)[0], 400)
