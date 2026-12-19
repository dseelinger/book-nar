import json
import os
import re
import tempfile
import unittest
from unittest import mock

from booknar import atomic, cast, home, narration, parts, speakers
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

CONTEXT_HEADING = "The end of what came before, for context only. Do not answer for it:"
OWN_HEADING = "The part to answer for:"


def paragraph(n, text):
    pid = f"c004.p{n:03d}"
    return {"id": pid, "sentences": [{"id": f"{pid}.s001", "text": text}]}


def long_chapter(count=12):
    """`count` paragraphs of one quotation each, all of one length."""
    return {"id": "c004", "title": "CHAPTER IV.", "sha256": "1" * 64,
            "paragraphs": [paragraph(n, f"“Line {n:02d},” said speaker {n:02d}, " + "and so on " * 20 + "again.")
                           for n in range(1, count + 1)]}


def story_chapter():
    """A story told over c004.p002 to p005, between two paragraphs of its frame."""
    filler = "and so on " * 20
    texts = [f"“Begin, {filler}” said the host.", f"“Once upon a time {filler}", f"“Then {filler}",
             f"“And then {filler}", f"“The end {filler}”", f"“Well?” said Franz. {filler}"]
    return {"id": "c004", "title": "CHAPTER IV.", "sha256": "2" * 64,
            "paragraphs": [paragraph(n, text) for n, text in enumerate(texts, 1)]}


BEGINS_INSIDE = "The part to answer for begins inside a quotation spoken by"


def tokens(prompt):
    return speakers.FakeModel().tokens(prompt)


def asked_ids(prompt):
    """The quotation IDs marked in the prompt's chapter text."""
    return re.findall(r"\[(c\d+\.p\d+\.q\d+)\]“", prompt.split("CHAPTER:", 1)[1])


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

    def run_stage(self, model=None, numbers=(C004,), again=False, elite=lambda: [], paused=None, folder=None,
                  **options):
        self.model = model or speakers.FakeModel()
        self.messages = []

        def open_model():
            self.opened += 1
            return self.model
        return speakers.attribute(self.book_dir, model_folder=folder or self.model_folder, open_model=open_model,
                                  elite_running=elite, pause_requested=paused,
                                  numbers=set(numbers) if numbers is not None else None, again=again,
                                  report=lambda kind, text, record: self.messages.append((kind, text, record)),
                                  **options)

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
        home.ensure(self.book_dir)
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
        done = narration.read_done(os.path.join(narration.work_dir(self.book_dir), "c004", narration.DONE))
        self.assertEqual(sum(all(parts.is_done(p, done.get(p.id), os.path.join(
            narration.work_dir(self.book_dir), "c004", f"{p.id}.flac")) for p in ps) for _, ps in resolved.sentences), DONE)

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


    # Long chapters

    def in_windows(self, chapter, limit=900, context=500):
        """`chapter` cut at `limit` tokens with `context` characters of context."""
        with mock.patch.object(speakers, "CONTEXT_CHARACTERS", context):
            return speakers.windows(chapter, tokens, limit)

    def test_a_chapter_at_the_limit_gets_the_prompt_for_the_whole_chapter(self):
        chapter = long_chapter()
        whole = speakers.prompt(chapter)
        model = speakers.FakeModel()
        speakers.ask(model, chapter, tokens(whole))
        self.assertEqual(model.prompts, [whole])
        self.assertNotIn(CONTEXT_HEADING, whole)
        self.assertGreater(len(speakers.windows(chapter, tokens, tokens(whole) - 1)), 1)

    def test_a_longer_chapter_is_cut_at_paragraph_boundaries_into_prompts_within_the_limit(self):
        chapter = long_chapter()
        cut = self.in_windows(chapter)
        self.assertGreater(len(cut), 2)
        self.assertEqual([p for w in cut for p in w.chapter["paragraphs"]], chapter["paragraphs"])
        end = 0
        for window in cut:
            self.assertLessEqual(tokens(speakers.prompt(window.chapter, context=window.context)), 900)
            end += len(window.chapter["paragraphs"])
            if end < len(chapter["paragraphs"]):
                more = dict(chapter, paragraphs=window.chapter["paragraphs"] + [chapter["paragraphs"][end]])
                self.assertGreater(tokens(speakers.prompt(more, context=window.context)), 900)

    def test_each_quotation_is_asked_of_one_window_and_context_paragraphs_carry_no_ids(self):
        chapter = long_chapter()
        model = speakers.FakeModel()
        with mock.patch.object(speakers, "CONTEXT_CHARACTERS", 500):
            lines, _, asked = speakers.ask(model, chapter, 900)
        self.assertEqual(len(asked), len(model.prompts))
        self.assertEqual([q for p in model.prompts for q in asked_ids(p)], speakers.quotation_ids(chapter))
        self.assertEqual(set(lines.values()), {"Mr. Lorry"})
        self.assertNotIn(CONTEXT_HEADING, model.prompts[0])
        for prompt in model.prompts[1:]:
            context = prompt.split(CONTEXT_HEADING, 1)[1].split(OWN_HEADING, 1)[0]
            self.assertNotIn("[c004", context)
            self.assertIn("said speaker", context)

    def test_every_prompts_example_answer_gives_a_stand_in_name_and_not_an_ellipsis(self):
        chapter = long_chapter()
        model = speakers.FakeModel(lambda prompt, limit: ('{"lines": {', True))
        speakers.ask(model, chapter)
        with mock.patch.object(speakers, "CONTEXT_CHARACTERS", 500):
            speakers.ask(model, chapter, 900)
        self.assertGreater(len(model.prompts), 4)
        for prompt in model.prompts:
            self.assertIn('": "speaker name"', prompt)
            self.assertNotIn('": "…"', prompt)

    def test_a_speaker_given_as_the_examples_stand_in_is_unattributed(self):
        lines, _ = speakers.parse('{"lines": {"c004.p016.q1": "speaker name"}}', C004_QUOTATIONS)
        self.assertEqual(lines, {"c004.p016.q1": None})

    def test_context_is_the_whole_paragraphs_before_a_window_up_to_the_limit(self):
        chapter = long_chapter()
        length = len(chapter["paragraphs"][0]["sentences"][0]["text"])
        for characters, count in ((length - 1, 0), (length, 1), (2 * length - 1, 1), (2 * length, 2)):
            window = self.in_windows(chapter, limit=900, context=characters)[1]
            start = chapter["paragraphs"].index(window.chapter["paragraphs"][0])
            self.assertEqual(window.context, chapter["paragraphs"][start - count:start], characters)

    def test_a_paragraph_over_the_limit_is_a_window_of_its_own(self):
        chapter = long_chapter(3)
        cut = speakers.windows(chapter, tokens, 1)
        self.assertEqual([w.chapter["paragraphs"] for w in cut], [[p] for p in chapter["paragraphs"]])

    def test_asking_again_after_a_cut_answer_sends_only_that_window(self):
        chapter = long_chapter()
        replies = []

        def respond(prompt, limit):
            replies.append(prompt)
            if len(replies) == 1:
                return '{"lines": {"' + asked_ids(prompt)[0] + '": "Lucie"', True
            return answer({q: "Mr. Lorry" for q in speakers.quotation_ids(chapter)})
        model = speakers.FakeModel(respond)
        with mock.patch.object(speakers, "CONTEXT_CHARACTERS", 500):
            lines, _, asked = speakers.ask(model, chapter, 900)
        first, again = model.prompts[0], model.prompts[1]
        self.assertEqual(again.split("CHAPTER:", 1)[1], first.split("CHAPTER:", 1)[1])
        self.assertEqual([len(w) for w in asked], [2] + [1] * (len(asked) - 1))
        self.assertEqual(lines[speakers.quotation_ids(chapter)[0]], "Lucie")
        self.assertEqual(set(lines.values()), {"Lucie", "Mr. Lorry"})

    def test_asking_again_lists_no_more_quotations_than_fit_and_asks_the_rest_after(self):
        chapter = long_chapter(40)
        ids = speakers.quotation_ids(chapter)
        limit = tokens(speakers.prompt(chapter))

        def count(prompt):
            # A re-ask counts as over the limit when it lists more than 25 quotations.
            if "Narrators" in prompt:
                return tokens(prompt)
            listed = prompt.split("if it is a thought): ", 1)[1].split(".\n", 1)[0]
            return limit + (len(listed.split(", ")) > 25)

        def respond(prompt, budget):
            if "Narrators" in prompt:
                return '{"lines": {', True
            return answer({q: "Mr. Lorry" for q in ids})
        model = speakers.FakeModel(respond, count)
        lines, _, _ = speakers.ask(model, chapter, limit)
        self.assertEqual(len(model.prompts), 3)
        self.assertIn(", ".join(ids[:25]) + ".", model.prompts[1])
        self.assertIn(", ".join(ids[25:]) + ".", model.prompts[2])
        self.assertTrue(all(model.tokens(p) <= limit for p in model.prompts))
        self.assertEqual(set(lines.values()), {"Mr. Lorry"})

    def test_a_window_over_the_limit_by_itself_is_asked_again_for_all_its_quotations_at_once(self):
        chapter = long_chapter(1)
        chapter["paragraphs"] = [paragraph(1, " ".join(f"“Line {n}.”" for n in range(1, 6)))]
        ids = speakers.quotation_ids(chapter)
        replies = iter([('{"lines": {', True), (answer({q: "Mr. Lorry" for q in ids}), False)])
        model = speakers.FakeModel(lambda prompt, limit: next(replies))
        lines, _, _ = speakers.ask(model, chapter, 1)
        self.assertEqual(len(model.prompts), 2)
        self.assertIn(", ".join(ids) + ".", model.prompts[1])
        self.assertEqual(set(lines.values()), {"Mr. Lorry"})

    def test_narrator_stretches_join_with_a_repeated_name_merged_and_a_missing_start_carried_over(self):
        chapter = long_chapter()
        with mock.patch.object(speakers, "CONTEXT_CHARACTERS", 500):
            starts = [w.chapter["paragraphs"][0]["id"] for w in speakers.windows(chapter, tokens, 900)]
            later = f"c004.p{int(starts[2][-3:]) + 1:03d}"
            stretches = iter([[(starts[0], "Lucie")], [(starts[1], "Lucie")], [(later, "Mr. Lorry")]])
            model = speakers.FakeModel(lambda prompt, limit: answer({}, next(stretches, [])))
            _, narrators, _ = speakers.ask(model, chapter, 900)
        self.assertEqual(narrators, [{"from": starts[0], "name": "Lucie"}, {"from": later, "name": "Mr. Lorry"}])

    def test_a_chapter_asked_in_windows_is_written_once_and_reports_them(self):
        class Measured(speakers.FakeModel):
            def memory(self):
                return {"allocated_mb": 9000 + len(self.prompts), "reserved_mb": 10000}
        model = Measured()
        self.assertEqual(self.run_stage(model, window_tokens=1800), 1)
        kind, text, record = self.messages[-1]
        count = len(model.prompts)
        self.assertGreater(count, 1)
        self.assertEqual(sorted(self.stored()["lines"]), sorted(C004_QUOTATIONS))
        self.assertEqual((record["windows"], record["asks"], record["cut"]), (count, count, False))
        self.assertEqual(record["prompt_tokens"], max(model.tokens(p) for p in model.prompts))
        self.assertEqual(record["window_allocated_mb"], [9001 + n for n in range(count)])
        self.assertEqual(record["allocated_mb"], 9000 + count)
        self.assertIn(f", {count} windows, ", text)

    def test_a_cut_last_answer_in_any_window_marks_the_chapter_cut(self):
        fake = speakers.FakeModel()
        calls = []

        def respond(prompt, limit):
            calls.append(prompt)
            return ('{"lines": {', True) if len(calls) <= 2 else fake.respond(prompt, limit)
        self.run_stage(speakers.FakeModel(respond), window_tokens=1800)
        self.assertGreater(self.messages[-1][2]["windows"], 1)
        self.assertTrue(self.messages[-1][2]["cut"])

    def test_a_window_too_long_for_the_card_leaves_the_chapter_without_a_file(self):
        fake = speakers.FakeModel()

        def respond(prompt, limit):
            if CONTEXT_HEADING in prompt:
                raise speakers.TooLong("a 9,000-token prompt does not fit in the GPU's memory")
            return fake.respond(prompt, limit)
        model = speakers.FakeModel(respond)
        self.assertEqual(self.run_stage(model, window_tokens=1800), 0)
        self.assertEqual(len(model.prompts), 2)
        self.assertFalse(os.path.exists(cast.speakers_path(self.book_dir, "c004")))
        self.assertEqual([k for k, _, _ in self.messages], ["plan", "skipped"])

    # Quotations that run over paragraphs

    def story_windows(self, respond=None):
        """`(prompts, limit)` of `story_chapter` asked in windows, the first of them p001 to p003."""
        chapter = story_chapter()
        limit = tokens(speakers.prompt(dict(chapter, paragraphs=chapter["paragraphs"][:3])))
        model = speakers.FakeModel(respond)
        with mock.patch.object(speakers, "CONTEXT_CHARACTERS", 250):
            speakers.ask(model, chapter, limit)
        return model.prompts, limit

    def test_quotation_ids_leaves_out_continuations(self):
        self.assertEqual(speakers.quotation_ids(story_chapter()), ["c004.p001.q1", "c004.p002.q1", "c004.p006.q1"])

    def test_no_id_appears_before_a_continuation(self):
        text = speakers.prompt(story_chapter()).split("CHAPTER:", 1)[1]
        self.assertIn("[c004.p002] [c004.p002.q1]“Once", text)
        for opening in ("[c004.p003] “Then", "[c004.p004] “And then", "[c004.p005] “The end"):
            self.assertIn(opening, text)

    def test_the_prompt_says_a_long_quotation_has_one_id_and_a_story_has_one_speaker(self):
        full = speakers.prompt(story_chapter())
        self.assertIn("A quotation that runs over several paragraphs opens each of them with “ and has one ID", full)
        self.assertIn("Narration is the text outside quotation marks.", full)
        for text in (full, speakers.prompt(story_chapter(), ["c004.p002.q1"])):
            self.assertIn("A story told inside quotation marks is spoken by its teller", text)

    def test_a_window_cut_inside_a_chain_does_not_mark_its_first_paragraph(self):
        prompts, limit = self.story_windows()
        own = prompts[1].split(OWN_HEADING, 1)[1]
        self.assertTrue(own.strip().startswith("[c004.p004] “And then"), own[:80])
        self.assertEqual([q for p in prompts for q in asked_ids(p)], speakers.quotation_ids(story_chapter()))
        self.assertTrue(all(tokens(p) <= limit for p in prompts))

    def test_a_window_that_begins_inside_a_quotation_is_told_who_speaks_it(self):
        prompts, _ = self.story_windows()
        line = f"{BEGINS_INSIDE} Mr. Lorry."
        self.assertNotIn(BEGINS_INSIDE, prompts[0])
        self.assertIn(line, prompts[1])
        self.assertLess(prompts[1].index(line), prompts[1].index(CONTEXT_HEADING))

    def test_a_window_is_told_nothing_after_a_null_answer(self):
        prompts, _ = self.story_windows(lambda prompt, limit: '{"narrators": [], "lines": {}}')
        self.assertGreater(len(prompts), 1)
        self.assertNotIn(BEGINS_INSIDE, "".join(prompts))

    def test_input_sha_changes_with_the_window_and_context_limits(self):
        model = speakers.identity(self.model_folder)
        seen = {speakers.input_sha(self.chapter, model)}
        for name in ("WINDOW_TOKENS", "CONTEXT_CHARACTERS"):
            with mock.patch.object(speakers, name, getattr(speakers, name) + 1):
                seen.add(speakers.input_sha(self.chapter, model))
        self.assertEqual(len(seen), 3)

if __name__ == "__main__":
    unittest.main()
