import io
import json
import os
import shutil
import tempfile
import unittest

from booknar import book, cast, design, encode, engine, listen, manifest, narration, narrator, parts
from tests.unit.test_cast import LORRY_LINE, REAL, make_book, wav
from tests.unit.test_encode import FakeFfmpeg, FlacNamedWav

RATE = 8000
NOW = 1_800_000_000.0
LORRY_PARTS = ["“I hope,”", " said Mr. Lorry, after another pause of feeble sympathy and humility, ",
               "“that you accompany Miss Manette to France?”"]
PROSS_LINE = "c004.p100.s001"


class VoicedBook(unittest.TestCase):
    """A Tale of Two Cities' chapter c004, every sentence narrated in the narrator's voice.
    `cast_lorry_and_pross` turns speakers on with Mr. Lorry and Miss Pross proposed for the
    quotations of c004.p099 and c004.p100."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.book_dir, self.voice = make_book(self.root)
        shutil.rmtree(self.work())
        self.narrate()
        self.book = narration.load_book(self.book_dir)
        self.chapter = self.book["chapters"][4]

    def work(self, *names):
        return os.path.join(narration.work_dir(self.book_dir), "c004", *names)

    def narrate(self, **kw):
        self.engine = engine.FakeEngine(sample_rate=RATE)
        self.opened = 0
        self.plans = []

        def open_engine():
            self.opened += 1
            return self.engine

        def report(kind, text, record):
            if kind == "plan":
                self.plans.append((text, record))

        kw.setdefault("elite_running", lambda: False)
        return narration.narrate(self.book_dir, numbers={4}, open_engine=open_engine, writer=FlacNamedWav(),
                                 report=report, wallclock=lambda: NOW, **kw)

    def give(self, character_id, name):
        return cast.give_voice(self.book_dir, character_id, wav(self.root, f"{name}.wav"), ref_text=f"{name} speaks.",
                               description=name, seed=1, model="VoiceDesign")

    def speakers(self, lines):
        path = cast.speakers_path(self.book_dir, "c004")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"format": "booknar-speakers", "version": 1, "chapter": "c004",
                       "chapter_sha": self.chapter["sha256"], "input_sha": "i", "backend": "fake", "model": "fake",
                       "revision": "r", "quantization": None, "prompt_version": 1, "made_at": "2026-12-10T02:14:00Z",
                       "lines": {q: {"speaker": n} for q, n in lines.items()}, "narrators": []}, f)

    def cast_lorry_and_pross(self):
        cast.add_character(self.book_dir, "Mr. Lorry")
        cast.add_character(self.book_dir, "Miss Pross", ["Miss Pross", "the strong woman"])
        self.lorry, self.pross = self.give("k1", "lorry"), self.give("k2", "pross")
        cast.set_speakers(self.book_dir, True)
        self.speakers({"c004.p099.q1": "Mr. Lorry", "c004.p099.q2": "Mr. Lorry", "c004.p100.q1": "the strong woman"})

    def done(self):
        return narration.read_done(self.work(narration.DONE))

    def index(self, sentence_id):
        ids = [s["id"] for c in self.book["chapters"] for p in c["paragraphs"] for s in p["sentences"]]
        return ids.index(sentence_id)

    def resolver(self):
        return parts.Resolver(self.book_dir, self.voice)

    def pending(self):
        (planned,) = narration.plan(self.book, [self.chapter], self.book_dir, self.resolver(), "flac")
        return [part.id for _, _, part in planned.pending]


class VoicedParts(VoicedBook):
    def test_a_split_sentence_is_narrated_as_its_parts_in_one_batch_in_their_voices(self):
        self.cast_lorry_and_pross()
        before = self.done()
        self.assertEqual(self.narrate(), 5)
        narrator_hash = self.voice["narrator_hash"]
        self.assertEqual(self.engine.calls, [(LORRY_PARTS + ["“A likely thing, too!”", " replied the strong woman."],
                                              1234 + self.index(LORRY_LINE))])
        self.assertEqual(self.engine.voices, [[self.lorry, narrator_hash, self.lorry, self.pross, narrator_hash]])
        done = self.done()
        for n, text in enumerate(LORRY_PARTS, 1):
            record = done[f"{LORRY_LINE}.part{n}"]
            self.assertEqual((record["text_sha"], record["seed"], record["batch"]),
                             (book.sha256_text(text), 1234 + self.index(LORRY_LINE), 5))
            self.assertTrue(os.path.isfile(self.work(f"{LORRY_LINE}.part{n}.flac")))
        self.assertEqual([done[f"{LORRY_LINE}.part{n}"]["narrator_sha"] for n in (1, 2, 3)],
                         [self.lorry, narrator_hash, self.lorry])
        self.assertEqual({k: v for k, v in done.items() if ".part" not in k}, before)

        records = encode.finished(self.book_dir, self.chapter, self.resolver())
        lay = encode.layout(self.chapter, records)
        at = lay["parts"].index(("clip", f"{LORRY_LINE}.part1"))
        self.assertEqual(lay["parts"][at - 1:at + 4], [("gap", round(RATE * encode.PARAGRAPH_GAP_S))]
                         + [("clip", f"{LORRY_LINE}.part{n}") for n in (1, 2, 3)]
                         + [("gap", round(RATE * encode.PARAGRAPH_GAP_S))])
        sentence = next(s for p in lay["paragraphs"] for s in p["sentences"] if s["id"] == LORRY_LINE)
        lengths = [done[f"{LORRY_LINE}.part{n}"]["samples"] for n in (1, 2, 3)]
        self.assertEqual(sentence["end"] - sentence["start"], sum(lengths))

    def sentence(self, m, sentence_id):
        (c,) = [c for c in m["chapters"] if c["id"] == "c004"]
        return next(s for p in c["paragraphs"] for s in p["sentences"] if s["id"] == sentence_id)

    def test_the_manifest_marks_each_voice_without_words_x_vector_and_gives_it_empty_words_and_model(self):
        cast.add_character(self.book_dir, "Mr. Lorry")
        cast.set_speakers(self.book_dir, True)
        self.speakers({"c004.p099.q1": "Mr. Lorry", "c004.p099.q2": "Mr. Lorry"})
        for narrator_words, lorry_words in (("", "lorry speaks."), ("The narrator's words.", "")):
            with self.subTest(narrator_words=narrator_words):
                voice = narrator.import_voice(self.book_dir, wav(self.root, f"n{len(narrator_words)}.wav"),
                                              ref_text=narrator_words, description="narrator", seed=None, model="")
                lorry = cast.give_voice(self.book_dir, "k1", wav(self.root, f"l{len(lorry_words)}.wav"),
                                        ref_text=lorry_words, description="lorry", seed=None, model="")
                m = manifest.build(self.book_dir, model="Base")
                self.assertEqual(m["version"], 2)
                self.assertEqual({k: m["narrator"][k] for k in ("reference_text", "design_model", "mode")},
                                 {"reference_text": narrator_words, "design_model": "",
                                  "mode": "icl" if narrator_words else "x_vector"})
                self.assertEqual(voice["narrator_hash"], narrator.narrator_hash(voice["wav_sha256"], narrator_words))
                self.assertEqual([(v["id"], v["reference_text"], v["design_model"], v["mode"]) for v in m["voices"]],
                                 [(lorry, lorry_words, "", "icl" if lorry_words else "x_vector")])

    def test_one_batch_gives_the_engine_voices_with_and_without_words_each_with_its_own_words(self):
        cast.add_character(self.book_dir, "Mr. Lorry")
        lorry = cast.give_voice(self.book_dir, "k1", wav(self.root, "lorry.wav"), ref_text="",
                                description="lorry.mp3 at 0:00", seed=None, model="")
        cast.set_speakers(self.book_dir, True)
        self.speakers({"c004.p099.q1": "Mr. Lorry", "c004.p099.q2": "Mr. Lorry"})
        seen = []

        class Recorded(engine.FakeEngine):
            def generate(self, texts, seed, voices):
                seen.append([(v.hash, v.ref_text) for v in voices])
                return super().generate(texts, seed, voices)

        self.engine = Recorded(sample_rate=RATE)
        narration.narrate(self.book_dir, numbers={4}, open_engine=lambda: self.engine, writer=FlacNamedWav(),
                          report=lambda *a: None, wallclock=lambda: NOW, elite_running=lambda: False)
        (batch,) = [b for b in seen if len({h for h, _ in b}) > 1]
        self.assertEqual(dict(batch), {self.voice["narrator_hash"]: "The narrator's words.", lorry: ""})

    def test_the_manifest_names_each_parts_voice_and_speaker_and_the_parts_fill_their_sentence(self):
        self.cast_lorry_and_pross()
        self.speakers({"c004.p099.q1": "Mr. Lorry", "c004.p099.q2": "Mr. Lorry",
                       "c004.p100.q1": "the strong woman", "c004.p022.q1": "Mr. Lorry"})
        self.narrate()
        lorry = [{"text": LORRY_PARTS[0], "voice": self.lorry, "speaker": "Mr. Lorry"},
                 {"text": LORRY_PARTS[1], "voice": None, "speaker": None},
                 {"text": LORRY_PARTS[2], "voice": self.lorry, "speaker": "Mr. Lorry"}]
        before = manifest.build(self.book_dir, model="Base")
        self.assertEqual(self.sentence(before, LORRY_LINE)["parts"], lorry)
        self.assertNotIn("start_s", self.sentence(before, LORRY_LINE))

        self.assertEqual([c["id"] for c, _ in encode.update(self.book_dir, ids={"c004"}, ffmpeg=FakeFfmpeg())],
                         ["c004"])
        m = manifest.build(self.book_dir, model="Base")
        self.assertEqual(m["version"], 2)
        self.assertEqual(m["voices"], [
            {"id": self.lorry, "characters": ["Mr. Lorry"], "description": "lorry",
             "reference_audio": f"voices/{self.lorry}.wav", "reference_text": "lorry speaks.",
             "design_model": "VoiceDesign", "mode": "icl"},
            {"id": self.pross, "characters": ["Miss Pross"], "description": "pross",
             "reference_audio": f"voices/{self.pross}.wav", "reference_text": "pross speaks.",
             "design_model": "VoiceDesign", "mode": "icl"}])
        s = self.sentence(m, LORRY_LINE)
        self.assertNotIn("voice", s)
        self.assertEqual([{k: v for k, v in part.items() if k not in ("start_s", "end_s")} for part in s["parts"]],
                         lorry)
        starts = [part["start_s"] for part in s["parts"]]
        ends = [part["end_s"] for part in s["parts"]]
        self.assertEqual((starts[0], ends[-1]), (s["start_s"], s["end_s"]))
        self.assertEqual(starts[1:], ends[:-1])
        self.assertTrue(all(a < b for a, b in zip(starts, ends, strict=True)))
        self.assertEqual([(p["voice"], p["speaker"]) for p in self.sentence(m, PROSS_LINE)["parts"]],
                         [(self.pross, "Miss Pross"), (None, None)])
        whole = self.sentence(m, "c004.p022.s001")
        self.assertEqual((whole["voice"], whole["speaker"]), (self.lorry, "Mr. Lorry"))
        self.assertNotIn("parts", whole)
        self.assertEqual(set(self.sentence(m, "c004.p001.s001")), {"id", "text", "words", "start_s", "end_s"})

    def test_a_run_killed_after_a_sentences_first_part_makes_only_its_other_parts_again(self):
        self.cast_lorry_and_pross()

        class KilledAfterOne(FlacNamedWav):
            written = 0

            def write(self, f, audio, sample_rate):
                if KilledAfterOne.written == 1:
                    raise KeyboardInterrupt
                KilledAfterOne.written += 1
                super().write(f, audio, sample_rate)

        with self.assertRaises(KeyboardInterrupt):
            narration.narrate(self.book_dir, numbers={4}, open_engine=lambda: engine.FakeEngine(sample_rate=RATE),
                              writer=KilledAfterOne(), elite_running=lambda: False, out=io.StringIO())
        self.assertEqual(self.pending(), [f"{LORRY_LINE}.part2", f"{LORRY_LINE}.part3",
                                          f"{PROSS_LINE}.part1", f"{PROSS_LINE}.part2"])
        self.assertEqual(self.narrate(), 4)
        self.assertEqual(self.engine.calls[0][0], LORRY_PARTS[1:] + ["“A likely thing, too!”", " replied the strong woman."])
        lines = narration.read_lines(self.work(narration.DONE))
        self.assertEqual(sum(r["id"] == f"{LORRY_LINE}.part1" for r in lines), 1)
        self.assertEqual(self.pending(), [])

    def test_the_hashed_settings_say_parts_are_joined_with_no_gap_only_when_a_sentence_is_split(self):
        unsplit = encode.finished(self.book_dir, self.chapter, self.resolver())
        self.assertNotIn("part_gap_s", encode.settings(self.chapter, unsplit))
        self.cast_lorry_and_pross()
        self.narrate()
        split = encode.finished(self.book_dir, self.chapter, self.resolver())
        self.assertIn('"part_gap_s":0,', json.dumps(encode.settings(self.chapter, split), separators=(",", ":"),
                                                     sort_keys=True))
        self.assertEqual({**encode.settings(self.chapter, split)}, {**encode.SETTINGS, "part_gap_s": 0})

    def test_changing_one_characters_voice_leaves_every_part_in_other_voices_done(self):
        self.cast_lorry_and_pross()
        self.narrate()
        self.assertEqual(self.pending(), [])
        self.give("k1", "lorry-again")
        self.assertEqual(self.pending(), [f"{LORRY_LINE}.part1", f"{LORRY_LINE}.part3"])
        self.assertEqual(self.narrate(), 2)
        self.assertEqual(self.engine.calls, [([LORRY_PARTS[0], LORRY_PARTS[2]], 1234 + self.index(LORRY_LINE))])

    def test_narrations_done_count_agrees_with_the_library_and_voice_page_with_speakers_on(self):
        self.cast_lorry_and_pross()
        with self.assertRaises(narration.EliteRunning):
            self.narrate(elite_running=lambda: ["EliteDangerous64.exe"])
        ((text, record),) = self.plans
        self.assertEqual(record["run_done"], design.done_count(self.book_dir, self.voice, front_matter=False))
        self.assertEqual((record["run_done"], record["run_total"], record["pending"]), (103, 105, 5))
        self.assertEqual(text, "103/105 sentences done; 5 to narrate, 28 words")
        self.assertEqual(self.opened, 0)

    def test_a_chapter_waiting_for_speakers_is_skipped_and_the_plan_says_so(self):
        cast.add_character(self.book_dir, "Mr. Lorry")
        cast.set_speakers(self.book_dir, True)
        os.remove(self.work(f"{LORRY_LINE}.flac"))
        self.assertEqual(self.narrate(), 0)
        ((text, record),) = self.plans
        self.assertEqual(text, "104/105 sentences done; 0 to narrate, 0 words; 1 chapter waits for speakers")
        self.assertEqual((record["pending"], record["waiting"]), (0, 1))
        self.assertEqual(self.opened, 0)
        with self.assertRaisesRegex(narration.NarrationError, "waits for its speakers"):
            narration.flag(self.book_dir, "c004.p001.s001")
        self.assertFalse(os.path.exists(self.work(narration.REDO)))

    def test_a_missing_or_altered_voice_stops_the_run_before_the_engine_opens(self):
        self.cast_lorry_and_pross()
        clip = os.path.join(self.book_dir, cast.VOICES, f"{self.pross}.wav")
        with open(clip, "ab") as f:
            f.write(b"altered")
        with self.assertRaisesRegex(narration.NarrationError, "SHA-256 does not match"):
            self.narrate()
        os.remove(clip)
        with self.assertRaisesRegex(narration.NarrationError, "give the character the voice again"):
            self.narrate()
        self.assertEqual(self.opened, 0)
        self.assertNotIn(f"{LORRY_LINE}.part1", self.done())

    def test_flagging_a_sentence_flags_each_of_its_parts_and_a_part_alone_can_be_flagged(self):
        self.cast_lorry_and_pross()
        self.narrate()
        narration.flag(self.book_dir, LORRY_LINE, wallclock=lambda: NOW)
        redo = narration.read_lines(self.work(narration.REDO))
        self.assertEqual([r["id"] for r in redo], [f"{LORRY_LINE}.part{n}" for n in (1, 2, 3)])
        self.assertEqual(listen.flagged(self.book_dir, "c004"), [LORRY_LINE])
        self.assertEqual(self.narrate(), 3)
        seed = 1234 + self.index(LORRY_LINE) + 1
        self.assertEqual(self.engine.calls, [([text], seed) for text in LORRY_PARTS])
        self.assertEqual(self.done()[f"{LORRY_LINE}.part2"]["clip"], f"{LORRY_LINE}.part2.{seed}.flac")
        self.assertTrue(os.path.isfile(self.work(f"{LORRY_LINE}.part2.{seed}.flac")))

        narration.flag(self.book_dir, f"{PROSS_LINE}.part1", wallclock=lambda: NOW)
        self.assertEqual(self.pending(), [f"{PROSS_LINE}.part1"])
        with self.assertRaisesRegex(narration.NarrationError, "no sentence"):
            narration.flag(self.book_dir, f"{PROSS_LINE}.part3")

    def test_choosing_another_narrator_counts_only_sentences_with_a_part_in_the_narrators_voice(self):
        self.cast_lorry_and_pross()
        self.speakers({"c004.p099.q1": "Mr. Lorry", "c004.p099.q2": "Mr. Lorry",
                       "c004.p100.q1": "the strong woman", "c004.p022.q1": "Mr. Lorry"})
        self.narrate()
        self.assertEqual(design.done_count(self.book_dir, self.voice), 105)
        self.assertEqual(design.regenerated_by(self.book_dir, "0" * 64), 104)


class SpeakersOff(unittest.TestCase):
    """The same book narrated, flagged and encoded twice: once with no cast, and once with a cast whose
    speakers are off."""

    def run_book(self, with_cast):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        book_dir, voice = make_book(tmp.name)
        shutil.rmtree(os.path.join(narration.work_dir(book_dir), "c004"))
        if with_cast:
            cast.add_character(book_dir, "Mr. Lorry")
            cast.give_voice(book_dir, "k1", wav(tmp.name, "lorry.wav"), ref_text="Lorry speaks.", description="d",
                            seed=1, model="VoiceDesign")
            os.makedirs(os.path.join(book_dir, cast.SPEAKERS))
            c = narration.load_book(book_dir)["chapters"][4]
            with open(cast.speakers_path(book_dir, "c004"), "w", encoding="utf-8") as f:
                json.dump({"format": "booknar-speakers", "version": 1, "chapter": "c004", "chapter_sha": c["sha256"],
                           "lines": {f"c004.p{n:03d}.q1": {"speaker": "Mr. Lorry"} for n in REAL}, "narrators": []}, f)
        fake = engine.FakeEngine(sample_rate=RATE)

        def narrate():
            narration.narrate(book_dir, numbers={4}, open_engine=lambda: fake, writer=FlacNamedWav(),
                              elite_running=lambda: False, out=io.StringIO(), wallclock=lambda: NOW)

        narrate()
        narration.flag(book_dir, LORRY_LINE, wallclock=lambda: NOW)
        narrate()
        c = narration.load_book(book_dir)["chapters"][4]
        records = encode.finished(book_dir, c, parts.Resolver(book_dir, voice))
        work = os.path.join(narration.work_dir(book_dir), "c004")
        files = {}
        for name in (narration.DONE, narration.REDO):
            with open(os.path.join(work, name), "rb") as f:
                files[name] = f.read()
        encode.update(book_dir, ids={"c004"}, ffmpeg=FakeFfmpeg())
        m = manifest.build(book_dir, model="Base")
        return fake.calls, fake.voices, files, encode.input_hash(c, records), m, voice["narrator_hash"]

    def test_a_book_with_speakers_off_narrates_flags_encodes_and_writes_its_manifest_as_one_with_no_cast(self):
        calls, voices, files, input_sha, m, narrator_hash = self.run_book(with_cast=False)
        self.assertEqual(self.run_book(with_cast=True)[:5], (calls, voices, files, input_sha, m))
        self.assertEqual(m["voices"], [])
        self.assertTrue(m["chapters"][4]["complete"])
        self.assertEqual({k for p in m["chapters"][4]["paragraphs"] for s in p["sentences"] for k in s},
                         {"id", "text", "words", "start_s", "end_s"})
        self.assertEqual({v for batch in voices for v in batch}, {narrator_hash})
        self.assertEqual(calls[-1][0], ["".join(LORRY_PARTS)])
        self.assertNotIn(b".part", files[narration.DONE])


class QwenRetry(unittest.TestCase):
    def test_a_batch_retried_one_text_at_a_time_keeps_each_texts_voice(self):
        class OutOfMemory(Exception):
            pass

        class Cuda:
            def reset_peak_memory_stats(self):
                pass

            def empty_cache(self):
                pass

        class Torch:
            OutOfMemoryError = OutOfMemory
            cuda = Cuda()

            def manual_seed(self, seed):
                pass

        calls = []

        class Model:
            def generate_voice_clone(self, text, language, voice_clone_prompt, max_new_tokens):
                calls.append((list(text), list(voice_clone_prompt)))
                if len(text) > 1:
                    raise OutOfMemory()
                return [[0.0]] * len(text), 24000

        qwen = engine.QwenEngine(Model(), Torch())
        qwen._prompts = {"a": "prompt a", "b": "prompt b"}
        voices = [engine.Voice("a", "a.wav", "A."), engine.Voice("b", "b.wav", "B.")]
        g = qwen.generate(["one", "two"], 7, voices)
        self.assertEqual(g.together, 1)
        self.assertEqual(calls, [(["one", "two"], ["prompt a", "prompt b"]), (["one"], ["prompt a"]),
                                 (["two"], ["prompt b"])])


if __name__ == "__main__":
    unittest.main()
