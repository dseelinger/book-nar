import json
import os
import re
import tempfile
import unittest

from booknar import atomic, book, cast, grouping, home, jobs, narration, parts, speakers, web
from booknar.guard import EliteRunning
from tests.unit.test_speakers_api import Case
from tests.unit.test_web import FakeRunner, headers

MODEL = os.path.join("models", "gemma-test")
GROUP_HEADING = "Find the names that mean the same person."

# Who speaks each quotation, by chapter: "the stranger" speaks in two chapters.
SPOKEN = {
    1: [("Good day", "Mr. Lorry"), ("Good day to you", "Mr. Jarvis Lorry"), ("Where is she", "the elderly gentleman"),
        ("Here", "Miss Manette"), ("Yes", "the daughter"), ("Hush", "the stranger"), ("Well", "Mr. Lorry")],
    2: [("Again", "Mr. Lorry"), ("Still", "Miss Manette"), ("Who", "the stranger"), ("Mine", "Defarge"),
        ("Come", "Miss Manette")],
}
LORRY = ["Mr. Lorry", "Mr. Jarvis Lorry", "the elderly gentleman"]
MANETTE = ["Miss Manette", "the daughter"]


def make_book(root):
    """A book of three chapters: c000 with no quotation, and c001 and c002 with those of `SPOKEN`."""
    chapters = [{"index": 0, "title": "Chapter 0", "paragraphs": [["Chapter 0 has words."]]}]
    for n, spoken in SPOKEN.items():
        chapters.append({"index": n, "title": f"Chapter {n}",
                         "paragraphs": [[f"“{words},” said {who}."] for words, who in spoken]})
    b = book.from_chapters_json({"frontMatter": False, "chapters": chapters}, title="A Tale", author="An Author",
                                source="S", source_sha256="0" * 64)
    book_dir = os.path.join(root, "books", "grouped")
    atomic.write_json(os.path.join(book_dir, book.FILE), b)
    home.ensure(book_dir)
    return book_dir


def chapter_answer(prompt):
    """Each quotation of the prompt's chapter given to the speaker its paragraph names."""
    text = prompt.split("CHAPTER:", 1)[1]
    lines = {qid: who for qid, who in re.findall(r"\[(c\d+\.p\d+\.q\d+)\]“[^”]*,” said ([^.\n\[]+(?:\.[^.\n\[]+)?)\.", text)}
    return json.dumps({"narrators": [], "lines": lines})


def responder(groups):
    """A model's `respond`: chapters as `chapter_answer`, and `groups` to the grouping prompt, which may
    be text or a list."""
    def respond(prompt, max_new_tokens):
        if GROUP_HEADING in prompt:
            return groups if isinstance(groups, str) else json.dumps({"groups": groups})
        return chapter_answer(prompt)
    return respond


def asked_names(prompt):
    return re.findall(r'^"([^"]+)": \d+ lines?', prompt.split("NAMES:", 1)[1], re.M)


class Grouping(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.book_dir = make_book(self.root)
        self.model_folder = os.path.join(self.root, MODEL)
        atomic.write_json(os.path.join(self.model_folder, "installed.json"), {"repo": "google/x", "revision": "abc"})
        self.opened = 0
        cast.set_speakers(self.book_dir, True)
        self.api = web.Api(FakeRunner(jobs.Queue(os.path.join(self.root, "books"))))

    def run_stage(self, respond=None, numbers=None, elite=lambda: [], again=False, **options):
        self.model = speakers.FakeModel(respond or responder([LORRY, MANETTE]))
        self.messages = []

        def open_model():
            self.opened += 1
            return self.model
        return speakers.attribute(self.book_dir, model_folder=self.model_folder, open_model=open_model,
                                  elite_running=elite, numbers=numbers, again=again,
                                  report=lambda kind, text, record: self.messages.append((kind, text, record)),
                                  **options)

    def groups(self):
        return grouping.read(self.book_dir)

    def group_prompts(self):
        return [p for p in self.model.prompts if GROUP_HEADING in p]

    def call(self, method, target, body=None):
        fields = {"Host": "127.0.0.1:8470"}
        data = b""
        if method != "GET":
            fields["Content-Type"] = "application/json"
            data = json.dumps(body or {}).encode()
        status, _, reply, _ = self.api.handle(method, target, headers(**fields), data)
        return status, json.loads(reply) if reply.startswith(b"{") else reply.decode()

    def view(self):
        status, view = self.call("GET", "/api/speakers/grouped")
        self.assertEqual(status, 200, view)
        return view

    def answer(self, main, names, answer):
        return self.call("POST", "/api/speakers/grouped/group", {"main": main, "names": names, "answer": answer})

    def asked(self):
        """Each group the page shows, as `(main, [name, ...])`."""
        return [(g["main"], [n["name"] for n in g["names"]]) for g in self.view()["groups"]]

    def grouped(self, groups=(LORRY, MANETTE)):
        """Attributes every chapter and groups the names into `groups`."""
        self.run_stage(responder([list(g) for g in groups]))

    # The run

    def test_a_run_that_leaves_no_chapter_waiting_groups_the_names_with_the_model_already_loaded(self):
        self.assertEqual(self.run_stage(), 3)
        self.assertEqual(self.opened, 1)
        (prompt,) = self.group_prompts()
        self.assertEqual(asked_names(prompt), ["Miss Manette", "Mr. Lorry", "Defarge", "Mr. Jarvis Lorry",
                                               "the daughter", "the elderly gentleman"])
        self.assertIn('"Miss Manette": 3 lines, in chapters 1 and 2. Passage: “Where is she,” said the elderly gentleman. '
                      '“Here,” said Miss Manette.', prompt)
        self.assertIn('"Defarge": 1 line, in chapter 2. Passage: “Who,” said the stranger. “Mine,” said Defarge.',
                      prompt)
        record = self.groups()
        self.assertEqual(record["groups"], [LORRY, MANETTE])
        self.assertEqual({k: record[k] for k in ("backend", "model", "revision", "quantization", "prompt_version",
                                                  "asked", "left_out")},
                         {"backend": "transformers", "model": "gemma-test", "revision": "abc",
                          "quantization": "bnb-nf4", "prompt_version": grouping.PROMPT_VERSION, "asked": 6,
                          "left_out": 0})
        self.assertRegex(record["made_at"], r"^\d{4}-\d\d-\d\dT")
        self.assertEqual(len(record["input_sha"]), 64)
        kind, text, line = self.messages[-1]
        self.assertEqual((kind, line["grouped"], line["groups"]), ("groups", True, 2))
        self.assertIn("6 names grouped into 2 groups", text)

    def test_a_run_that_leaves_a_chapter_waiting_groups_nothing(self):
        self.run_stage(numbers={1})
        self.assertEqual(self.group_prompts(), [])
        self.assertIsNone(self.groups())

    def test_a_current_groups_file_is_never_made_again_and_needs_no_model(self):
        self.run_stage()
        before = self.groups()
        self.opened = 0
        self.assertEqual(self.run_stage(), 0)
        self.assertEqual((self.opened, self.model.prompts, self.groups()), (0, [], before))

    def test_a_book_attributed_before_grouping_is_grouped_without_attributing_a_chapter_again(self):
        self.run_stage()
        os.remove(grouping.path(self.book_dir))
        made = [cast.read_speakers(self.book_dir, c)["made_at"] for c in narration.load_book(self.book_dir)["chapters"][1:]]
        self.assertTrue(grouping.wanted(self.book_dir))
        self.assertTrue(self.view()["group_wanted"])
        status, reply = self.call("POST", "/api/speakers/grouped/find")
        self.assertEqual((status, reply["job"]["kind"]), (201, "speakers"))
        self.assertEqual(self.run_stage(), 0)
        self.assertEqual(len(self.model.prompts), 1)
        self.assertEqual(self.model.prompts, self.group_prompts())
        self.assertEqual(made, [cast.read_speakers(self.book_dir, c)["made_at"]
                                for c in narration.load_book(self.book_dir)["chapters"][1:]])
        self.assertFalse(self.view()["group_wanted"])

    def test_finding_speakers_queues_no_job_once_the_names_are_grouped(self):
        self.grouped()
        status, reply = self.call("POST", "/api/speakers/grouped/find")
        self.assertEqual((status, reply["job"]), (201, None))

    def test_an_answer_that_cannot_be_read_is_reported_writes_no_file_and_does_not_fail_the_run(self):
        self.assertEqual(self.run_stage(responder("I cannot tell.")), 3)
        self.assertIsNone(self.groups())
        kind, text, line = self.messages[-1]
        self.assertEqual((kind, line["grouped"]), ("groups", False))
        self.assertIn("cannot read the answer", text)

    def test_a_prompt_that_does_not_fit_the_card_is_reported_and_writes_no_file(self):
        def respond(prompt, max_new_tokens):
            if GROUP_HEADING in prompt:
                raise speakers.TooLong("a 9,000-token prompt does not fit in the GPU's memory")
            return chapter_answer(prompt)
        self.assertEqual(self.run_stage(respond), 3)
        self.assertIsNone(self.groups())
        self.assertEqual(self.messages[-1][2]["reason"], "a 9,000-token prompt does not fit in the GPU's memory")

    def test_a_name_gemma_returns_that_was_not_asked_about_is_dropped(self):
        self.run_stage(responder([["Mr. Lorry", "Sydney Carton", "Mr. Jarvis Lorry"], ["the stranger", "Defarge"],
                                  ["miss  manette", "Mr. Lorry", "the daughter"]]))
        self.assertEqual(self.groups()["groups"], [["Mr. Lorry", "Mr. Jarvis Lorry"], ["Miss Manette", "the daughter"]])

    def test_only_the_lists_inside_the_groups_array_are_read(self):
        text = '{"groups": [["Mr. Lorry", "Mr. Jarvis Lorry"]], "unsure": [["Defarge", "Miss Manette"]]}'
        self.assertEqual(grouping.parse(text, ["Mr. Lorry", "Mr. Jarvis Lorry", "Defarge", "Miss Manette"]),
                         [["Mr. Lorry", "Mr. Jarvis Lorry"]])

    def test_a_killed_run_attributes_no_finished_chapter_again(self):
        respond = responder([LORRY])
        calls = []

        def killed(prompt, max_new_tokens):
            calls.append(prompt)
            if GROUP_HEADING in prompt:
                raise KeyboardInterrupt
            return respond(prompt, max_new_tokens)
        with self.assertRaises(KeyboardInterrupt):
            self.run_stage(killed)
        self.assertEqual(len(calls), 4)
        self.assertIsNone(self.groups())
        self.assertEqual(self.run_stage(respond), 0)
        self.assertEqual(self.model.prompts, self.group_prompts())
        self.assertEqual(self.groups()["groups"], [LORRY])

    def test_a_guarded_program_stops_the_run_before_the_group_is_asked(self):
        checks = []

        def elite():
            checks.append(1)
            return ["EliteDangerous64.exe"] if len(checks) > 4 else []
        with self.assertRaises(EliteRunning):
            self.run_stage(elite=elite)
        self.assertEqual(self.group_prompts(), [])
        self.assertIsNone(self.groups())
        self.assertIsNotNone(cast.read_speakers(self.book_dir, narration.load_book(self.book_dir)["chapters"][2]))

    def test_names_that_do_not_fit_the_window_are_left_out_and_counted(self):
        b = narration.load_book(self.book_dir)
        self.run_stage(responder("{}"))
        found = grouping.names(self.book_dir, b)
        texts = grouping.passages(b, found)
        room = len(grouping.prompt(b, found[:3], texts[:3]))
        text, asked = grouping.fit(b, found, len, room)
        self.assertEqual((asked, asked_names(text)), (3, ["Miss Manette", "Mr. Lorry", "Defarge"]))
        model = speakers.FakeModel(responder([LORRY]), count=len)
        speakers.group(self.book_dir, b, speakers.identity(self.model_folder), lambda: model,
                       elite_running=lambda: [], pause_requested=None, again=False, window_tokens=room,
                       report=lambda kind, text, record: self.messages.append((kind, text, record)))
        self.assertEqual((self.groups()["asked"], self.groups()["left_out"]), (3, 3))
        self.assertEqual(self.groups()["groups"], [])
        self.assertIn("3 names did not fit", self.messages[-1][1])

    def test_with_fewer_than_two_names_the_file_is_written_without_the_model(self):
        b = narration.load_book(self.book_dir)
        for c in b["chapters"]:
            atomic.write_json(cast.speakers_path(self.book_dir, c["id"]), speakers.record(
                c, speakers.identity(self.model_folder), {}, [], "2026-12-17T00:00:00Z"))
        self.run_stage()
        self.assertEqual((self.opened, self.groups()["groups"]), (0, []))
        self.assertFalse(self.view()["group_wanted"])

    # The page

    def test_the_page_shows_each_group_under_its_proper_name_with_the_most_lines(self):
        self.grouped()
        view = self.view()
        self.assertEqual(view["groups"], [
            {"main": "Mr. Lorry", "character": None, "lines": 3, "names": [
                {"name": "Mr. Jarvis Lorry", "lines": 1, "chapters": [1], "label": False},
                {"name": "the elderly gentleman", "lines": 1, "chapters": [1], "label": True}]},
            {"main": "Miss Manette", "character": None, "lines": 3, "names": [
                {"name": "the daughter", "lines": 1, "chapters": [1], "label": True}]}])
        self.assertFalse(view["group_wanted"])

    def test_yes_on_a_proper_name_makes_the_main_name_a_character_and_adds_the_name(self):
        self.grouped()
        status, reply = self.answer("Mr. Lorry", ["Mr. Jarvis Lorry"], "yes")
        self.assertEqual((status, reply), (200, {"character": "k1", "again": 0}))
        stored = cast.read(self.book_dir)
        self.assertEqual(cast.character(stored, "k1")["aliases"], ["Mr. Lorry", "Mr. Jarvis Lorry"])
        self.assertEqual(self.asked(), [("Mr. Lorry", ["the elderly gentleman"]), ("Miss Manette", ["the daughter"])])
        self.assertEqual(self.view()["groups"][0]["character"], "k1")

    def test_yes_on_a_label_assigns_its_lines_and_does_not_add_the_label_as_a_name(self):
        self.grouped()
        status, reply = self.answer("Miss Manette", ["the daughter"], "yes")
        self.assertEqual((status, reply), (200, {"character": "k1", "again": 0}))
        stored = cast.read(self.book_dir)
        self.assertEqual(cast.character(stored, "k1")["aliases"], ["Miss Manette"])
        chapter = narration.load_book(self.book_dir)["chapters"][1]
        lines = {line["id"]: line for line in parts.Resolver(self.book_dir, {"narrator_hash": None}).lines(chapter)}
        self.assertEqual((lines["c001.p005.q1"]["state"], lines["c001.p005.q1"]["character"]), ("assigned", "k1"))
        self.assertEqual(self.asked(), [("Mr. Lorry", ["Mr. Jarvis Lorry", "the elderly gentleman"])])
        rows = {row["name"]: row for row in self.view()["cast"]}
        self.assertEqual((rows["Miss Manette"]["lines"], rows["the daughter"]["lines"]), (4, 0))

    def test_yes_to_all_answers_a_whole_group(self):
        self.grouped()
        status, _ = self.answer("Mr. Lorry", ["Mr. Jarvis Lorry", "the elderly gentleman"], "yes")
        self.assertEqual(status, 200)
        self.assertEqual(self.asked(), [("Miss Manette", ["the daughter"])])
        self.assertEqual({r["name"]: r["lines"] for r in self.view()["cast"] if r["id"]}, {"Mr. Lorry": 5})

    def test_no_on_a_proper_name_or_a_label_is_kept_and_that_pair_is_not_proposed_again(self):
        self.grouped()
        self.assertEqual(self.answer("Mr. Lorry", ["Mr. Jarvis Lorry"], "no"), (200, {"again": 0}))
        self.assertEqual(self.answer("Miss Manette", ["the daughter"], "no"), (200, {"again": 0}))
        stored = cast.read(self.book_dir)
        self.assertEqual(stored["refused"], [["mr. lorry", "mr. jarvis lorry"], ["miss manette", "the daughter"]])
        self.assertEqual(stored["characters"], [])
        self.assertEqual(self.asked(), [("Mr. Lorry", ["the elderly gentleman"])])
        self.assertIn("Mr. Jarvis Lorry", [row["name"] for row in self.view()["cast"]])

    def test_a_refused_pair_stays_away_after_a_new_grouping(self):
        self.grouped()
        self.answer("Mr. Lorry", ["Mr. Jarvis Lorry"], "no")
        self.answer("Mr. Lorry", ["the elderly gentleman"], "yes")
        self.run_stage(again=True)  # nothing to do: the file is current
        os.remove(grouping.path(self.book_dir))
        self.run_stage(responder([LORRY, MANETTE]))
        self.assertEqual(len(self.group_prompts()), 1)
        self.assertEqual(self.asked(), [("Miss Manette", ["the daughter"])])

    def test_a_refusal_holds_for_every_name_of_the_main_names_character(self):
        self.grouped()
        self.answer("Mr. Lorry", ["the elderly gentleman"], "no")
        cast.add_character(self.book_dir, "Jarvis", ["Jarvis", "Mr. Lorry"])
        self.assertEqual(self.asked(), [("Jarvis", ["Mr. Jarvis Lorry"]), ("Miss Manette", ["the daughter"])])

    def test_a_label_with_lines_in_two_chapters_is_never_proposed(self):
        self.grouped([["Defarge", "the stranger"], ["Mr. Lorry", "the stranger", "Mr. Jarvis Lorry"]])
        self.assertNotIn("the stranger", asked_names(self.group_prompts()[0]))
        atomic.write_json(grouping.path(self.book_dir), dict(self.groups(), groups=[["Defarge", "the stranger"]]))
        self.assertEqual(self.asked(), [])

    def test_two_existing_characters_are_never_proposed_as_one(self):
        self.grouped([["Mr. Lorry", "Miss Manette", "the daughter"]])
        cast.add_character(self.book_dir, "Mr. Lorry")
        self.assertEqual(self.asked(), [("Mr. Lorry", ["Miss Manette", "the daughter"])])
        cast.add_character(self.book_dir, "Miss Manette")
        self.assertEqual(self.asked(), [])

    def test_a_removed_name_is_never_proposed(self):
        self.grouped()
        cast.remove(self.book_dir, name="Mr. Jarvis Lorry")
        cast.remove(self.book_dir, name="Miss Manette")
        self.assertEqual(self.asked(), [("Mr. Lorry", ["the elderly gentleman"])])

    def test_a_group_with_neither_a_character_nor_a_proper_name_is_not_shown(self):
        self.grouped([["the elderly gentleman", "the daughter"]])
        self.assertEqual(self.asked(), [])

    def test_a_name_not_proposed_in_the_group_and_a_bad_answer_are_refused(self):
        self.grouped()
        self.assertEqual(self.answer("Mr. Lorry", ["the daughter"], "yes")[0], 404)
        self.assertEqual(self.answer("Defarge", ["the daughter"], "no")[0], 404)
        self.assertEqual(self.answer("Mr. Lorry", ["Mr. Jarvis Lorry"], "maybe")[0], 400)
        self.assertEqual(self.answer("Mr. Lorry", [], "yes")[0], 400)
        self.assertEqual(cast.read(self.book_dir)["characters"], [])

    def test_a_cast_without_refusals_and_one_with_them_are_both_valid(self):
        self.grouped()
        self.assertNotIn("refused", cast.read(self.book_dir))
        self.answer("Mr. Lorry", ["Mr. Jarvis Lorry"], "no")
        self.assertEqual(cast.read(self.book_dir)["version"], cast.VERSION)
        with open(cast.path(self.book_dir), encoding="utf-8") as f:
            broken = dict(json.load(f), refused=[["only one"]])
        atomic.write_json(cast.path(self.book_dir), broken)
        with self.assertRaises(cast.CastError):
            cast.read(self.book_dir)

    def test_make_voices_makes_characters_of_names_but_not_of_labels_or_names_waiting_for_an_answer(self):
        self.grouped()
        status, reply = self.call("POST", "/api/speakers/grouped/voices", {
            "characters": [], "names": ["Mr. Lorry", "Mr. Jarvis Lorry", "the stranger", "the daughter", "Defarge"]})
        self.assertEqual(status, 201, reply)
        stored = cast.read(self.book_dir)
        self.assertEqual([c["name"] for c in stored["characters"]], ["Mr. Lorry", "Defarge"])
        self.assertEqual([c["id"] for c in reply["job"]["characters"]], ["k1", "k2"])
        self.assertEqual(self.call("POST", "/api/speakers/grouped/voices", {"names": "Defarge"})[0], 400)


class GroupAgain(Case):
    def test_yes_answers_with_the_number_of_parts_to_be_generated_again(self):
        self.cast_lorry()
        self.narrate()
        atomic.write_json(grouping.path(self.book_dir), {
            "format": grouping.FORMAT, "version": grouping.VERSION, "names_sha": "s", "groups": [
                ["Mr. Lorry", "the strong woman"]]})
        self.assertEqual(self.view()["groups"][0]["names"][0]["name"], "the strong woman")
        status, reply = self.post("group", main="Mr. Lorry", names=["the strong woman"], answer="yes")
        self.assertEqual(status, 200, reply)
        self.assertEqual(reply["character"], "k1")
        self.assertGreater(reply["again"], 0)


if __name__ == "__main__":
    unittest.main()
