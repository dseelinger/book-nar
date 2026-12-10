"""Runs `booknar speakers` with Gemma on A Tale of Two Cities `c004` and scores its answers against the
hand labels of spike #35 in `speakers_c004.json`.

The data folder is `BOOKNAR_DATA`, else the repository; `setup --llm` must have filled it. The book is
`books/a-tale-of-two-cities`, copied into a temporary folder with speakers turned on, so the real
book is not changed. An answer is right when it is one of its character's accepted names, compared
lowercased with punctuation removed and a leading "the" dropped, or holds a long name of that
character and of no other.
"""

import contextlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest

from booknar import cast, cli, guard, runtime, settings

DATA = os.path.abspath(os.environ.get("BOOKNAR_DATA", settings.REPO))
BOOK = os.path.join(settings.REPO, "books", "a-tale-of-two-cities")
REFERENCE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "speakers_c004.json")
C004 = 4


def norm(text):
    text = text.lower().replace("’", "").replace("'", "")
    text = re.sub(r"[^a-z ]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[4:] if text.startswith("the ") else text


def right(answer, code, characters):
    found = norm(answer or "")
    if found in {norm(a) for a in characters[code]["aliases"]}:
        return True
    padded = f" {found} "
    hits = {c for c, v in characters.items() for a in v["aliases"] if len(a) > 4 and f" {a} " in padded}
    return hits == {code}


class GemmaAttributesC004(unittest.TestCase):
    def setUp(self):
        if guard.elite_running():
            self.skipTest(f"{guard.ELITE} is running")
        if runtime.pending(DATA, llm_requirements=runtime.REQUIREMENTS_LLM):
            self.skipTest(f"{DATA}: setup --llm has steps to run")
        if not os.path.isfile(os.path.join(BOOK, "book.json")):
            self.skipTest(f"{BOOK}: not imported")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.book_dir = os.path.join(tmp.name, "tale")
        os.makedirs(self.book_dir)
        shutil.copy(os.path.join(BOOK, "book.json"), self.book_dir)
        cast.set_speakers(self.book_dir, True)

    def test_gemma_names_at_least_95_percent_of_c004s_speakers_and_a_rerun_does_not_load_it(self):
        with open(REFERENCE, encoding="utf-8") as f:
            reference = json.load(f)
        argv = ["--settings", os.path.join(DATA, runtime.SETTINGS), "speakers", "--book", self.book_dir,
                "--chapters", str(C004), "--on-elite", "stop"]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(argv)
        print(f"\n{out.getvalue()}", file=sys.stderr)
        self.assertEqual(code, 0, out.getvalue()[-4000:])
        with open(cast.speakers_path(self.book_dir, "c004"), encoding="utf-8") as f:
            found = json.load(f)
        self.assertEqual(found["chapter_sha"], reference["chapter_sha"])
        self.assertEqual(set(found["lines"]), set(reference["lines"]))
        wrong = {q: found["lines"][q]["speaker"] for q, c in reference["lines"].items()
                 if not right(found["lines"][q]["speaker"], c, reference["characters"])}
        print(f"{len(reference['lines']) - len(wrong)} of {len(reference['lines'])} right; wrong: {wrong}",
              file=sys.stderr)
        self.assertGreaterEqual((len(reference["lines"]) - len(wrong)) / len(reference["lines"]), 0.95, wrong)

        again = io.StringIO()
        with contextlib.redirect_stdout(again):
            self.assertEqual(cli.main(argv), 0)
        self.assertIn("0 chapters to attribute", again.getvalue())
        self.assertNotIn("PyTorch capped", again.getvalue())


if __name__ == "__main__":
    unittest.main()
