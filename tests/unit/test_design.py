import contextlib
import io
import json
import os
import tempfile
import unittest
import wave
from unittest import mock

from booknar import book, clips, design, design_worker, engine, guard, home, jobs, narration, narrator, supervisor
from booknar.guard import EliteRunning
from tests.unit.test_jobs import write_book

DESCRIPTION = "A warm, mature male narrator in his fifties, reading an old sea story aloud."
SNAPSHOT = r"D:\hf\hub\models--Qwen--Qwen3-TTS-12Hz-1.7B-VoiceDesign\snapshots\5ecdb67327fd37bb2e042aab12ff7391903235d3"
LINE = "The stars were bright tonight, and the long road home ran on beneath them, quiet and cold."


class Killed(BaseException):
    """Stands in for the process being killed."""


class DiesAt(engine.FakeDesigner):
    """Raises `Killed` at the start of call number `at`, counted from 1."""

    def __init__(self, at):
        super().__init__()
        self.at = at

    def design(self, line, description, language, seed):
        if len(self.calls) + 1 == self.at:
            raise Killed()
        return super().design(line, description, language, seed)


def run_design(book_dir, seeds, designer=None, elite=lambda: False, paused=None, description=DESCRIPTION,
               reports=None, character=None):
    designer = designer or engine.FakeDesigner()
    made = design.design(book_dir, open_designer=lambda: designer, description=description, ref_text=LINE,
                         language="English", seeds=seeds, model="Qwen3-TTS-12Hz-1.7B-VoiceDesign", character=character,
                         elite_running=elite, pause_requested=paused,
                         report=(lambda kind, text, record: reports.append((kind, record))) if reports is not None
                         else (lambda kind, text, record: None))
    return made, designer


def sentences(book_dir):
    b = narration.load_book(book_dir)
    return {s["id"]: s for c in b["chapters"] for p in c["paragraphs"] for s in p["sentences"]}


def mark_done(book_dir, sentence_id, narrator_sha, clip=True):
    """Records the sentence as made with `narrator_sha`, with its FLAC clip unless `clip` is false."""
    s = sentences(book_dir)[sentence_id]
    folder = os.path.join(narration.work_dir(book_dir), sentence_id.split(".")[0])
    narration.JsonLines(os.path.join(folder, narration.DONE)).append(
        {"id": sentence_id, "text_sha": s["sha256"], "narrator_sha": narrator_sha, "seed": 1234,
         "made_at": "2026-12-07T20:00:00Z"})
    if clip:
        with open(os.path.join(folder, sentence_id + ".flac"), "wb") as f:
            f.write(b"fLaC")


class Candidates(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.book_dir = os.path.join(self.tmp.name, "moby-dick")
        write_book(self.book_dir)

    def test_each_seed_becomes_a_24_khz_mono_wav_with_its_settings_in_json_beside_it(self):
        reports = []
        made, designer = run_design(self.book_dir, [4, 5, 6], reports=reports)
        self.assertEqual(made, 3)
        self.assertEqual([c[3] for c in designer.calls], [4, 5, 6])
        self.assertEqual(designer.calls[0][:3], (LINE, DESCRIPTION, "English"))
        folder = os.path.join(self.book_dir, "narrator", "candidates")
        self.assertEqual(sorted(os.listdir(folder)), ["4.json", "4.wav", "5.json", "5.wav", "6.json", "6.wav"])
        with open(os.path.join(folder, "5.json"), encoding="utf-8") as f:
            record = json.load(f)
        self.assertEqual({k: record[k] for k in ("description", "ref_text", "language", "seed", "model", "wav")},
                         {"description": DESCRIPTION, "ref_text": LINE, "language": "English", "seed": 5,
                          "model": "Qwen3-TTS-12Hz-1.7B-VoiceDesign", "wav": "5.wav"})
        self.assertEqual(record["wav_sha256"], design.sha256_file(os.path.join(folder, "5.wav")))
        with wave.open(os.path.join(folder, "5.wav"), "rb") as w:
            self.assertEqual((w.getnchannels(), w.getframerate(), w.getsampwidth()), (1, 24000, 2))
            self.assertEqual(w.getnframes(), record["samples"])
        self.assertEqual([r["seed"] for r in design.candidates(self.book_dir)], [4, 5, 6])
        self.assertEqual([(k, r["run_done"], r["run_total"]) for k, r in reports],
                         [("plan", 0, 3), ("candidate", 1, 3), ("candidate", 2, 3), ("candidate", 3, 3)])

    def test_a_run_killed_during_the_third_candidate_makes_only_that_one_when_run_again(self):
        with self.assertRaises(Killed):
            run_design(self.book_dir, [1, 2, 3], designer=DiesAt(3))
        self.assertEqual([r["seed"] for r in design.candidates(self.book_dir)], [1, 2])
        before = {s: design.sha256_file(design.wav_path(self.book_dir, s)) for s in (1, 2)}
        made, designer = run_design(self.book_dir, [1, 2, 3])
        self.assertEqual((made, [c[3] for c in designer.calls]), (1, [3]))
        self.assertEqual({s: design.sha256_file(design.wav_path(self.book_dir, s)) for s in (1, 2)}, before)
        self.assertEqual(run_design(self.book_dir, [1, 2, 3])[0], 0)

    def test_a_wav_without_its_json_is_not_a_candidate_and_is_made_again(self):
        run_design(self.book_dir, [1, 2])
        os.remove(design.json_path(self.book_dir, 2))
        self.assertEqual([r["seed"] for r in design.candidates(self.book_dir)], [1])
        made, designer = run_design(self.book_dir, [1, 2])
        self.assertEqual((made, [c[3] for c in designer.calls]), (1, [2]))

    def test_a_wav_that_no_longer_matches_its_json_is_not_a_candidate(self):
        run_design(self.book_dir, [1])
        with open(design.wav_path(self.book_dir, 1), "ab") as f:
            f.write(b"\0\0")
        self.assertEqual(design.candidates(self.book_dir), [])

    def test_a_seed_taken_by_a_candidate_with_other_settings_is_refused_and_kept(self):
        run_design(self.book_dir, [1])
        before = design.sha256_file(design.wav_path(self.book_dir, 1))
        with self.assertRaisesRegex(design.DesignError, "candidate 1 already exists"):
            run_design(self.book_dir, [1], description="A bright young narrator.")
        self.assertEqual(design.sha256_file(design.wav_path(self.book_dir, 1)), before)

    def test_a_sample_with_no_character_is_the_narrators_and_is_never_made_again_for_one(self):
        run_design(self.book_dir, [1])
        before = design.sha256_file(design.wav_path(self.book_dir, 1))
        self.assertNotIn("character", design.read(self.book_dir, 1))
        self.assertEqual(run_design(self.book_dir, [1])[0], 0)
        with self.assertRaisesRegex(design.DesignError, "candidate 1 already exists"):
            run_design(self.book_dir, [1], character="k1")
        self.assertEqual(design.sha256_file(design.wav_path(self.book_dir, 1)), before)

    def test_a_characters_sample_records_it_and_is_not_made_again(self):
        run_design(self.book_dir, [1], character="k1")
        self.assertEqual(design.read(self.book_dir, 1)["character"], "k1")
        self.assertEqual(run_design(self.book_dir, [1], character="k1")[0], 0)
        with self.assertRaisesRegex(design.DesignError, "candidate 1 already exists"):
            run_design(self.book_dir, [1])

    def test_elite_running_stops_the_run_before_the_model_loads(self):
        opened = []
        with self.assertRaises(EliteRunning):
            design.design(self.book_dir, open_designer=lambda: opened.append(1), description=DESCRIPTION,
                          ref_text=LINE, language="English", seeds=[1], model="m", elite_running=lambda: True,
                          report=lambda kind, text, record: None)
        self.assertEqual((opened, design.candidates(self.book_dir)), ([], []))

    def test_a_pause_asked_for_during_a_candidate_ends_the_run_before_the_next(self):
        designer = engine.FakeDesigner()
        with self.assertRaises(narration.Paused):
            run_design(self.book_dir, [1, 2, 3], designer=designer, paused=lambda: len(designer.calls) >= 1)
        self.assertEqual([r["seed"] for r in design.candidates(self.book_dir)], [1])

    def test_settings_outside_the_models_languages_or_the_candidate_range_are_refused(self):
        for args in ((DESCRIPTION, LINE, "Klingon", 3), (" ", LINE, "English", 3), (DESCRIPTION, "", "English", 3),
                     (DESCRIPTION, LINE, "English", 0), (DESCRIPTION, LINE, "English", 9),
                     (DESCRIPTION, "Two\nlines.", "English", 3), (DESCRIPTION, LINE, "English", True)):
            with self.subTest(args=args), self.assertRaises(design.DesignError):
                design.check(*args)
        self.assertEqual(design.check(f" {DESCRIPTION} ", f"{LINE}\n", "French", 8), (DESCRIPTION, LINE))

    def test_the_model_name_of_a_hugging_face_snapshot_is_the_repository_name(self):
        self.assertEqual(design.model_name(SNAPSHOT), engine.DESIGN_MODEL_NAME)
        self.assertEqual(design.model_name(r"C:\models\Qwen3-TTS-12Hz-1.7B-VoiceDesign"), engine.DESIGN_MODEL_NAME)


class Choose(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.book_dir = os.path.join(self.tmp.name, "moby-dick")
        write_book(self.book_dir)
        run_design(self.book_dir, [1, 2])

    def import_first(self):
        return narrator.import_voice(self.book_dir, design.wav_path(self.book_dir, 1), ref_text=LINE,
                                     description=DESCRIPTION, seed=1, model="Qwen3-TTS-12Hz-1.7B-VoiceDesign")

    def test_choosing_a_candidate_writes_narrator_json_as_voice_import_does(self):
        imported = self.import_first()
        with open(os.path.join(self.book_dir, "narrator", "narrator.json"), "rb") as f:
            by_import = f.read()
        chosen = design.choose(self.book_dir, 1)
        with open(os.path.join(self.book_dir, "narrator", "narrator.json"), "rb") as f:
            self.assertEqual(f.read(), by_import)
        self.assertEqual(chosen, imported)
        self.assertEqual(design.sha256_file(os.path.join(self.book_dir, "narrator", "narrator.wav")),
                         chosen["wav_sha256"])
        self.assertEqual(narration.load_narrator(self.book_dir)[0]["narrator_hash"], chosen["narrator_hash"])

    def test_a_narration_that_starts_between_the_new_clip_and_its_json_is_refused_as_held(self):
        self.import_first()
        refused = []
        real = narrator.atomic.write_json

        def write_json(path, obj):
            try:
                narration.narrate(self.book_dir, open_engine=lambda: engine.FakeEngine(),
                                  writer=clips.WavWriter(), elite_running=lambda: False, out=io.StringIO())
            except narration.NarrationError as e:
                refused.append(e)
            real(path, obj)

        with mock.patch.object(narrator.atomic, "write_json", write_json):
            design.choose(self.book_dir, 2)
        self.assertEqual([type(e) for e in refused], [narration.Held])
        self.assertEqual(design.current_narrator(self.book_dir)["seed"], 2)
        self.assertEqual(narration.read_done(os.path.join(narration.work_dir(self.book_dir), "c001", "done.jsonl")), {})

    def test_a_voice_cannot_be_chosen_while_the_book_is_narrated(self):
        before = self.import_first()
        with narration.holding(self.book_dir), self.assertRaises(narration.Held):
            design.choose(self.book_dir, 2)
        self.assertEqual(design.current_narrator(self.book_dir), before)

    def test_a_missing_candidate_cannot_be_chosen(self):
        with self.assertRaisesRegex(design.DesignError, "no candidate 7"):
            design.choose(self.book_dir, 7)

    def test_the_count_to_regenerate_is_the_sentences_done_with_the_current_narrator(self):
        current = self.import_first()["narrator_hash"]
        mark_done(self.book_dir, "c000.p001.s001", current)
        mark_done(self.book_dir, "c001.p001.s001", current)
        mark_done(self.book_dir, "c001.p001.s002", "f" * 64)
        mark_done(self.book_dir, "c002.p001.s001", current, clip=False)
        self.assertEqual(design.regenerated(self.book_dir, 2), 2)
        self.assertEqual(design.regenerated(self.book_dir, 1), 0)
        view = design.view(self.book_dir)
        self.assertEqual(view["done"], 2)
        self.assertEqual([(c["seed"], c["current"], c["regenerate"]) for c in view["candidates"]],
                         [(1, True, 0), (2, False, 2)])
        self.assertEqual(view["narrator"]["seed"], 1)

    def test_a_book_without_a_narrator_has_nothing_to_regenerate(self):
        self.assertEqual(design.regenerated(self.book_dir, 2), 0)
        self.assertEqual(design.view(self.book_dir)["narrator"], None)


class DesignJobs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.join(self.tmp.name, "books")
        write_book(os.path.join(self.root, "moby-dick"))
        write_book(os.path.join(self.root, "typee"), title="Typee")
        self.q = jobs.Queue(self.root)

    def test_a_design_job_takes_the_seeds_after_those_of_the_books_candidates_and_queued_design_jobs(self):
        run_design(os.path.join(self.root, "moby-dick"), [1, 2])
        with open(design.wav_path(os.path.join(self.root, "moby-dick"), 3), "wb"):
            pass
        first = self.q.add_design("moby-dick", DESCRIPTION, LINE, "English", 3)
        self.assertEqual(first, {"id": 1, "kind": "design", "book": "moby-dick", "title": "Moby-Dick",
                                 "description": DESCRIPTION, "ref_text": LINE, "language": "English",
                                 "seeds": [4, 5, 6]})
        self.assertEqual(self.q.add_design("moby-dick", DESCRIPTION, LINE, "English", 2)["seeds"], [7, 8])
        self.assertEqual(self.q.add_design("typee", DESCRIPTION, LINE, "German", 1)["seeds"], [1])
        self.assertEqual([j["seeds"] for j in jobs.Queue(self.root).jobs()], [[4, 5, 6], [7, 8], [1]])

    def test_a_refused_design_job_is_not_queued(self):
        with self.assertRaisesRegex(jobs.QueueError, "language"):
            self.q.add_design("moby-dick", DESCRIPTION, LINE, "Klingon", 3)
        with self.assertRaises(jobs.QueueError):
            self.q.add_design("../outside", DESCRIPTION, LINE, "English", 3)
        self.assertEqual(self.q.jobs(), [])

    def test_a_job_without_a_kind_is_a_narration_job(self):
        self.q.add("typee")
        self.q.add_design("typee", DESCRIPTION, LINE, "English")
        self.assertEqual([jobs.kind(j) for j in jobs.Queue(self.root).jobs()], [jobs.DESIGN, jobs.NARRATE])
        self.assertNotIn("kind", self.q.jobs()[1])

    def test_a_design_job_goes_behind_earlier_design_jobs_and_ahead_of_every_narration_job(self):
        self.q.add("typee")
        self.q.add("moby-dick")
        self.q.add_design("typee", DESCRIPTION, LINE, "English")
        self.q.add_design("moby-dick", DESCRIPTION, LINE, "English")
        self.assertEqual([j["id"] for j in jobs.Queue(self.root).jobs()], [3, 4, 1, 2])


class Worker(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.book_dir = os.path.join(self.tmp.name, "moby-dick")
        write_book(self.book_dir)

    def run_worker(self, elite_checks, extra=(), fake=None):
        checks = iter(elite_checks)
        out, err = io.StringIO(), io.StringIO()
        fake = fake or engine.FakeDesigner()
        loaded = []
        with mock.patch("booknar.guard.running", lambda programs: [guard.ELITE] if next(checks) else []), \
                mock.patch.object(engine.QwenDesigner, "load", lambda path: loaded.append(path) or fake), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = design_worker.main(["--state", home.state(), "--book", self.book_dir,
                                       f"--description=-{DESCRIPTION}", "--ref-text", LINE,
                                       "--language", "English", "--seeds", "3,4", "--model", SNAPSHOT,
                                       *extra])
        return code, [json.loads(line) for line in out.getvalue().splitlines()], err.getvalue(), loaded

    def test_the_design_worker_prints_the_plan_each_candidate_and_done_as_json_lines(self):
        code, messages, err, loaded = self.run_worker([False] * 3)
        self.assertEqual((code, err, loaded), (0, "", [SNAPSHOT]))
        self.assertEqual([m["booknar"] for m in messages], ["plan", "candidate", "candidate", "done"])
        self.assertEqual([m["record"]["seed"] for m in messages[1:3]], [3, 4])
        self.assertEqual(messages[1]["record"]["description"], f"-{DESCRIPTION}")
        self.assertEqual(messages[1]["record"]["model"], engine.DESIGN_MODEL_NAME)

    def test_the_design_workers_character_reaches_each_candidates_record(self):
        code, messages, err, _ = self.run_worker([False] * 3, ["--character", "k1"])
        self.assertEqual((code, err), (0, ""))
        self.assertEqual([m["record"]["character"] for m in messages[1:3]], ["k1", "k1"])

    def test_elite_starting_mid_run_ends_the_design_worker_with_code_3_before_the_next_candidate(self):
        code, messages, err, _ = self.run_worker([False, False, True])
        self.assertEqual((code, [m["booknar"] for m in messages]), (3, ["plan", "candidate"]))
        self.assertIn("EliteDangerous64.exe is running", err)

    def test_a_pause_file_ends_the_design_worker_with_code_4(self):
        pause = os.path.join(self.tmp.name, "pause")
        open(pause, "w").close()
        code, messages, _, loaded = self.run_worker([False] * 3, ["--pause-file", pause])
        self.assertEqual((code, [m["booknar"] for m in messages], loaded), (4, ["plan"], []))

    def test_the_design_command_keeps_text_that_starts_with_a_dash_as_a_value(self):
        command = supervisor.design_command("books/x", description="-low voice", ref_text="--Hello.",
                                            language="English", seeds=[1, 2], model="m", python="py")
        args = design_worker.parser().parse_args(command[4:])
        self.assertEqual((args.description, args.ref_text, args.seeds), ("-low voice", "--Hello.", "1,2"))
        self.assertNotIn("--character", command)


class Memory(unittest.TestCase):
    def test_a_design_job_names_what_it_needs_and_no_batch_size(self):
        self.assertEqual(supervisor.memory_refusal(1, 6500, lambda: (8000, 3000), "voice design"),
                         "5,000 MB free on the GPU; voice design needs 6,500 MB")
        self.assertIsNone(supervisor.memory_refusal(1, 6500, lambda: (8000, 1500), "voice design"))


if __name__ == "__main__":
    unittest.main()
