import contextlib
import io
import json
import os
import unittest
from unittest import mock

from booknar import (book, cast, casting, describe, design, design_worker, engine, gpu, guard, home, jobs, narration,
                     runner, speakers, speakers_worker)
from booknar.guard import EliteRunning
from tests.unit.test_cast import REAL
from tests.unit.test_design import DiesAt, Killed
from tests.unit.test_runner import CONFIG, Worker, config, wait_for
from tests.unit.test_speakers import MODEL
from tests.unit.test_speakers_api import Case

DESIGN_MODEL = "Qwen3-TTS-12Hz-1.7B-VoiceDesign"
OLD_MAN = "A man of sixty with a low, even voice and an English accent, speaking slowly."
NARRATOR_VOICE = "A woman of forty with a warm, even voice, reading at an unhurried pace."
PROSS_LINE = ("If it was ever intended that I should go across salt water, do you suppose Providence would have "
              "cast my lot in an island?")


def said(description):
    return json.dumps({"voice": description})


def described_as(prompt, max_new_tokens):
    """A description that names whom the prompt asks about, or `NARRATOR_VOICE` for the narrator."""
    if "An actor will record " not in prompt:
        return said(NARRATOR_VOICE)
    return said(f"A voice for {asked_about(prompt)}.")


def asked_about(prompt):
    return prompt.split("An actor will record ", 1)[1].split("'s lines", 1)[0]


class Book(Case):
    """c004 with Mr. Lorry and Miss Pross made characters, k1 and k2, and no voice for either."""

    def setUp(self):
        super().setUp()
        cast.add_character(self.book_dir, "Mr. Lorry")
        cast.add_character(self.book_dir, "Miss Pross", ["Miss Pross", "the strong woman"])
        cast.set_speakers(self.book_dir, True)
        self.speakers()
        self.seeds = {"k1": [1, 2, 3], "k2": [4, 5, 6]}

    def describe(self, model=None, seeds=None, **options):
        self.reports = []
        model = model or speakers.FakeModel(described_as)
        options = {"elite_running": lambda: [], **options}
        made = describe.describe(self.book_dir, seeds or self.seeds, model_folder=MODEL, open_model=lambda: model,
                                 report=lambda kind, text, record: self.reports.append((kind, text)), **options)
        return made, model

    def record(self, character_id):
        return cast.read_description(self.book_dir, character_id)

    def wanted(self):
        return [w.character["id"] for w in describe.wanted(self.book_dir, self.seeds, speakers.identity(MODEL))]


class Prompt(Book):
    def passages(self):
        return describe.passages(self.book_dir, cast.read(self.book_dir)["characters"])

    def test_the_passages_are_the_paragraphs_that_name_the_character_and_those_it_has_a_line_in(self):
        found = self.passages()
        self.assertEqual(found["k1"].named, [" ".join(REAL[99])])
        self.assertEqual(found["k1"].spoken, [" ".join(REAL[16])])
        self.assertEqual(found["k2"].named, [" ".join(REAL[99 + 1])])
        self.assertEqual(found["k2"].spoken, [])

    def test_every_name_the_character_has_is_searched_for_as_whole_words(self):
        matches = describe._pattern(["Miss Pross", "the nurse"]).search
        for text in ("Then Miss Pross’s hand", "The Nurse came", "said Miss  Pross."):
            self.assertTrue(matches(text), text)
        for text in ("miss pross", "Miss Prossy", "the nurses"):
            self.assertFalse(matches(text), text)

    def test_the_prompt_holds_at_most_its_characters_of_the_book_and_keeps_room_for_the_lines(self):
        found = describe.Passages(["n" * 7000] * 5, ["s" * 3000] * 5, [])
        character = {"name": "Ann", "aliases": ["Ann", "Annie"]}
        text = describe.prompt({"title": "T", "author": "A"}, character, found)
        self.assertEqual((text.count("n" * 7000), text.count("s" * 3000)), (2, 2))
        self.assertIn("Ann (also called Annie)", text)
        one = describe.prompt({"title": "T", "author": "A"}, character, describe.Passages(["x" * 90000], [], []))
        self.assertIn("x" * describe.PASSAGE_CHARACTERS, one)
        self.assertNotIn("x" * (describe.PASSAGE_CHARACTERS + 1), one)

    def test_the_sample_line_is_the_characters_first_line_of_10_to_20_words_that_is_whole(self):
        found = self.passages()
        self.assertEqual(describe.own_line(found["k1"].lines),
                         "Yes. We are quite a French House, as well as an English one.")
        self.assertEqual(describe.own_line(["that you go with them to France on the next boat,", "No."]),
                         "that you go with them to France on the next boat,")
        self.assertIsNone(describe.own_line([PROSS_LINE, "No."]))

    def test_a_character_with_no_line_of_that_length_reads_the_line_voice_offers_first(self):
        self.describe()
        offered = design.sample_lines(self.book_dir)[0]["text"]
        self.assertEqual([self.record(c)["ref_text"] for c in ("k1", "k2")],
                         ["Yes. We are quite a French House, as well as an English one.", offered])

    def test_an_answer_gives_one_line_that_can_be_designed(self):
        self.assertEqual(describe.parse('```json\n{"voice": "A low\\nvoice,  “slow”."}\n```'),
                         "A low voice, “slow”.")
        self.assertEqual(describe.parse('{"voice": "A low\nvoice."}'), "A low voice.")
        for text in ("A low voice.", '{"voice": "A low voi', '{"voice": ""}', '{"voice": null}', "",
                     said(describe.STAND_IN), said("x" * (design.MAX_TEXT + 1))):
            self.assertIsNone(describe.parse(text), text)


class Describe(Book):
    def test_each_description_is_written_with_the_model_and_the_hash_of_its_prompt(self):
        made, model = self.describe(wallclock=lambda: 1.8e9)
        self.assertEqual((made, [asked_about(p) for p in model.prompts]), (2, ["Mr. Lorry", "Miss Pross"]))
        self.assertEqual(sorted(os.listdir(os.path.join(self.book_dir, "descriptions"))), ["k1.json", "k2.json"])
        identity = speakers.identity(MODEL)
        record = self.record("k1")
        self.assertEqual(record.pop("input_sha"), describe.input_sha(model.prompts[0], identity))
        self.assertEqual(record.pop("made_at"), narration.utc_stamp(1.8e9))
        self.assertEqual(record, {
            "format": "booknar-description", "version": 1, "character": "k1", "name": "Mr. Lorry",
            "description": "A voice for Mr. Lorry.",
            "ref_text": "Yes. We are quite a French House, as well as an English one.", **identity,
            "prompt_version": describe.PROMPT_VERSION})

    def test_a_run_killed_during_the_second_description_makes_only_that_one_when_run_again(self):
        def respond(prompt, max_new_tokens):
            if asked_about(prompt) == "Miss Pross":
                raise Killed()
            return described_as(prompt, max_new_tokens)

        with self.assertRaises(Killed):
            self.describe(speakers.FakeModel(respond))
        before = self.record("k1")
        made, model = self.describe()
        self.assertEqual((made, [asked_about(p) for p in model.prompts]), (1, ["Miss Pross"]))
        self.assertEqual(self.record("k1"), before)
        unopened = mock.Mock()
        self.assertEqual(describe.describe(self.book_dir, self.seeds, model_folder=MODEL, open_model=unopened,
                                           elite_running=lambda: [], report=lambda *a: None), 0)
        unopened.assert_not_called()

    def test_an_answer_that_cannot_be_read_is_reported_and_the_other_characters_carry_on(self):
        made, _ = self.describe(speakers.FakeModel(
            lambda prompt, n: "I cannot say." if asked_about(prompt) == "Mr. Lorry" else described_as(prompt, n)))
        self.assertEqual((made, self.record("k1"), self.record("k2")["description"]),
                         (1, None, "A voice for Miss Pross."))
        self.assertEqual([kind for kind, _ in self.reports], ["plan", "skipped", "description"])
        self.assertIn("Mr. Lorry  not described: cannot read the answer 'I cannot say.'", self.reports[1][1])

    def test_a_prompt_too_long_for_the_card_is_reported_and_the_others_carry_on(self):
        def respond(prompt, max_new_tokens):
            if asked_about(prompt) == "Mr. Lorry":
                raise speakers.TooLong("a 9,000-token prompt does not fit in the GPU's memory")
            return described_as(prompt, max_new_tokens)

        self.assertEqual(self.describe(speakers.FakeModel(respond))[0], 1)
        self.assertIn("9,000-token", self.reports[1][1])

    def test_a_character_with_a_voice_is_not_described(self):
        self.give("k1", "lorry")
        self.assertEqual(self.wanted(), ["k2"])
        self.describe()
        self.assertIsNone(self.record("k1"))
        self.assertEqual([s.character for s in describe.samples(self.book_dir, self.seeds)], ["k2"])

    def test_a_new_name_has_a_description_made_again_until_a_sample_was_made_from_it(self):
        self.describe()
        self.assertEqual(self.wanted(), [])
        cast.add_name(self.book_dir, "k1", "Mr. Jarvis Lorry")
        self.assertEqual(self.wanted(), ["k1"])
        [first, _] = describe.samples(self.book_dir, self.seeds)
        design.design(self.book_dir, open_designer=engine.FakeDesigner, description=first.description,
                      ref_text=first.ref_text, seeds=[1], character="k1", language="English", model=DESIGN_MODEL,
                      elite_running=lambda: [], report=lambda *a: None)
        self.assertEqual(self.wanted(), [])

    def test_a_guarded_program_or_a_pause_stops_the_run_before_the_next_description(self):
        checks = iter([[], [], [guard.ELITE]])
        with self.assertRaises(EliteRunning):
            self.describe(elite_running=lambda: next(checks))
        self.assertEqual([kind for kind, _ in self.reports], ["plan", "description"])
        with self.assertRaises(narration.Paused):
            self.describe(pause_requested=lambda: True)
        self.assertIsNone(self.record("k2"))


class Workers(Book):
    def run_worker(self, main, *argv, pause=False, loaders=()):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.ExitStack() as patches:
            patches.enter_context(mock.patch("booknar.guard.running", lambda programs: []))
            for target, name, load in loaders:
                patches.enter_context(mock.patch.object(target, name, load))
            patches.enter_context(mock.patch.dict(os.environ))
            patches.enter_context(contextlib.redirect_stdout(out))
            patches.enter_context(contextlib.redirect_stderr(err))
            code = main(["--state", home.state(), "--book", self.book_dir, *argv])
        return code, [json.loads(line) for line in out.getvalue().splitlines()], err.getvalue()

    def test_the_two_workers_describe_the_characters_and_then_make_their_samples(self):
        folder = os.path.join(self.tmp, "gemma")
        os.makedirs(folder)
        seeds = json.dumps(self.seeds)
        code, messages, err = self.run_worker(
            speakers_worker.main, "--model", folder, "--describe", seeds,
            loaders=[(speakers.GemmaModel, "load", lambda path: speakers.FakeModel(described_as))])
        self.assertEqual((code, err), (0, ""))
        self.assertEqual([m["booknar"] for m in messages], ["plan", "description", "description", "done"])
        designer = engine.FakeDesigner()
        loaded = []
        code, messages, err = self.run_worker(
            design_worker.main, "--model", DESIGN_MODEL, "--language", "English", "--characters", seeds,
            loaders=[(engine.QwenDesigner, "load", lambda path: loaded.append(path) or designer)])
        self.assertEqual((code, err, loaded), (0, "", [DESIGN_MODEL]))
        self.assertEqual([m["booknar"] for m in messages], ["plan", *["candidate"] * 6, "done"])
        self.assertEqual([(c[1], c[3]) for c in designer.calls],
                         [("A voice for Mr. Lorry.", n) for n in (1, 2, 3)]
                         + [("A voice for Miss Pross.", n) for n in (4, 5, 6)])
        self.assertEqual([r["character"] for r in design.candidates(self.book_dir)], ["k1"] * 3 + ["k2"] * 3)

    def test_the_speakers_worker_describes_the_narrator_and_refuses_an_answer_it_cannot_read(self):
        folder = os.path.join(self.tmp, "gemma")
        os.makedirs(folder)
        argv = ("--model", folder, "--voice", "narrator", "--ref-text=- A line.", "--seeds", "1,2,3")
        code, messages, err = self.run_worker(
            speakers_worker.main, *argv,
            loaders=[(speakers.GemmaModel, "load", lambda path: speakers.FakeModel(described_as))])
        self.assertEqual((code, err, [m["booknar"] for m in messages]), (0, "", ["plan", "description", "done"]))
        self.assertEqual(cast.read_description(self.book_dir, "narrator")["ref_text"], "- A line.")
        os.remove(cast.description_path(self.book_dir, "narrator"))
        code, messages, err = self.run_worker(
            speakers_worker.main, *argv, loaders=[(speakers.GemmaModel, "load", lambda path: speakers.FakeModel(
                lambda prompt, n: "No."))])
        self.assertEqual(code, 1)
        self.assertIn("Type a description of the voice", err)


    def test_the_design_worker_refuses_a_command_with_neither_a_description_nor_characters(self):
        with self.assertRaises(SystemExit):
            self.run_worker(design_worker.main, "--model", "m", "--language", "English")

    def test_a_seed_map_that_is_not_one_is_refused(self):
        self.assertEqual(describe.seed_map('{"k1": [1, 2]}'), {"k1": [1, 2]})
        for text in ("x", "[]", '{"k1": []}', '{"k1": [true]}', '{"k1": 1}'):
            with self.assertRaises(Exception, msg=text):
                describe.seed_map(text)


class GiveSample(Book):
    def setUp(self):
        super().setUp()
        self.describe()
        design.design_all(self.book_dir, describe.samples(self.book_dir, self.seeds), open_designer=engine.FakeDesigner,
                          language="English", model=DESIGN_MODEL, elite_running=lambda: [], report=lambda *a: None)

    def test_the_first_sample_becomes_the_voice_from_the_start_of_the_book(self):
        cast.set_speakers(self.book_dir, False)
        self.assertEqual(casting.give_sample(self.book_dir, "k1", 1), (True, 0))
        record = design.read(self.book_dir, 1)
        [voice] = casting.voice_view(self.book_dir, "k1")["character"]["voices"]
        self.assertEqual(voice, {"from": None, "voice": design.candidate_hash(record),
                                 "description": "A voice for Mr. Lorry."})

    def test_a_voice_that_would_generate_a_part_again_is_only_preselected(self):
        self.narrate()
        given, count = casting.give_sample(self.book_dir, "k1", 1)
        self.assertFalse(given)
        self.assertGreater(count, 0)
        self.assertEqual(self.pending(), [])
        view = casting.voice_view(self.book_dir, "k1")
        self.assertEqual((view["character"]["voices"], view["preselected"], view["description"]),
                         ([], 1, "A voice for Mr. Lorry."))

    def test_the_voice_page_is_given_the_line_the_samples_read(self):
        for character_id, seed in (("k1", 1), ("k2", 4)):
            self.assertEqual(casting.voice_view(self.book_dir, character_id)["sample_line"],
                             design.read(self.book_dir, seed)["ref_text"])

    def test_a_voice_given_by_hand_is_not_replaced_and_nothing_is_preselected(self):
        cast.set_speakers(self.book_dir, False)
        voice = self.give("k1", "lorry")
        self.assertEqual(casting.give_sample(self.book_dir, "k1", 1), (False, 0))
        view = casting.voice_view(self.book_dir, "k1")
        self.assertEqual(([v["voice"] for v in view["character"]["voices"]], view["preselected"]), ([voice], None))

    def test_a_character_gemma_has_not_described_has_no_description_and_no_preselected_sample(self):
        cast.add_character(self.book_dir, "Jerry")
        view = casting.voice_view(self.book_dir, "k3")
        self.assertEqual((view["description"], view["sample_line"], view["preselected"]), (None, None, None))


class Api(Book):
    def voices(self):
        return self.post("voices")

    def test_one_press_queues_every_character_with_neither_a_voice_nor_samples_ahead_of_narration(self):
        cast.add_character(self.book_dir, "Jerry")
        self.give("k1", "lorry")
        self.call("POST", "/api/queue", {"book": "tale"})
        status, reply = self.voices()
        self.assertEqual((status, reply["job"]["characters"]),
                         (201, [{"id": "k2", "seeds": [1, 2, 3]}, {"id": "k3", "seeds": [4, 5, 6]}]))
        self.assertEqual([jobs.kind(j) for j in jobs.Queue(self.root).jobs()][0], jobs.VOICES)
        self.assertEqual(self.view()["making"], ["k2", "k3"])
        status, page = self.call("GET", "/api/voice/tale?character=k2")
        self.assertEqual([j["id"] for j in page["jobs"]], [reply["job"]["id"]])
        self.assertEqual(self.call("GET", "/api/voice/tale")[1]["jobs"], [])

    def test_a_second_press_queues_nothing_more_and_a_new_character_gets_its_own_job(self):
        first = self.voices()[1]["job"]
        self.assertEqual(self.voices()[1]["job"], first)
        self.assertEqual(len(self.runner.queue.jobs()), 1)
        cast.add_character(self.book_dir, "Jerry")
        self.assertEqual(self.voices()[1]["job"]["characters"], [{"id": "k3", "seeds": [7, 8, 9]}])

    def test_it_is_refused_when_every_character_has_a_voice_or_samples(self):
        self.give("k1", "lorry")
        design.design(self.book_dir, open_designer=engine.FakeDesigner, description="d", ref_text="Words.", seeds=[9],
                      character="k2", language="English", model="m", elite_running=lambda: [], report=lambda *a: None)
        self.assertEqual(self.voices(), (400, "every character has a voice or samples\n"))
        self.assertEqual([(r["id"], r["samples"]) for r in self.view()["cast"] if r["id"]], [("k1", 0), ("k2", 1)])

    def test_design_and_voices_jobs_never_share_a_seed(self):
        self.voices()
        design_job = self.runner.queue.add_design("tale", OLD_MAN, "Words to read.", "English", 3, "k1")
        self.assertEqual(design_job["seeds"], [7, 8, 9])
        cast.add_character(self.book_dir, "Jerry")
        self.assertEqual(self.voices()[1]["job"]["characters"], [{"id": "k3", "seeds": [10, 11, 12]}])


class MakingWorker(Worker):
    """A fake worker process that does what the command's worker does, with fake models."""

    def __init__(self, command, test):
        super().__init__()
        self.command, self.test = command, test

    def lines(self):
        out = []

        def report(kind, text, record):
            out.append(json.dumps({"booknar": kind, "text": text, "record": record}))

        module = self.command[self.command.index("-m") + 1]
        argv = self.command[self.command.index("-m") + 2:]
        options = {"elite_running": lambda: [], "report": report}
        self.test.open_workers += 1
        self.test.assertEqual(self.test.open_workers, 1)
        try:
            if module == "booknar.speakers_worker":
                args = speakers_worker.parser().parse_args(argv)
                options["open_model"] = lambda: self.test.opened.append("gemma") or self.test.gemma
                if args.voice is not None:
                    describe.describe_voice(args.book, args.voice, args.ref_text, args.seeds, model_folder=args.model,
                                            **options)
                else:
                    describe.describe(args.book, args.describe, model_folder=args.model, **options)
            else:
                args = design_worker.parser().parse_args(argv)
                samples = describe.samples(args.book, args.characters) if args.characters is not None else \
                    [design.Samples(args.description, args.ref_text, design_worker.parse_seeds(args.seeds),
                                    args.character)]
                design.design_all(args.book, samples, language=args.language, model=design.model_name(args.model),
                                  open_designer=lambda: self.test.opened.append("designer") or self.test.designer,
                                  **options)
            self.code = 0
        except Killed:
            self.code = 1
        except speakers.SpeakersError as e:
            out.append(f"booknar: {e}")
            self.code = 1
        self.test.open_workers -= 1
        yield from out


class JobCase(Book):
    """Jobs through the real runner, with the workers' work done by fake models."""

    def setUp(self):
        super().setUp()
        self.open_workers = 0
        self.gemma = speakers.FakeModel(described_as)
        self.designer = engine.FakeDesigner()
        self.opened, self.commands = [], []
        self.queue = jobs.Queue(self.root)
        self.free = 13900
        self.elite = []

    def start(self, command):
        self.commands.append(command)
        return MakingWorker(command, self)

    def runner_for_job(self, settings_data=None):
        r = runner.Runner(self.queue, config=config(settings_data or dict(CONFIG, speakers_model=MODEL)),
                          start=self.start,
                          elite_running=lambda: self.elite, gpu_memory=lambda: (16303, 16303 - self.free),
                          finisher=lambda *a, **kw: (lambda chapter: True), echo=None)
        self.addCleanup(r.close, 5)
        r.run()
        return r

    def run_job(self, state="idle"):
        """Adds the job, or starts the queue that holds it, and waits for it to end."""
        r = self.runner_for_job()
        if self.queue.jobs():
            r.start()
        else:
            r.add_voices("tale")
        wait_for(lambda: r.status()["state"] == state and (state != "idle" or not self.queue.jobs()))
        return r

    def voice_of(self, character_id):
        return cast.character(cast.read(self.book_dir), character_id)["voices"]

    def modules(self):
        return [c[c.index("-m") + 1].removeprefix("booknar.") for c in self.commands]


class VoicesJob(JobCase):
    def test_one_press_gives_each_character_a_description_three_samples_and_the_first_as_its_voice(self):
        self.forget_narration()
        self.run_job()
        self.assertEqual((self.modules(), self.opened), (["speakers_worker", "design_worker"], ["gemma", "designer"]))
        self.assertEqual([(r["seed"], r["character"], r["description"]) for r in design.candidates(self.book_dir)],
                         [(n, "k1", "A voice for Mr. Lorry.") for n in (1, 2, 3)]
                         + [(n, "k2", "A voice for Miss Pross.") for n in (4, 5, 6)])
        for character_id, seed in (("k1", 1), ("k2", 4)):
            self.assertEqual(self.voice_of(character_id),
                             [{"from": None, "voice": design.candidate_hash(design.read(self.book_dir, seed))}])
        self.assertFalse(self.queue.running)

    def forget_narration(self):
        os.remove(os.path.join(narration.work_dir(self.book_dir), "c004", narration.DONE))

    def test_a_character_whose_finished_parts_would_be_generated_again_gets_no_voice(self):
        self.narrate()
        r = self.run_job()
        self.assertEqual((self.voice_of("k1"), self.pending()), ([], []))
        status, page = self.call("GET", "/api/voice/tale?character=k1")
        self.assertEqual((page["preselected"], page["description"]), (1, "A voice for Mr. Lorry."))
        self.assertRegex("\n".join(r.status()["log"]), r"Mr\. Lorry: sample 1 would generate \d+ parts again")

    def test_a_character_with_a_voice_is_left_alone(self):
        self.forget_narration()
        voice = self.give("k1", "lorry")
        self.run_job()
        self.assertEqual([v["voice"] for v in self.voice_of("k1")], [voice])
        self.assertIsNone(self.record("k1"))
        self.assertEqual({r["character"] for r in design.candidates(self.book_dir)}, {"k2"})

    def test_a_character_whose_answer_cannot_be_read_is_logged_and_the_other_gets_its_voice(self):
        self.forget_narration()
        self.gemma = speakers.FakeModel(
            lambda prompt, n: "No." if asked_about(prompt) == "Mr. Lorry" else described_as(prompt, n))
        r = self.run_job()
        self.assertEqual((self.voice_of("k1"), len(self.voice_of("k2"))), ([], 1))
        self.assertIn("Mr. Lorry  not described: cannot read the answer 'No.'", "\n".join(r.status()["log"]))

    def test_a_job_killed_during_a_sample_makes_no_finished_description_or_sample_again(self):
        self.forget_narration()
        self.designer = DiesAt(5)
        self.run_job("failed")
        self.assertEqual([r["seed"] for r in design.candidates(self.book_dir)], [1, 2, 3, 4])
        self.assertEqual(self.voice_of("k1"), [])
        before = {s: design.sha256_file(design.wav_path(self.book_dir, s)) for s in (1, 2, 3, 4)}
        self.designer, self.gemma = engine.FakeDesigner(), speakers.FakeModel(described_as)
        self.commands, self.open_workers, self.opened = [], 0, []
        cast.add_name(self.book_dir, "k1", "Mr. Jarvis Lorry")
        self.free = gpu.DESIGN_FREE_MB
        self.run_job("voiced")
        self.assertEqual((self.modules(), self.opened), (["design_worker"], ["designer"]))
        self.assertEqual([c[3] for c in self.designer.calls], [5, 6])
        self.assertEqual({s: design.sha256_file(design.wav_path(self.book_dir, s)) for s in before}, before)
        self.assertEqual((len(self.voice_of("k1")), len(self.voice_of("k2"))), (1, 1))

    def test_the_gemma_step_needs_the_speakers_figure_and_the_sample_step_the_design_figure(self):
        self.free = gpu.SPEAKERS_FREE_MB - 1
        r = self.run_job("failed")
        self.assertEqual(r.status()["error"], f"booknar: {self.free:,} MB free on the GPU; describing voices needs "
                                              f"{gpu.SPEAKERS_FREE_MB:,} MB")
        self.assertEqual(self.commands, [])
        self.describe()
        self.free = gpu.DESIGN_FREE_MB - 1
        r = self.run_job("failed")
        self.assertEqual(r.status()["error"], f"booknar: {self.free:,} MB free on the GPU; voice design needs "
                                              f"{gpu.DESIGN_FREE_MB:,} MB")

    def test_each_step_waits_while_a_guarded_program_runs(self):
        self.elite = [guard.ELITE]
        self.run_job("waiting").close(5)
        self.assertEqual((self.commands, self.wanted()), ([], ["k1", "k2"]))
        self.describe()
        self.run_job("waiting").close(5)
        self.assertEqual((self.commands, self.wanted()), ([], []))
        self.elite = []
        self.run_job()
        self.assertEqual(self.modules(), ["design_worker"])

    def started_queue_with_voices(self):
        """A started queue narrating, then a voices job added; returns the runner, the workers and the
        number of narration workers started."""
        self.queue.add("tale", "4")
        narrations = [Worker(hold=True), Worker()]
        workers = list(narrations)

        def start(command):
            self.commands.append(command)
            return workers.pop(0) if "booknar.worker" in command else MakingWorker(command, self)

        self.start = start
        r = self.runner_for_job()
        r.start()
        wait_for(lambda: r.status()["progress"] is not None)
        r.add_voices("tale")
        return r, narrations

    def test_a_voices_job_that_gives_a_voice_stops_the_queue_with_the_narration_still_queued(self):
        self.forget_narration()
        r, narrations = self.started_queue_with_voices()
        wait_for(lambda: r.status()["state"] == "voiced")
        self.assertEqual((narrations[0].paused, narrations[0].stopped), (True, False))
        self.assertEqual((self.modules(), [jobs.kind(j) for j in self.queue.jobs()]),
                         (["worker", "speakers_worker", "design_worker"], [jobs.NARRATE]))
        self.assertEqual((r.status()["running"], jobs.Queue(self.root).running), (False, False))
        r.start()
        wait_for(lambda: not self.queue.jobs())
        self.assertEqual(self.modules()[-1], "worker")

    def test_a_voices_job_that_gives_no_voice_leaves_a_started_queue_started(self):
        self.narrate()
        r, narrations = self.started_queue_with_voices()
        wait_for(lambda: not self.queue.jobs())
        self.assertEqual((self.voice_of("k1"), self.voice_of("k2")), ([], []))
        self.assertEqual((narrations[0].paused, r.status()["state"]), (True, "idle"))
        self.assertEqual(self.modules()[-1], "worker")

    def test_a_book_narrated_by_another_process_fails_the_job_which_gives_the_voices_when_run_again(self):
        self.forget_narration()
        with mock.patch.object(runner, "GIVE_RETRY_S", 0), narration.holding(self.book_dir):
            r = self.run_job("failed")
        self.assertIn("is being narrated by process", r.status()["error"])
        self.assertEqual((self.voice_of("k1"), len(self.queue.jobs())), ([], 1))
        r.start()
        wait_for(lambda: not self.queue.jobs())
        self.assertEqual((len(self.voice_of("k1")), len(self.commands)), (1, 2))


def chapters_book(chapters, paragraph):
    """A book with front matter, then `chapters` chapters of 40 paragraphs, `paragraph(n, m)` being the text
    of paragraph `m` of chapter `n`."""
    return book.from_chapters_json(
        {"frontMatter": True, "chapters": [{"index": n, "title": f"Chapter {n}",
                                            "paragraphs": [[paragraph(n, m)] for m in range(40)]}
                                           for n in range(chapters + 1)]},
        title="The Long Book", author="A. Writer", source="S", source_sha256="0" * 64)


def chapter_of(text):
    return int(text.split()[1])


class NarratorPrompt(unittest.TestCase):
    def test_the_passages_are_whole_paragraphs_from_the_start_middle_and_end_of_the_book_and_none_from_front_matter(self):
        b = chapters_book(30, lambda n, m: f"Chapter {n} paragraph {m} says " + "words " * 150 + "here.")
        self.assertTrue(b["chapters"][0]["front_matter"])
        found = describe.narrator_passages(b)
        taken = sorted({chapter_of(text) for text in found})
        self.assertEqual(len(taken), describe.NARRATOR_CHAPTERS)
        self.assertEqual((taken[0], taken[-1]), (1, 30))
        self.assertTrue(any(14 <= n <= 17 for n in taken), taken)
        whole = {" ".join(s["text"] for s in p["sentences"]) for c in b["chapters"] for p in c["paragraphs"]}
        self.assertTrue(set(found) <= whole)
        self.assertLessEqual(sum(map(len, found)), describe.PASSAGE_CHARACTERS)
        self.assertEqual([chapter_of(text) for text in found], sorted(chapter_of(text) for text in found))

    def test_a_short_book_gives_passages_from_every_chapter_and_a_long_paragraph_is_cut_to_its_share(self):
        b = chapters_book(5, lambda n, m: f"Chapter {n} paragraph {m} " + "long " * (2000 if m == 0 else 2))
        found = describe.narrator_passages(b)
        self.assertEqual(sorted({chapter_of(text) for text in found}), [1, 2, 3, 4, 5])
        self.assertLessEqual(sum(map(len, found)), describe.PASSAGE_CHARACTERS)

    def test_the_prompt_asks_for_one_voice_for_the_whole_book_with_the_fields_of_a_characters(self):
        b = chapters_book(3, lambda n, m: f"Chapter {n} paragraph {m}.")
        text = describe.narrator_prompt(b)
        for words in ("The Long Book by A. Writer", "the tone of the book from beginning to end",
                      "the sex, the age, the pitch, the accent, the pace and the manner", "Chapter 2 paragraph 5."):
            self.assertIn(words, text)
        self.assertNotIn("Chapter 0 paragraph", text)


class DesignJob(JobCase):
    """Design jobs through the real runner, with the workers' work done by fake models."""

    def line(self):
        return design.sample_lines(self.book_dir)[0]["text"]

    def design_job(self, description="", character=None, state="idle", settings_data=None):
        """Adds the job, or starts the queue that holds it, and waits for it to end."""
        r = self.runner_for_job(settings_data)
        if self.queue.jobs():
            r.start()
        else:
            self.job = r.add_design("tale", description, self.line(), "English", 3, character)
        wait_for(lambda: r.status()["state"] == state and (state != "idle" or not self.queue.jobs()))
        return r

    def made(self):
        return [(r["seed"], r.get("character"), r["description"], r["ref_text"])
                for r in design.candidates(self.book_dir)]

    def test_an_empty_description_has_gemma_describe_the_narrator_then_the_samples_are_made_from_it(self):
        before = design.current_narrator(self.book_dir)
        self.design_job()
        self.assertEqual(self.job["description"], "")
        self.assertEqual((self.modules(), self.opened), (["speakers_worker", "design_worker"], ["gemma", "designer"]))
        record = cast.read_description(self.book_dir, cast.NARRATOR)
        self.assertEqual((record["character"], record["description"], record["ref_text"], record["prompt_version"]),
                         ("narrator", NARRATOR_VOICE, self.line(), describe.NARRATOR_PROMPT_VERSION))
        self.assertEqual(self.made(), [(n, None, NARRATOR_VOICE, self.line()) for n in (1, 2, 3)])
        self.assertEqual(design.current_narrator(self.book_dir), before)
        self.assertEqual(design.view(self.book_dir)["description"], NARRATOR_VOICE)
        self.assertFalse(self.queue.running)

    def test_a_typed_description_is_used_as_it_is_and_needs_no_language_model(self):
        self.design_job(OLD_MAN, settings_data=dict(CONFIG))
        self.assertEqual((self.modules(), self.opened), (["design_worker"], ["designer"]))
        self.assertEqual(self.made(), [(n, None, OLD_MAN, self.line()) for n in (1, 2, 3)])
        self.assertFalse(os.path.exists(os.path.join(self.book_dir, cast.DESCRIPTIONS)))

    def test_a_character_with_a_voice_is_described_for_its_design_job_and_keeps_its_voice(self):
        voice = self.give("k1", "lorry")
        self.design_job(character="k1")
        self.assertEqual(self.record("k1")["description"], "A voice for Mr. Lorry.")
        self.assertEqual(self.made(), [(n, "k1", "A voice for Mr. Lorry.", self.line()) for n in (1, 2, 3)])
        self.assertEqual([v["voice"] for v in self.voice_of("k1")], [voice])

    def test_a_job_killed_during_a_sample_makes_no_finished_description_or_sample_again(self):
        self.designer = DiesAt(2)
        self.design_job(state="failed")
        self.assertEqual([r["seed"] for r in design.candidates(self.book_dir)], [1])
        described = cast.read_description(self.book_dir, cast.NARRATOR)
        first = design.sha256_file(design.wav_path(self.book_dir, 1))
        self.designer, self.commands, self.opened = engine.FakeDesigner(), [], []
        self.design_job()
        self.assertEqual((self.modules(), self.opened), (["design_worker"], ["designer"]))
        self.assertEqual([c[3] for c in self.designer.calls], [2, 3])
        self.assertEqual(design.sha256_file(design.wav_path(self.book_dir, 1)), first)
        self.assertEqual(cast.read_description(self.book_dir, cast.NARRATOR), described)

    def test_an_answer_that_cannot_be_read_fails_the_job_and_says_to_type_a_description(self):
        self.gemma = speakers.FakeModel(lambda prompt, n: "No.")
        r = self.design_job(state="failed")
        self.assertIn("cannot read the answer 'No.'. Type a description of the voice", r.status()["error"])
        self.assertEqual((self.modules(), design.candidates(self.book_dir), len(self.queue.jobs())),
                         (["speakers_worker"], [], 1))

    def test_the_gemma_step_needs_the_speakers_figure(self):
        self.free = gpu.SPEAKERS_FREE_MB - 1
        r = self.design_job(state="failed")
        self.assertEqual(r.status()["error"], f"booknar: {self.free:,} MB free on the GPU; describing the voice "
                                              f"needs {gpu.SPEAKERS_FREE_MB:,} MB")
        self.assertEqual(self.commands, [])


if __name__ == "__main__":
    unittest.main()
