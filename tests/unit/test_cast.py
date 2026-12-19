import json
import os
import tempfile
import unittest
from unittest import mock

from booknar import atomic, book, cast, design, home, library, narration, narrator, parts

# Real paragraphs of A Tale of Two Cities, chapter c004, by paragraph number; the others are filler.
REAL = {
    1: ["The Preparation"],
    16: ["“Yes.", "We are quite a French House, as well as an English one.”"],
    21: ["“But I would hold a pretty wager, sir, that a House like Tellson and Company was flourishing, "
         "a matter of fifty, not to speak of fifteen years ago?”"],
    22: ["“You might treble that, and say a hundred and fifty, yet not be far from the truth.”"],
    28: ["He set down his glass untouched.", "“This is Mam’selle!” said he."],
    98: ["“No thanks to you in brown, if she does.", "My darling pretty!”"],
    99: ["“I hope,” said Mr. Lorry, after another pause of feeble sympathy and humility, "
         "“that you accompany Miss Manette to France?”"],
    100: ["“A likely thing, too!” replied the strong woman.",
          "“If it was ever intended that I should go across salt water, do you suppose Providence would have "
          "cast my lot in an island?”"],
}
LORRY_LINE = "c004.p099.s001"
DONE = 101 + 4  # the sentences of c004


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def wav(root, name):
    path = os.path.join(root, name)
    write(path, b"RIFF\x04\x00\x00\x00WAVE" + name.encode("utf-8"))
    return path


def make_book(root, changed=None):
    """A book whose chapter c004 has the real paragraphs of `REAL`, a narrator, and every sentence of
    c004 done in that narrator. `changed` replaces paragraphs by number. Returns the book folder and
    `narrator.json`'s object."""
    book_dir = os.path.join(root, "books", "tale")
    chapters = [{"index": n, "title": f"Chapter {n}", "paragraphs": [[f"Chapter {n} has words."]]} for n in range(4)]
    chapters.append({"index": 4, "title": "CHAPTER IV.",
                     "paragraphs": [{**REAL, **(changed or {})}.get(n, [f"Filler paragraph {n} of the chapter."])
                                    for n in range(1, 102)]})
    b = book.from_chapters_json({"frontMatter": False, "chapters": chapters}, title="A Tale of Two Cities",
                                author="Charles Dickens", source="S", source_sha256="0" * 64)
    atomic.write_json(os.path.join(book_dir, book.FILE), b)
    home.ensure(book_dir)
    voice = narrator.import_voice(book_dir, wav(root, "narrator.wav"), ref_text="The narrator's words.",
                                  description="Warm.", seed=7, model="VoiceDesign")
    work = os.path.join(narration.work_dir(book_dir), "c004")
    log = narration.JsonLines(os.path.join(work, narration.DONE))
    for s in (s for p in b["chapters"][4]["paragraphs"] for s in p["sentences"]):
        write(os.path.join(work, f"{s['id']}.flac"), b"x")
        log.append({"id": s["id"], **parts.stamp(parts.of_sentence(s, voice)[0])})
    return book_dir, voice


class Cast(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.book_dir, self.voice = make_book(self.root)
        self.chapter = narration.load_book(self.book_dir)["chapters"][4]

    def give(self, character_id, name, start=None):
        return cast.give_voice(self.book_dir, character_id, wav(self.root, f"{name}.wav"), ref_text=f"{name} speaks.",
                               description=name, seed=1, model="VoiceDesign", start=start)

    def speakers(self, lines, narrators=(), chapter_sha=None):
        atomic.write_json(cast.speakers_path(self.book_dir, "c004"), {
            "format": "booknar-speakers", "version": 1, "chapter": "c004",
            "chapter_sha": chapter_sha or self.chapter["sha256"], "input_sha": "i", "backend": "fake",
            "model": "fake", "revision": "r", "quantization": None, "prompt_version": 1,
            "made_at": "2026-12-10T02:14:00Z", "lines": {q: {"speaker": n} for q, n in lines.items()},
            "narrators": [{"from": f, "name": n} for f, n in narrators]})

    def resolved(self):
        return parts.Resolver(self.book_dir, self.voice).chapter(self.chapter)

    def parts_of(self):
        """`{sentence id: [(part id, text, voice hash), ...]}` for c004."""
        return {s["id"]: [(p.id, p.text, p.voice["narrator_hash"]) for p in found]
                for s, found in self.resolved().sentences}

    def voices(self, *paragraphs):
        """The voice hash of each part of the paragraphs' sentences, in order."""
        found = self.parts_of()
        return [v for sid, ps in found.items() if sid.rsplit(".", 1)[0] in paragraphs for _, _, v in ps]

    def done(self):
        return design.done_count(self.book_dir, self.voice)

    def everyone_lorry(self):
        """A current speakers file that proposes Mr. Lorry for every quotation of c004."""
        self.speakers({f"c004.p{n:03d}.q{i}": "Mr. Lorry" for n in REAL for i in (1, 2)})

    # The store

    def test_a_character_id_is_given_from_next_id(self):
        self.assertEqual(cast.add_character(self.book_dir, "Mr. Lorry"), "k1")
        self.assertEqual(cast.add_character(self.book_dir, "Lucie Manette", ["Lucie", "Miss Manette"]), "k2")
        stored = cast.read(self.book_dir)
        self.assertEqual((stored["next_id"], stored["speakers"]), (3, False))
        self.assertEqual(stored["characters"][1], {"id": "k2", "name": "Lucie Manette",
                                                   "aliases": ["Lucie", "Miss Manette"], "voices": []})

    def test_a_name_maps_to_its_character_case_folded_with_whitespace_as_one_space(self):
        cast.add_character(self.book_dir, "Mr. Lorry", ["Mr. Lorry"])
        cast.add_name(self.book_dir, "k1", "Jarvis Lorry")
        stored = cast.read(self.book_dir)
        self.assertEqual(cast.by_name(stored, "  jarvis\n LORRY ")["id"], "k1")
        self.assertIsNone(cast.by_name(stored, "Lorry"))

    def test_a_name_another_character_has_is_refused(self):
        cast.add_character(self.book_dir, "Mr. Lorry")
        cast.add_character(self.book_dir, "Lucie Manette", ["Lucie"])
        with self.assertRaises(cast.CastError):
            cast.add_name(self.book_dir, "k2", "mr. lorry")
        with self.assertRaises(cast.CastError):
            cast.add_character(self.book_dir, "Someone", ["LUCIE"])
        self.assertEqual(cast.read(self.book_dir)["next_id"], 3)

    def test_a_voice_is_stored_by_its_hash_with_the_fields_of_narrator_json_and_shared(self):
        cast.add_character(self.book_dir, "Mr. Lorry")
        cast.add_character(self.book_dir, "Jarvis")
        first = self.give("k1", "lorry")
        second = self.give("k2", "lorry")
        self.assertEqual(first, second)
        record = cast.read_voice(self.book_dir, first)
        self.assertEqual(list(record), list(self.voice))
        self.assertEqual((record["wav"], record["narrator_hash"]), (f"{first}.wav", first))
        self.assertEqual(sorted(os.listdir(os.path.join(self.book_dir, cast.VOICES))), [f"{first}.json", f"{first}.wav"])

    def test_a_voice_from_a_paragraph_replaces_only_the_voice_from_there(self):
        cast.add_character(self.book_dir, "Mr. Lorry")
        a = self.give("k1", "a", start="c004.p050")
        b = self.give("k1", "b")
        c = self.give("k1", "c", start="c004.p050")
        self.assertEqual(cast.read(self.book_dir)["characters"][0]["voices"],
                         [{"from": None, "voice": b}, {"from": "c004.p050", "voice": c}])
        self.assertNotEqual(a, c)

    def test_turning_speakers_on_and_giving_a_voice_wait_for_the_narration_lock(self):
        cast.add_character(self.book_dir, "Mr. Lorry")
        with narration.holding(self.book_dir):
            with self.assertRaises(narration.Held):
                cast.set_speakers(self.book_dir, True)
            with self.assertRaises(narration.Held):
                self.give("k1", "lorry")
            cast.add_name(self.book_dir, "k1", "Jarvis Lorry")
            cast.assign_line(self.book_dir, "c004.p099.q1", "k1")
        self.assertEqual(cast.read(self.book_dir)["characters"][0]["voices"], [])
        self.assertFalse(cast.read(self.book_dir)["speakers"])

    def test_a_failed_cast_write_leaves_the_previous_cast_and_no_temporary_file(self):
        cast.add_character(self.book_dir, "Mr. Lorry")
        with open(cast.path(self.book_dir), "rb") as f:
            before = f.read()
        with mock.patch("os.replace", side_effect=OSError("killed")), self.assertRaises(OSError):
            cast.add_character(self.book_dir, "Lucie Manette")
        with open(cast.path(self.book_dir), "rb") as f:
            self.assertEqual(f.read(), before)
        self.assertEqual([n for n in os.listdir(self.book_dir) if n.endswith(".tmp")], [])

    def test_an_assignment_names_a_real_quotation_and_character(self):
        cast.add_character(self.book_dir, "Mr. Lorry")
        for quotation, character in [("c004.p099.q3", "k1"), ("c004.p001.q1", "k1"), ("c004.p099.q1", "k9")]:
            with self.assertRaises(cast.CastError):
                cast.assign_line(self.book_dir, quotation, character)
        with self.assertRaises(cast.CastError):
            cast.mark_narrator(self.book_dir, "c004.p102", "k1")
        cast.assign_line(self.book_dir, "c004.p099.q1", "narrator", wallclock=lambda: 0)
        self.assertEqual(cast.read_assigned(self.book_dir)["c004.p099.q1"], {
            "id": "c004.p099.q1", "paragraph_sha": self.chapter["paragraphs"][98]["sha256"],
            "character": "narrator", "at": "1970-01-01T00:00:00Z"})

    # Resolving parts

    def test_a_book_without_a_cast_resolves_as_before_speakers(self):
        self.everyone_lorry()
        self.assertEqual(self.resolved(), parts.Resolved(True, parts.expected(self.chapter, self.voice)))

    def test_a_book_with_speakers_off_resolves_as_before_and_reads_no_speakers_file(self):
        cast.add_character(self.book_dir, "Mr. Lorry")
        self.give("k1", "lorry")
        self.everyone_lorry()
        with mock.patch.object(cast, "read_speakers", side_effect=AssertionError("read")), \
                mock.patch.object(cast, "read_assigned", side_effect=AssertionError("read")):
            self.assertEqual(self.resolved(), parts.Resolved(True, parts.expected(self.chapter, self.voice)))
            self.assertEqual(self.done(), DONE)

    def test_a_chapter_without_a_current_speakers_file_resolves_as_off_and_is_not_ready(self):
        cast.add_character(self.book_dir, "Mr. Lorry")
        self.give("k1", "lorry")
        cast.set_speakers(self.book_dir, True)
        expected = parts.Resolved(False, parts.expected(self.chapter, self.voice))
        self.assertEqual(self.resolved(), expected)
        self.speakers({"c004.p099.q1": "Mr. Lorry"}, chapter_sha="0" * 64)
        self.assertEqual(self.resolved(), expected)
        self.assertEqual({line["state"] for line in parts.Resolver(self.book_dir, self.voice).lines(self.chapter)},
                         {"pending"})

    def test_turning_speakers_on_with_no_voices_keeps_every_part_and_done_count(self):
        before = self.done()
        cast.add_character(self.book_dir, "Mr. Lorry")
        cast.set_speakers(self.book_dir, True)
        self.everyone_lorry()
        resolved = self.resolved()
        self.assertTrue(resolved.ready)
        self.assertEqual([(s, [p._replace(speaker=None) for p in ps]) for s, ps in resolved.sentences],
                         parts.expected(self.chapter, self.voice))
        self.assertEqual({p.speaker for _, ps in resolved.sentences for p in ps}, {None, "Mr. Lorry"})
        self.assertEqual((before, self.done()), (DONE, DONE))

    def test_the_lorry_sentence_is_one_part_until_lorry_has_a_voice_then_three(self):
        cast.add_character(self.book_dir, "Mr. Lorry")
        cast.set_speakers(self.book_dir, True)
        self.speakers({"c004.p099.q1": "Mr. Lorry", "c004.p099.q2": "mr.  lorry"})
        sentence = self.chapter["paragraphs"][98]["sentences"][0]
        narrated = self.voice["narrator_hash"]
        self.assertEqual(self.parts_of()[LORRY_LINE], [(LORRY_LINE, sentence["text"], narrated)])
        lorry = self.give("k1", "lorry")
        found = self.parts_of()
        self.assertEqual(found[LORRY_LINE], [
            (f"{LORRY_LINE}.part1", "“I hope,”", lorry),
            (f"{LORRY_LINE}.part2", " said Mr. Lorry, after another pause of feeble sympathy and humility, ", narrated),
            (f"{LORRY_LINE}.part3", "“that you accompany Miss Manette to France?”", lorry)])
        part = {s["id"]: ps for s, ps in self.resolved().sentences}[LORRY_LINE][0]
        self.assertEqual(part.text_sha, book.sha256_text("“I hope,”"))
        others = {s["id"]: ps for s, ps in parts.expected(self.chapter, self.voice) if s["id"] != LORRY_LINE}
        self.assertEqual({s["id"]: ps for s, ps in self.resolved().sentences if s["id"] != LORRY_LINE}, others)
        self.assertEqual(self.done(), DONE - 1)

    def test_a_parts_speaker_is_the_one_its_spans_share_and_a_narrator_line_takes_the_narrations(self):
        cast.add_character(self.book_dir, "Mr. Lorry")
        cast.add_character(self.book_dir, "Miss Pross")
        cast.set_speakers(self.book_dir, True)
        self.speakers({"c004.p099.q1": "Mr. Lorry", "c004.p099.q2": "Mr. Lorry"})

        def lorry_line():
            found = {s["id"]: ps for s, ps in self.resolved().sentences}[LORRY_LINE]
            return [(p.id, p.voice["narrator_hash"], p.speaker) for p in found]

        narrated = self.voice["narrator_hash"]
        self.assertEqual(lorry_line(), [(LORRY_LINE, narrated, None)])
        lorry, pross = self.give("k1", "lorry"), self.give("k2", "pross")
        cast.mark_narrator(self.book_dir, "c004.p099", "k2")
        cast.assign_line(self.book_dir, "c004.p099.q1", cast.NARRATOR)
        self.assertEqual(lorry_line(), [(f"{LORRY_LINE}.part1", pross, "Miss Pross"),
                                        (f"{LORRY_LINE}.part2", lorry, "Mr. Lorry")])

    def test_a_sentence_all_in_one_characters_voice_keeps_its_id_and_text(self):
        cast.add_character(self.book_dir, "Mr. Lorry")
        lorry = self.give("k1", "lorry")
        cast.set_speakers(self.book_dir, True)
        self.speakers({"c004.p022.q1": "Mr. Lorry"})
        text = REAL[22][0]
        self.assertEqual(self.parts_of()["c004.p022.s001"], [("c004.p022.s001", text, lorry)])

    def test_an_assignment_wins_over_the_model_and_over_a_new_speakers_file(self):
        cast.add_character(self.book_dir, "Mr. Lorry")
        cast.add_character(self.book_dir, "Miss Pross", ["the strong woman"])
        lorry, pross = self.give("k1", "lorry"), self.give("k2", "pross")
        cast.set_speakers(self.book_dir, True)
        self.speakers({"c004.p099.q1": "Mr. Lorry", "c004.p099.q2": "Mr. Lorry"})
        cast.assign_line(self.book_dir, "c004.p099.q2", "k2")
        self.assertEqual([v for _, _, v in self.parts_of()[LORRY_LINE]], [lorry, self.voice["narrator_hash"], pross])
        self.speakers({"c004.p099.q1": "Mr. Lorry", "c004.p099.q2": "Lucie"})
        self.assertEqual([v for _, _, v in self.parts_of()[LORRY_LINE]], [lorry, self.voice["narrator_hash"], pross])
        states = {line["id"]: line for line in parts.Resolver(self.book_dir, self.voice).lines(self.chapter)}
        self.assertEqual(states["c004.p099.q2"], {"id": "c004.p099.q2", "state": "assigned", "character": "k2"})
        self.assertEqual(states["c004.p099.q1"], {"id": "c004.p099.q1", "state": "proposed", "name": "Mr. Lorry",
                                                  "character": "k1"})

    def test_an_assignment_made_on_other_text_is_ignored_without_falling_back_to_an_earlier_one(self):
        cast.add_character(self.book_dir, "Mr. Lorry")
        cast.add_character(self.book_dir, "Miss Pross")
        lorry, _ = self.give("k1", "lorry"), self.give("k2", "pross")
        cast.set_speakers(self.book_dir, True)
        self.speakers({"c004.p099.q1": "Mr. Lorry", "c004.p099.q2": "Mr. Lorry"})
        cast.assign_line(self.book_dir, "c004.p099.q2", "k2")
        narration.JsonLines(cast.assigned_path(self.book_dir)).append(
            {"id": "c004.p099.q2", "paragraph_sha": "0" * 64, "character": "k2", "at": "x"})
        self.assertEqual([v for _, _, v in self.parts_of()[LORRY_LINE]], [lorry, self.voice["narrator_hash"], lorry])

    def test_a_second_voice_from_a_paragraph_changes_only_parts_at_or_after_it(self):
        cast.add_character(self.book_dir, "Mr. Lorry")
        first = self.give("k1", "lorry")
        cast.set_speakers(self.book_dir, True)
        self.speakers({"c004.p016.q1": "Mr. Lorry", "c004.p099.q1": "Mr. Lorry", "c004.p099.q2": "Mr. Lorry"})
        before = self.parts_of()
        second = self.give("k1", "older lorry", start="c004.p099")
        after = self.parts_of()
        self.assertEqual(self.voices("c004.p016"), [first, first])
        self.assertEqual(self.voices("c004.p099"), [second, self.voice["narrator_hash"], second])
        self.assertEqual({k: v for k, v in after.items() if k < "c004.p099"},
                         {k: v for k, v in before.items() if k < "c004.p099"})

    def test_a_narrator_mark_changes_the_narration_voice_from_its_paragraph_to_the_next_mark(self):
        cast.add_character(self.book_dir, "Mr. Lorry")
        lorry = self.give("k1", "lorry")
        cast.set_speakers(self.book_dir, True)
        self.speakers({}, narrators=[("c004.p001", None), ("c004.p040", "Mr. Lorry")])
        cast.mark_narrator(self.book_dir, "c004.p025", "k1")
        cast.mark_narrator(self.book_dir, "c004.p030", "narrator")
        narrated = self.voice["narrator_hash"]
        self.assertEqual(self.voices("c004.p024"), [narrated])
        self.assertEqual(self.voices("c004.p025", "c004.p029"), [lorry] * 2)
        self.assertEqual(self.voices("c004.p030", "c004.p040", "c004.p101"), [narrated] * 3)
        self.assertEqual(self.voices("c004.p028"), [lorry, lorry])

    def test_the_speaker_stages_narrator_stretch_sets_the_narration_voice(self):
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        self.root = other.name
        self.book_dir, self.voice = make_book(self.root, {40: ["I remember the chapter."]})
        self.chapter = narration.load_book(self.book_dir)["chapters"][4]
        cast.add_character(self.book_dir, "Mr. Lorry")
        lorry = self.give("k1", "lorry")
        cast.set_speakers(self.book_dir, True)
        self.speakers({}, narrators=[("c004.p001", None), ("c004.p040", "Mr. Lorry"), ("c004.p060", "Nobody")])
        narrated = self.voice["narrator_hash"]
        self.assertEqual(self.voices("c004.p039", "c004.p040", "c004.p059", "c004.p060"),
                         [narrated, lorry, lorry, narrated])

    def test_an_unattributed_quotation_is_read_in_the_narration_voice_and_listed(self):
        cast.add_character(self.book_dir, "Mr. Lorry")
        lorry = self.give("k1", "lorry")
        cast.set_speakers(self.book_dir, True)
        self.speakers({"c004.p021.q1": None, "c004.p022.q1": "the waiter"})
        self.assertEqual(self.voices("c004.p021", "c004.p022"), [self.voice["narrator_hash"]] * 2)
        cast.mark_narrator(self.book_dir, "c004.p021", "k1")
        self.assertEqual(self.voices("c004.p021", "c004.p022"), [lorry] * 2)
        states = {line["id"]: line for line in parts.Resolver(self.book_dir, self.voice).lines(self.chapter)}
        self.assertEqual(states["c004.p021.q1"], {"id": "c004.p021.q1", "state": "unattributed"})
        self.assertEqual(states["c004.p022.q1"], {"id": "c004.p022.q1", "state": "proposed", "name": "the waiter",
                                                  "character": None})
        self.assertEqual(states["c004.p016.q1"], {"id": "c004.p016.q1", "state": "unattributed"})

    def test_the_library_counts_again_when_a_speakers_file_changes(self):
        cast.add_character(self.book_dir, "Mr. Lorry")
        self.give("k1", "lorry")
        cast.set_speakers(self.book_dir, True)
        shelf = library.Library(os.path.dirname(self.book_dir))
        queue = {"running": False, "active": None, "jobs": []}
        self.assertEqual(shelf.view(queue)["books"][0]["sentences"]["done"], DONE)
        self.speakers({"c004.p099.q1": "Mr. Lorry"})
        self.assertEqual(shelf.view(queue)["books"][0]["sentences"]["done"], DONE - 1)
        cast.assign_line(self.book_dir, "c004.p099.q1", "narrator")
        self.assertEqual(shelf.view(queue)["books"][0]["sentences"]["done"], DONE)


# Real paragraphs of The Count of Monte Cristo; the long ones are cut short.
STORY = [
    ["“ ‘Yes,’ replied Teresa with astonishment; ‘but I was mad to utter such a wish.’"],
    ["“ ‘And I replied, “Very well, you shall have it.” ’"],
    ["“ ‘Yes,’ replied the young girl, ", "‘but of course your reply was only to please me.’"],
]
PRESIDENT = [
    ["“ ‘The undersigned Louis-Jacques Beaurepaire, lieutenant-colonel of artillery,"],
    ["“ ‘A note was in consequence addressed to General de Quesnel.",
     "“What must be done then?” asked the general.\ufeff—“I have my carriage here,” said the president."],
]


class OneChapter(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name

    def make(self, paragraphs, proposed, narrators=(), names=("Pastrini", "Vampa")):
        """A book of one chapter, c000, with speakers on, a character with a voice for each of `names`
        (k1, k2, ...), and `proposed` and `narrators` as the speaker stage's answer."""
        self.book_dir = os.path.join(self.root, "books", "story")
        b = book.from_chapters_json(
            {"frontMatter": False, "chapters": [{"index": 0, "title": "One", "paragraphs": paragraphs}]},
            title="T", author="A", source="S", source_sha256="0" * 64)
        atomic.write_json(os.path.join(self.book_dir, book.FILE), b)
        home.ensure(self.book_dir)
        self.voice = narrator.import_voice(self.book_dir, wav(self.root, "narrator.wav"), ref_text="Words.",
                                           description="Warm.", seed=7, model="VoiceDesign")
        self.voices = {}
        for name in names:
            character = cast.add_character(self.book_dir, name)
            self.voices[name] = cast.give_voice(self.book_dir, character, wav(self.root, f"{name}.wav"),
                                                ref_text=f"{name} speaks.", description=name, seed=1,
                                                model="VoiceDesign")
        cast.set_speakers(self.book_dir, True)
        self.chapter = narration.load_book(self.book_dir)["chapters"][0]
        atomic.write_json(cast.speakers_path(self.book_dir, "c000"), {
            "format": "booknar-speakers", "version": 1, "chapter": "c000", "chapter_sha": self.chapter["sha256"],
            "input_sha": "i", "lines": {q: {"speaker": n} for q, n in proposed.items()},
            "narrators": [{"from": f, "name": n} for f, n in narrators]})

    def parts_of(self):
        """`[(voice hash, speaker), ...]` for the parts of each paragraph."""
        found = {}
        for s, ps in parts.Resolver(self.book_dir, self.voice).chapter(self.chapter).sentences:
            found.setdefault(s["id"].rsplit(".", 1)[0], []).extend((p.voice["narrator_hash"], p.speaker) for p in ps)
        return list(found.values())

    def read_by(self, name):
        return self.voices[name], name


class ContinuedQuotations(OneChapter):
    def test_a_continued_quotation_is_read_as_the_proposal_for_its_head(self):
        self.make(STORY, {"c000.p001.q1": "Pastrini", "c000.p002.q2": "Vampa", "c000.p003.q1": "Vampa"})
        pastrini = self.read_by("Pastrini")
        self.assertEqual(self.parts_of(), [[pastrini], [pastrini], [pastrini] * 2])

    def test_an_assigned_head_changes_the_voice_of_the_whole_chain(self):
        self.make(STORY, {"c000.p001.q1": "Pastrini"})
        cast.assign_line(self.book_dir, "c000.p001.q1", "k2")
        vampa = self.read_by("Vampa")
        self.assertEqual(self.parts_of(), [[vampa], [vampa], [vampa] * 2])

    def test_an_assigned_continuation_changes_its_voice_and_the_voice_of_those_after_it(self):
        self.make(STORY, {"c000.p001.q1": "Pastrini"})
        cast.assign_line(self.book_dir, "c000.p002.q2", "k2")
        pastrini, vampa = self.read_by("Pastrini"), self.read_by("Vampa")
        self.assertEqual(self.parts_of(), [[pastrini], [pastrini, vampa], [vampa] * 2])

    def test_narration_inside_a_carried_region_is_read_in_the_chains_voice(self):
        self.make(PRESIDENT, {"c000.p001.q1": "Pastrini", "c000.p002.q2": "Vampa"})
        pastrini = self.read_by("Pastrini")
        self.assertEqual(self.parts_of(), [[pastrini], [pastrini] * 2])

    def test_a_continuation_is_listed_with_the_quotation_whose_speaker_it_takes(self):
        self.make(STORY, {"c000.p001.q1": "Pastrini", "c000.p002.q1": "Vampa"})
        cast.assign_line(self.book_dir, "c000.p002.q2", "k2")
        lines = parts.Resolver(self.book_dir, self.voice).lines(self.chapter)
        self.assertEqual(lines[1:], [
            {"id": "c000.p002.q1", "state": "continues", "of": "c000.p001.q1"},
            {"id": "c000.p002.q2", "state": "assigned", "character": "k2"},
            {"id": "c000.p003.q1", "state": "continues", "of": "c000.p002.q2"}])


# Real paragraphs c033.p222 to p227 of The Count of Monte Cristo, which is told in the third person.
FRANZ = [
    ["Franz d’Épinay started with surprise."],
    ["“Sinbad the Sailor?” he said."],
    ["“Yes,” replied the narrator; “that was the name which the traveller gave to Vampa as his own.”"],
    ["“Well, and what may you have to say against this name?” inquired Albert; “it is a very pretty name, and "
     "the adventures of the gentleman of that name amused me very much in my youth, I must confess.”"],
    ["Franz said no more.", "The name of Sinbad the Sailor, as may well be supposed, awakened in him a world of "
     "recollections, as had the name of the Count of Monte Cristo on the previous evening."],
    ["“Proceed!” said he to the host."],
]


class NarratorStretches(OneChapter):
    def readers(self):
        """The set of `(voice hash, speaker)` of each paragraph's parts."""
        return [set(found) for found in self.parts_of()]

    def narrated(self):
        return {(self.voice["narrator_hash"], None)}

    def by(self, name):
        return {self.read_by(name)}

    def test_a_stretch_naming_a_character_over_third_person_narration_is_read_by_the_books_narrator(self):
        self.make(FRANZ, {}, narrators=[("c000.p001", "Franz d’Épinay")], names=("Franz d’Épinay",))
        self.assertEqual(self.readers(), [self.narrated()] * 6)

    def test_a_stretch_over_first_person_narration_keeps_its_characters_voice(self):
        for word in ("I", "I’m", "me", "My", "mine", "myself"):
            with self.subTest(word):
                self.setUp()
                self.make([["He left."], [f"So {word} went."]], {}, narrators=[("c000.p001", "Vampa")])
                self.assertEqual(self.readers(), [self.by("Vampa")] * 2)

    def test_each_stretch_is_judged_by_its_own_paragraphs(self):
        self.make([["I was there."], ["He left."], ["He went on."], ["It was my house."]], {},
                  narrators=[("c000.p001", "Pastrini"), ("c000.p002", "Vampa"), ("c000.p004", "Vampa")])
        self.assertEqual(self.readers(), [self.by("Pastrini"), self.narrated(), self.narrated(), self.by("Vampa")])

    def test_a_first_person_word_inside_a_quotation_does_not_count(self):
        self.make([["“I must go to my house,” said the stranger."]], {}, narrators=[("c000.p001", "Vampa")])
        self.assertEqual(self.readers(), [self.narrated()])

    def test_a_narrator_mark_over_third_person_narration_keeps_its_characters_voice(self):
        self.make(FRANZ, {}, names=("Franz d’Épinay",))
        cast.mark_narrator(self.book_dir, "c000.p001", "k1")
        self.assertEqual({voice for found in self.parts_of() for voice, _ in found}, {self.voices["Franz d’Épinay"]})


# Real paragraphs c033.p115 and p221 of The Count of Monte Cristo, FRANZ, and p228 and p229: Pastrini's story,
# the frame scene that stops it, and its resumption. The long ones are cut short.
VAMPA = [
    ["“He was a shepherd-boy attached to the farm of the Count of San-Felice,"],
    ["“ ‘I,’ said the traveller, ‘am called Sinbad the Sailor.’ ”"],
    *FRANZ,
    ["“Vampa put the two sequins haughtily into his pocket, and slowly returned by the way he had come."],
    ["“The cry proceeded from the grotto.”"],
]
FIRST_HEAD, HEAD = "c000.p001.q1", "c000.p009.q1"
VAMPA_FRAME = {"c000.p004.q1": "Franz", "c000.p005.q1": "Pastrini"}  # two asked quotations of the frame scene

# The headings and first words of two letters of Dracula's chapter 5.
LETTERS = [
    ["Letter, Lucy Westenra to Mina Murray."],
    ["“My dearest Mina,—"],
    ["“I must tell you.”"],
    ["Letter, Quincey P. Morris to Hon. Arthur Holmwood."],
    ["“My dear Art,—"],
    ["“We’ve told yarns by the camp-fire.”"],
]


class ResumedStories(OneChapter):
    def vampa(self, name="Luigi", first="Pastrini", paragraphs=VAMPA, **more):
        proposed = {FIRST_HEAD: first, **VAMPA_FRAME, HEAD: name, **more}
        self.make(paragraphs, proposed, names=("Pastrini", "Vampa"))

    def line(self, quotation_id):
        lines = parts.Resolver(self.book_dir, self.voice).lines(self.chapter)
        return next(line for line in lines if line["id"] == quotation_id)

    def test_a_resumed_story_with_neither_check_passing_takes_the_earlier_teller(self):
        self.vampa(**{"c000.p010.q1": "Luigi"})  # a proposal for a continuation is no evidence for the name
        self.assertEqual(self.line(HEAD), {"id": HEAD, "state": "proposed", "name": "Pastrini", "character": "k1",
                                           "resumes": FIRST_HEAD})
        self.assertEqual(self.line("c000.p010.q1"), {"id": "c000.p010.q1", "state": "continues", "of": HEAD})
        pastrini = self.read_by("Pastrini")
        self.assertEqual(self.parts_of()[-2:], [[pastrini], [pastrini]])

    def test_a_null_proposal_and_a_name_without_a_capitalized_word_resume(self):
        for name in (None, "the host"):
            with self.subTest(name):
                self.setUp()
                self.vampa(name)
                self.assertEqual(self.line(HEAD)["resumes"], FIRST_HEAD)

    def test_a_name_that_speaks_a_quotation_of_the_frame_scene_is_kept(self):
        self.vampa("franz")
        self.assertEqual(self.line(HEAD), {"id": HEAD, "state": "proposed", "name": "franz", "character": None})

    def signor_pastrini(self, *, listed):
        """The head is proposed as "Pastrini" and the frame lines only as "Signor Pastrini"."""
        self.vampa("Pastrini", first="Vampa", **{"c000.p005.q1": "Signor Pastrini"})
        if listed:
            cast.add_name(self.book_dir, "k1", "Signor Pastrini")

    def test_a_name_listed_with_a_frame_speakers_name_for_one_character_is_kept(self):
        self.signor_pastrini(listed=True)
        self.assertEqual(self.line(HEAD), {"id": HEAD, "state": "proposed", "name": "Pastrini", "character": "k1"})
        pastrini = self.read_by("Pastrini")
        self.assertEqual(self.parts_of()[-2:], [[pastrini], [pastrini]])

    def test_a_frame_speakers_name_that_no_character_lists_takes_the_earlier_teller(self):
        self.signor_pastrini(listed=False)
        self.assertEqual(self.line(HEAD), {"id": HEAD, "state": "proposed", "name": "Vampa", "character": "k2",
                                           "resumes": FIRST_HEAD})
        vampa = self.read_by("Vampa")
        self.assertEqual(self.parts_of()[-2:], [[vampa], [vampa]])

    def test_without_a_cast_another_form_of_a_frame_speakers_name_takes_the_earlier_teller(self):
        self.signor_pastrini(listed=False)
        os.remove(cast.path(self.book_dir))
        self.assertEqual(self.line(HEAD), {"id": HEAD, "state": "proposed", "name": "Vampa", "character": None,
                                           "resumes": FIRST_HEAD})
        narrator_part = (self.voice["narrator_hash"], None)
        self.assertEqual({part for found in self.parts_of() for part in found}, {narrator_part})

    def test_a_name_in_the_paragraph_before_is_kept(self):
        self.make(LETTERS, {"c000.p002.q1": "Lucy Westenra", "c000.p005.q1": "Quincey P. Morris"},
                  names=("Lucy Westenra", "Quincey P. Morris"))
        self.assertNotIn("resumes", self.line("c000.p005.q1"))
        quincey = self.read_by("Quincey P. Morris")
        self.assertEqual(self.parts_of()[-2:], [[quincey], [quincey]])

    def test_a_name_that_the_letters_heading_lacks_takes_the_earlier_writer(self):
        self.make(LETTERS, {"c000.p002.q1": "Lucy Westenra", "c000.p005.q1": "Seward"}, names=("Lucy Westenra",))
        self.assertEqual(self.line("c000.p005.q1")["resumes"], "c000.p002.q1")
        self.assertEqual(self.line("c000.p005.q1")["name"], "Lucy Westenra")

    def test_a_head_with_narration_in_its_paragraph_keeps_its_name(self):
        self.vampa(paragraphs=[*VAMPA[:-2], ["“Vampa,” said he, “put the two sequins into his pocket."], VAMPA[-1]])
        self.assertEqual(self.line(HEAD), {"id": HEAD, "state": "proposed", "name": "Luigi", "character": None})

    def test_the_first_story_of_a_chapter_keeps_its_name(self):
        self.vampa(first="Luigi")
        self.assertEqual(self.line(FIRST_HEAD), {"id": FIRST_HEAD, "state": "proposed", "name": "Luigi",
                                                 "character": None})

    def test_an_assignment_on_a_resuming_head_wins(self):
        self.vampa()
        cast.assign_line(self.book_dir, HEAD, "k2")
        self.assertEqual(self.line(HEAD), {"id": HEAD, "state": "assigned", "character": "k2"})
        vampa = self.read_by("Vampa")
        self.assertEqual(self.parts_of()[-2:], [[vampa], [vampa]])

    def test_later_stories_and_continuations_follow_an_assignment_on_a_resuming_head(self):
        again = [["“Proceed!” said he."], ["“The bandits shouted with laughter."], ["“It is done.”"]]
        self.vampa(paragraphs=[*VAMPA, *again], **{"c000.p012.q1": "the narrator"})
        cast.assign_line(self.book_dir, HEAD, "k2")
        self.assertEqual(self.line("c000.p012.q1"), {"id": "c000.p012.q1", "state": "proposed", "name": "Vampa",
                                                     "character": "k2", "resumes": HEAD})
        vampa, found = self.read_by("Vampa"), self.parts_of()
        self.assertEqual(found[-5:-3] + found[-2:], [[vampa], [vampa], [vampa], [vampa]])

    def test_a_resumed_story_takes_the_speaker_assigned_to_the_earlier_head(self):
        self.vampa()
        cast.assign_line(self.book_dir, FIRST_HEAD, "k2")
        self.assertEqual(self.line(HEAD), {"id": HEAD, "state": "proposed", "name": "Vampa", "character": "k2",
                                           "resumes": FIRST_HEAD})
        vampa = self.read_by("Vampa")
        self.assertEqual(self.parts_of()[-2:], [[vampa], [vampa]])
        cast.assign_line(self.book_dir, FIRST_HEAD, "narrator")
        self.assertEqual(self.line(HEAD), {"id": HEAD, "state": "proposed", "name": None, "character": "narrator",
                                           "resumes": FIRST_HEAD})

    def test_a_story_resumed_from_an_unattributed_one_is_unattributed(self):
        self.vampa(first=None)
        self.assertEqual(self.line(HEAD), {"id": HEAD, "state": "unattributed", "resumes": FIRST_HEAD})

    def test_a_story_that_resumes_twice_takes_the_first_teller_both_times(self):
        again = [["“Proceed!” said he."], ["“The bandits shouted with laughter."], ["“It is done.”"]]
        self.vampa(paragraphs=[*VAMPA, *again], **{"c000.p012.q1": "Luigi"})
        self.assertEqual(self.line("c000.p012.q1"), {"id": "c000.p012.q1", "state": "proposed", "name": "Pastrini",
                                                     "character": "k1", "resumes": HEAD})


class NamesOfOneCharacter(OneChapter):
    """Pastrini, character k1, also goes by the other names Gemma gives him."""

    def named(self, proposed, paragraphs=VAMPA, narrators=()):
        self.make(paragraphs, proposed, narrators=narrators, names=("Pastrini", "Vampa"))
        for name in ("Signor Pastrini", "the host", "the narrator"):
            cast.add_name(self.book_dir, "k1", name)

    def line(self, quotation_id):
        lines = parts.Resolver(self.book_dir, self.voice).lines(self.chapter)
        return next(line for line in lines if line["id"] == quotation_id)

    def test_lines_proposed_under_two_names_of_one_character_take_that_characters_voice(self):
        self.named({"c000.p001.q1": "the narrator", "c000.p002.q1": "Signor Pastrini"},
                   [["“Proceed,” said one."], ["“I will,” said another."]])
        pastrini = self.read_by("Pastrini")
        self.assertEqual([found[0] for found in self.parts_of()], [pastrini, pastrini])
        self.assertEqual([self.line(q)["character"] for q in ("c000.p001.q1", "c000.p002.q1")], ["k1", "k1"])

    def test_a_resumed_story_under_another_name_of_a_frame_speaker_is_kept(self):
        self.named({FIRST_HEAD: "Vampa", "c000.p005.q1": "Pastrini", HEAD: "Signor Pastrini"})
        self.assertEqual(self.line(HEAD), {"id": HEAD, "state": "proposed", "name": "Signor Pastrini",
                                           "character": "k1"})
        pastrini = self.read_by("Pastrini")
        self.assertEqual(self.parts_of()[-2:], [[pastrini], [pastrini]])

    def test_a_resumed_story_whose_speaker_the_paragraph_before_names_otherwise_is_kept(self):
        paragraphs = [*VAMPA[:7], ["“Proceed!” said he to Pastrini."], *VAMPA[8:]]
        self.named({FIRST_HEAD: "Vampa", HEAD: "the host"}, paragraphs)
        self.assertNotIn("resumes", self.line(HEAD))
        pastrini = self.read_by("Pastrini")
        self.assertEqual(self.parts_of()[-2:], [[pastrini], [pastrini]])

    def test_a_narrator_stretch_under_another_name_is_read_in_that_characters_voice(self):
        self.named({}, [["I was there."]], narrators=[("c000.p001", "the host")])
        self.assertEqual(self.parts_of(), [[self.read_by("Pastrini")]])


if __name__ == "__main__":
    unittest.main()
