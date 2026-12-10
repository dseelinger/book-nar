import json
import os
import tempfile
import unittest

from booknar import atomic, cast, narration, parts, speakers
from booknar.guard import EliteRunning
from tests.unit.test_cast import DONE, REAL, make_book

MODEL = os.path.join("models", "gemma-4-12B-it-qat-q4_0-unquantized")
C004 = 4  # the chapter number of c004
C004_QUOTATIONS = ["c004.p016.q1", "c004.p021.q1", "c004.p022.q1", "c004.p028.q1", "c004.p098.q1",
                   "c004.p099.q1", "c004.p099.q2", "c004.p100.q1", "c004.p100.q2"]


def answer(lines, narrators=()):
    return json.dumps({"narrators": [{"from": f, "name": n} for f, n in narrators], "lines": lines})


def killed_after(n, respond):
    """A model's `respond` that raises KeyboardInterrupt on ask `n + 1`."""
    calls = []

    def respond_or_die(prompt, max_new_tokens):
        calls.append(prompt)
        if len(calls) > n:
            raise KeyboardInterrupt
        return respond(prompt, max_new_tokens)
    return respond_or_die


class Stage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.book_dir, self.voice = make_book(self.root)
        self.model_folder = os.path.join(self.root, MODEL)
        atomic.write_json(os.path.join(self.model_folder, "installed.json"), {"repo": "google/x", "revision": "abc"})
        self.chapter = narration.load_book(self.book_dir)["chapters"][C004]
        self.opened = 0
        cast.set_speakers(self.book_dir, True)

    def run_stage(self, model=None, numbers=(C004,), again=False, elite=lambda: [], paused=None, folder=None):
        self.model = model or speakers.FakeModel()
        self.messages = []

        def open_model():
            self.opened += 1
            return self.model
        return speakers.attribute(self.book_dir, model_folder=folder or self.model_folder, open_model=open_model,
                                  elite_running=elite, pause_requested=paused,
                                  numbers=set(numbers) if numbers is not None else None, again=again,
                                  report=lambda kind, text, record: self.messages.append((kind, text, record)))

    def stored(self, chapter_id="c004"):
        with open(cast.speakers_path(self.book_dir, chapter_id), encoding="utf-8") as f:
            return json.load(f)

    # The prompt and the answer

    def test_the_prompt_for_c004_numbers_its_quotations_with_their_quotation_ids(self):
        prompt = speakers.prompt(self.chapter)
        self.assertEqual(speakers.quotation_ids(self.chapter), C004_QUOTATIONS)
        text = prompt.split("CHAPTER:", 1)[1]
        for qid in C004_QUOTATIONS:
            self.assertEqual(text.count(f"[{qid}]“"), 1, qid)
        self.assertIn("[c004.p099] [c004.p099.q1]“I hope,” said Mr. Lorry, after another pause of feeble sympathy "
                      "and humility, [c004.p099.q2]“that you accompany Miss Manette to France?”", prompt)
        self.assertIn("[c004.p028] He set down his glass untouched. [c004.p028.q1]“This is Mam’selle!” said he.",
                      prompt)
        self.assertIn("[c004.p001] The Preparation", prompt)

    def test_asking_again_lists_only_the_quotations_not_yet_answered(self):
        prompt = speakers.prompt(self.chapter, ["c004.p099.q2", "c004.p100.q1"])
        self.assertIn("c004.p099.q2, c004.p100.q1.", prompt)
        self.assertNotIn("Narrators", prompt)
        self.assertIn("[c004.p016.q1]“", prompt)

    def test_the_parse_maps_answers_back_and_a_left_out_or_mistyped_quotation_is_null(self):
        text = ('Here it is: {"narrators": [{"from": "c004.p001", "name": null}, {"from": "c004.p900", "name": "X"}],'
                ' "lines": {"c004.p016.q1": "the waiter", "c004.p021.q1": {"speaker": "Mr.  Lorry"},'
                ' "c004.p022.q1": "unknown", "c004.p99.q1": "Mr. Lorry", "c004.p099.q2": "Mr. Lorry"}}')
        lines, narrators = speakers.parse(text, C004_QUOTATIONS, [p["id"] for p in self.chapter["paragraphs"]])
        self.assertEqual(lines, {"c004.p016.q1": "the waiter", "c004.p021.q1": "Mr. Lorry", "c004.p022.q1": None,
                                 "c004.p099.q2": "Mr. Lorry"})
        self.assertEqual(narrators, [{"from": "c004.p001", "name": None}])
        _, narrators = speakers.parse('{"narrators": [{"name": "Mr. Lorry", "from": "c004.p040"}]}', [],
                                      ["c004.p040"])
        self.assertEqual(narrators, [{"from": "c004.p040", "name": "Mr. Lorry"}])
        self.run_stage(speakers.FakeModel(lambda prompt, limit: text))
        self.assertEqual(self.stored()["lines"], {
            "c004.p016.q1": {"speaker": "the waiter"}, "c004.p021.q1": {"speaker": "Mr. Lorry"},
            "c004.p022.q1": {"speaker": None}, "c004.p028.q1": {"speaker": None}, "c004.p098.q1": {"speaker": None},
            "c004.p099.q1": {"speaker": None}, "c004.p099.q2": {"speaker": "Mr. Lorry"},
            "c004.p100.q1": {"speaker": None}, "c004.p100.q2": {"speaker": None}})

    def test_an_answer_cut_at_the_token_limit_is_asked_again_for_the_rest(self):
        first = answer({q: "Mr. Lorry" for q in C004_QUOTATIONS[:3]}, [("c004.p001", None)])[:-2]
        replies = iter([(first, True), (answer({"c004.p028.q1": "Lucie", "c004.p099.q1": "Mr. Lorry"})[:-2], True),
                        (answer({q: "Miss Pross" for q in C004_QUOTATIONS}), False)])
        self.run_stage(speakers.FakeModel(lambda prompt, limit: next(replies)))
        self.assertEqual(len(self.model.prompts), 3)
        self.assertIn(", ".join(C004_QUOTATIONS[3:]) + ".", self.model.prompts[1])
        self.assertIn("c004.p098.q1, c004.p099.q2, c004.p100.q1, c004.p100.q2.", self.model.prompts[2])
        stored = self.stored()
        self.assertEqual({q: v["speaker"] for q, v in stored["lines"].items()}, {
            **{q: "Mr. Lorry" for q in C004_QUOTATIONS[:3]}, "c004.p028.q1": "Lucie", "c004.p099.q1": "Mr. Lorry",
            "c004.p098.q1": "Miss Pross", "c004.p099.q2": "Miss Pross", "c004.p100.q1": "Miss Pross",
            "c004.p100.q2": "Miss Pross"})
        self.assertEqual(stored["narrators"], [{"from": "c004.p001", "name": None}])

    def test_asking_again_stops_when_an_answer_adds_nothing(self):
        self.run_stage(speakers.FakeModel(lambda prompt, limit: ('{"narrators": [], "lines": {', True)))
        self.assertEqual(len(self.model.prompts), 2)
        self.assertEqual({v["speaker"] for v in self.stored()["lines"].values()}, {None})

    # The file and when a chapter runs

    def test_the_file_has_the_format_the_resolver_reads_and_records_its_input(self):
        self.assertEqual(self.run_stage(), 1)
        stored = self.stored()
        model = {"backend": "transformers", "model": "gemma-4-12B-it-qat-q4_0-unquantized", "revision": "abc",
                 "quantization": "bnb-nf4"}
        self.assertEqual({k: stored[k] for k in ("format", "version", "chapter", "chapter_sha", "prompt_version",
                                                 *model)},
                         {"format": "booknar-speakers", "version": 1, "chapter": "c004",
                          "chapter_sha": self.chapter["sha256"], "prompt_version": speakers.PROMPT_VERSION, **model})
        self.assertEqual(stored["input_sha"], speakers.input_sha(self.chapter, model))
        self.assertIsNotNone(cast.read_speakers(self.book_dir, self.chapter))
        self.assertTrue(parts.Resolver(self.book_dir, self.voice).chapter(self.chapter).ready)
        self.assertEqual({line["state"] for line in parts.Resolver(self.book_dir, self.voice).lines(self.chapter)},
                         {"proposed"})
        self.assertEqual([k for k, _, _ in self.messages], ["plan", "chapter"])

    def test_input_sha_changes_with_the_text_model_revision_quantization_and_prompt_version(self):
        model = speakers.identity(self.model_folder)
        base = speakers.input_sha(self.chapter, model)
        changed = [speakers.input_sha(dict(self.chapter, sha256="0" * 64), model),
                   speakers.input_sha(self.chapter, dict(model, model="other")),
                   speakers.input_sha(self.chapter, dict(model, revision="def")),
                   speakers.input_sha(self.chapter, dict(model, quantization="q4_0"))]
        self.assertNotIn(base, changed)
        self.assertEqual(len(set(changed)), 4)

    def test_a_chapter_with_a_current_file_is_not_run_even_with_again(self):
        self.run_stage()
        before = self.stored()
        for again in (False, True):
            self.assertEqual(self.run_stage(again=again), 0)
            self.assertEqual(self.opened, 1)
        self.assertEqual(self.stored(), before)

    def test_a_changed_chapter_is_run_again(self):
        self.run_stage()
        path = cast.speakers_path(self.book_dir, "c004")
        atomic.write_json(path, dict(self.stored(), chapter_sha="0" * 64))
        self.assertEqual(self.run_stage(), 1)
        self.assertEqual(self.stored()["chapter_sha"], self.chapter["sha256"])

    def test_a_file_from_an_older_prompt_is_kept_and_run_only_with_again(self):
        self.run_stage()
        older = dict(self.stored(), prompt_version=0, input_sha="older",
                     lines={q: {"speaker": "Lucie"} for q in C004_QUOTATIONS})
        atomic.write_json(cast.speakers_path(self.book_dir, "c004"), older)
        self.assertEqual(self.run_stage(), 0)
        self.assertEqual(self.stored(), older)
        self.assertIn("1 chapter made with an older prompt or model kept (--again runs them)", self.messages[0][1])
        self.assertEqual(self.messages[0][2]["older"], 1)
        self.assertEqual(self.run_stage(again=True), 1)
        self.assertEqual(self.stored()["prompt_version"], speakers.PROMPT_VERSION)
        self.assertEqual(self.stored()["lines"]["c004.p016.q1"], {"speaker": "Mr. Lorry"})

    def test_a_damaged_file_is_run_again(self):
        self.run_stage()
        atomic.write_json(cast.speakers_path(self.book_dir, "c004"), dict(self.stored(), lines=[]))
        self.assertIsNone(cast.read_speakers(self.book_dir, self.chapter))
        self.assertEqual(self.run_stage(), 1)
        self.assertIsNotNone(cast.read_speakers(self.book_dir, self.chapter))

    def test_a_file_from_another_model_is_kept_without_again(self):
        self.run_stage()
        before = self.stored()
        other = os.path.join(self.root, "models", "another-model")
        self.assertEqual(self.run_stage(folder=other), 0)
        self.assertEqual(self.stored(), before)
        self.assertEqual(self.run_stage(folder=other, again=True), 1)
        self.assertEqual(self.stored()["model"], "another-model")

    def test_a_killed_run_keeps_the_chapters_already_written(self):
        fake = speakers.FakeModel()
        killed = speakers.FakeModel(killed_after(2, fake.respond))
        with self.assertRaises(KeyboardInterrupt):
            self.run_stage(killed, numbers=(2, 3, C004))
        self.assertIsNotNone(cast.read_speakers(self.book_dir, narration.load_book(self.book_dir)["chapters"][2]))
        self.assertIsNotNone(cast.read_speakers(self.book_dir, narration.load_book(self.book_dir)["chapters"][3]))
        self.assertFalse(os.path.exists(cast.speakers_path(self.book_dir, "c004")))
        self.assertEqual([n for n in os.listdir(os.path.join(self.book_dir, cast.SPEAKERS)) if n.endswith(".tmp")], [])
        self.assertEqual(self.run_stage(numbers=(2, 3, C004)), 1)
        self.assertEqual(len(self.model.prompts), 1)
        self.assertIn("[c004.p016.q1]", self.model.prompts[0])

    def test_a_chapter_too_long_for_the_card_is_skipped_and_the_run_carries_on(self):
        fake = speakers.FakeModel()

        def respond(prompt, limit):
            if "[c002.p001]" in prompt:
                raise speakers.TooLong("a 21,000-token prompt does not fit in the GPU's memory")
            return fake.respond(prompt, limit)
        self.assertEqual(self.run_stage(speakers.FakeModel(respond), numbers=(2, 3)), 1)
        self.assertFalse(os.path.exists(cast.speakers_path(self.book_dir, "c002")))
        self.assertTrue(os.path.exists(cast.speakers_path(self.book_dir, "c003")))
        self.assertEqual([k for k, _, _ in self.messages], ["plan", "skipped", "chapter"])
        self.assertIn("c002 Chapter 2  not attributed: a 21,000-token prompt does not fit", self.messages[1][1])
        self.assertEqual(self.run_stage(numbers=(2, 3)), 1)
        self.assertIn("[c002.p001]", self.model.prompts[0])

    def test_front_matter_is_not_run_unless_named(self):
        b = narration.load_book(self.book_dir)
        b["chapters"][0]["front_matter"] = True
        atomic.write_json(os.path.join(self.book_dir, "book.json"), b)
        self.run_stage(numbers=None)
        self.assertFalse(os.path.exists(cast.speakers_path(self.book_dir, "c000")))
        self.assertTrue(os.path.exists(cast.speakers_path(self.book_dir, "c001")))
        self.run_stage(numbers=(0,))
        self.assertTrue(os.path.exists(cast.speakers_path(self.book_dir, "c000")))

    def test_a_rerun_never_changes_an_assigned_line(self):
        k1 = cast.add_character(self.book_dir, "Lucie")
        cast.assign_line(self.book_dir, "c004.p016.q1", k1)
        with open(cast.assigned_path(self.book_dir), "rb") as f:
            assigned = f.read()
        self.run_stage()
        atomic.write_json(cast.speakers_path(self.book_dir, "c004"), dict(self.stored(), input_sha="older"))
        self.run_stage(again=True)
        with open(cast.assigned_path(self.book_dir), "rb") as f:
            self.assertEqual(f.read(), assigned)
        states = {line["id"]: line for line in parts.Resolver(self.book_dir, self.voice).lines(self.chapter)}
        self.assertEqual(states["c004.p016.q1"], {"id": "c004.p016.q1", "state": "assigned", "character": k1})

    def test_a_book_with_speakers_off_is_left_alone_and_keeps_every_done_clip(self):
        cast.set_speakers(self.book_dir, False)
        self.assertEqual(self.run_stage(), 0)
        self.assertEqual(self.opened, 0)
        self.assertFalse(os.path.exists(cast.speakers_path(self.book_dir, "c004")))
        self.assertIn("speakers are off", self.messages[0][1])
        resolved = parts.Resolver(self.book_dir, self.voice).chapter(self.chapter)
        done = narration.read_done(os.path.join(self.book_dir, narration.WORK, "c004", narration.DONE))
        self.assertEqual(sum(all(parts.is_done(p, done.get(p.id), os.path.join(
            self.book_dir, narration.WORK, "c004", f"{p.id}.flac")) for p in ps) for _, ps in resolved.sentences), DONE)

    # The guard, pausing and the lock

    def test_the_guard_is_checked_before_the_model_loads_and_before_each_chapter(self):
        with self.assertRaises(EliteRunning):
            self.run_stage(elite=lambda: ["EliteDangerous64.exe"])
        self.assertEqual(self.opened, 0)
        checks = []

        def elite():
            checks.append(self.opened)
            return ["EliteDangerous64.exe"] if len(checks) == 3 else []
        with self.assertRaises(EliteRunning):
            self.run_stage(numbers=(2, 3), elite=elite)
        self.assertEqual(checks, [0, 1, 1])
        self.assertTrue(os.path.exists(cast.speakers_path(self.book_dir, "c002")))
        self.assertFalse(os.path.exists(cast.speakers_path(self.book_dir, "c003")))

    def test_a_pause_stops_before_the_next_chapter(self):
        asked = []
        with self.assertRaises(narration.Paused):
            self.run_stage(numbers=(2, 3), paused=lambda: (asked.append(1), len(asked) > 2)[1])
        self.assertTrue(os.path.exists(cast.speakers_path(self.book_dir, "c002")))
        self.assertFalse(os.path.exists(cast.speakers_path(self.book_dir, "c003")))

    def test_a_second_run_on_the_book_is_refused_while_one_holds_it(self):
        with speakers.holding(self.book_dir):
            self.assertIn("is being attributed by", speakers.holder(self.book_dir))
            with self.assertRaises(narration.Held):
                self.run_stage()
        self.assertIsNone(speakers.holder(self.book_dir))
        self.assertEqual(self.run_stage(), 1)

    def test_attributing_does_not_hold_the_narration_lock(self):
        k1 = cast.add_character(self.book_dir, "Lucie")

        def respond(prompt, limit):
            cast.set_speakers(self.book_dir, True)
            cast.assign_line(self.book_dir, "c004.p016.q1", k1)
            return answer({})
        self.assertEqual(self.run_stage(speakers.FakeModel(respond)), 1)

    def test_identity_without_an_installed_record_has_no_revision(self):
        self.assertEqual(speakers.identity(os.path.join(self.root, "elsewhere", "gemma") + os.sep),
                         {"backend": "transformers", "model": "gemma", "revision": None, "quantization": "bnb-nf4"})


if __name__ == "__main__":
    unittest.main()
