"""Describes voices with Gemma: Mr. Lorry's from chapter `c004` of A Tale of Two Cities, and the
narrator's from the whole book.

The data folder is `BOOKNAR_DATA`, else the repository; `setup --llm` must have filled it. For Mr.
Lorry the book is a copy of `books/a-tale-of-two-cities` that holds only `c004`, in a temporary
folder, with the speakers of the hand labels in `speakers_c004.json`; for the narrator, a copy of its
`book.json`.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

from booknar import atomic, book, cast, describe, design, gpu, guard, home, narration, runtime, settings, supervisor
from tests.integration.test_speakers_attribute_gemma import DATA, REFERENCE, TALE


class GemmaDescribes(unittest.TestCase):
    def setUp(self):
        if guard.elite_running():
            self.skipTest(f"{guard.ELITE} is running")
        if runtime.pending(DATA, llm_requirements=runtime.REQUIREMENTS_LLM):
            self.skipTest(f"{DATA}: setup --llm has steps to run")
        if not os.path.isfile(os.path.join(TALE, book.FILE)):
            self.skipTest(f"{TALE}: not imported")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.book_dir = os.path.join(tmp.name, "tale")
        b = narration.load_book(TALE)
        [chapter] = [c for c in b["chapters"] if c["id"] == "c004"]
        atomic.write_json(os.path.join(self.book_dir, book.FILE), dict(b, chapters=[chapter]))
        home.ensure(self.book_dir)
        with open(REFERENCE, encoding="utf-8") as f:
            reference = json.load(f)
        self.assertEqual(chapter["sha256"], reference["chapter_sha"])
        names = {label: c["name"] for label, c in reference["characters"].items()}
        atomic.write_json(cast.speakers_path(self.book_dir, "c004"), {
            "format": cast.SPEAKERS_FORMAT, "version": cast.SPEAKERS_VERSION, "chapter": "c004",
            "chapter_sha": chapter["sha256"], "narrators": [],
            "lines": {q: {"speaker": names.get(c)} for q, c in reference["lines"].items()}})
        cast.add_character(self.book_dir, "Mr. Lorry", ["Mr. Lorry", "Jarvis Lorry", "Mr. Jarvis Lorry"])
        cast.set_speakers(self.book_dir, True)

    def test_gemma_describes_mr_lorrys_voice_from_c004_and_a_rerun_does_not_load_it(self):
        config = settings.Settings(os.path.join(DATA, runtime.SETTINGS))
        command = supervisor.speakers_command(self.book_dir, describe={"k1": [1, 2, 3]}, model=config.speakers_model,
                                              path=runtime.llm_path(DATA), python=config.python,
                                              guarded=config.guarded_programs)

        def run():
            r = subprocess.run(command, env=supervisor.worker_env(hf_home=config.hf_home), capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=3600)
            self.assertEqual(r.returncode, 0, r.stdout[-4000:] + r.stderr[-4000:])
            return [m for m in map(supervisor.message, r.stdout.splitlines()) if m]

        messages = run()
        print("\n" + "\n".join(m["text"] for m in messages if "text" in m), file=sys.stderr)
        self.assertEqual([m["booknar"] for m in messages], ["plan", "memory", "description", "done"])
        record = cast.read_description(self.book_dir, "k1")
        print(json.dumps(record, ensure_ascii=False, indent=1), messages[2]["record"], file=sys.stderr)
        self.assertEqual(design.check(record["description"], record["ref_text"], "English", 3),
                         (record["description"], record["ref_text"]))
        self.assertNotIn("Lorry", record["description"])
        self.assertIn(len(record["ref_text"].split()), design.LINE_WORDS)
        # gpu.SPEAKERS_FREE_MB is the peak allocated plus 1,000 MB for the CUDA context.
        self.assertLessEqual(messages[2]["record"]["allocated_mb"] + 1000, gpu.SPEAKERS_FREE_MB)
        self.assertEqual(describe.samples(self.book_dir, {"k1": [1, 2, 3]}),
                         [design.Samples(record["description"], record["ref_text"], [1, 2, 3], "k1")])
        self.assertEqual([m["booknar"] for m in run()], ["plan", "done"])



class GemmaDescribesTheNarrator(unittest.TestCase):
    def setUp(self):
        if guard.elite_running():
            self.skipTest(f"{guard.ELITE} is running")
        if runtime.pending(DATA, llm_requirements=runtime.REQUIREMENTS_LLM):
            self.skipTest(f"{DATA}: setup --llm has steps to run")
        if not os.path.isfile(os.path.join(TALE, book.FILE)):
            self.skipTest(f"{TALE}: not imported")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.book_dir = os.path.join(tmp.name, "tale")
        atomic.write_json(os.path.join(self.book_dir, book.FILE), narration.load_book(TALE))
        home.ensure(self.book_dir)

    def test_gemma_describes_a_narrator_for_the_whole_book_that_voice_design_accepts(self):
        config = settings.Settings(os.path.join(DATA, runtime.SETTINGS))
        line = design.sample_lines(self.book_dir)[0]["text"]
        command = supervisor.speakers_command(self.book_dir, voice=cast.NARRATOR, ref_text=line, seeds=[1, 2, 3],
                                              model=config.speakers_model, path=runtime.llm_path(DATA),
                                              python=config.python, guarded=config.guarded_programs)
        r = subprocess.run(command, env=supervisor.worker_env(hf_home=config.hf_home), capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=3600)
        self.assertEqual(r.returncode, 0, r.stdout[-4000:] + r.stderr[-4000:])
        messages = [m for m in map(supervisor.message, r.stdout.splitlines()) if m]
        self.assertEqual([m["booknar"] for m in messages], ["plan", "memory", "description", "done"])
        record = cast.read_description(self.book_dir, cast.NARRATOR)
        print("\n" + json.dumps(record, ensure_ascii=False, indent=1), messages[2]["record"], file=sys.stderr)
        self.assertEqual(design.check(record["description"], line, "English", 3), (record["description"], line))
        self.assertEqual((record["character"], record["ref_text"], record["prompt_version"]),
                         (cast.NARRATOR, line, describe.NARRATOR_PROMPT_VERSION))
        self.assertLessEqual(messages[2]["record"]["allocated_mb"] + 1000, gpu.SPEAKERS_FREE_MB)


if __name__ == "__main__":
    unittest.main()
