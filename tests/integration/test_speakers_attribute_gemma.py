"""Runs `booknar speakers` with Gemma on A Tale of Two Cities `c004` and The Count of Monte Cristo
`c033`. `c004`'s answers, asked whole and forced into two windows, are scored against the hand labels of
spike #35 in `speakers_c004.json`. `c033` is too long to ask whole.

The data folder is `BOOKNAR_DATA`, else the repository; `setup --llm` must have filled it. Each book is
under `books/`, copied into a temporary folder with speakers turned on, so the real book is not
changed. An answer is right when it is one of its character's accepted names, compared lowercased with
punctuation removed and a leading "the" dropped, or holds a long name of that character and of no
other. No speaker given may be a quotation's own words.
"""

import collections
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

from booknar import cast, cli, guard, narration, quotes, runtime, settings, speakers, supervisor

DATA = os.path.abspath(os.environ.get("BOOKNAR_DATA", settings.REPO))
BOOKS = os.path.join(settings.REPO, "books")
TALE = os.path.join(BOOKS, "a-tale-of-two-cities")
MONTE_CRISTO = os.path.join(BOOKS, "the-count-of-monte-cristo")
REFERENCE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "speakers_c004.json")
C004 = 4
C033 = 33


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


def quotation_texts(chapter):
    """Each quotation ID of the chapter mapped to its words."""
    texts = collections.defaultdict(str)
    for p in chapter["paragraphs"]:
        for spans in quotes.parse(p).sentences:
            for span in spans:
                if span.quotation:
                    texts[span.quotation] += span.text
    return dict(texts)


def echoed(speaker, text):
    """Whether the speaker given is the quotation's own words and not a name."""
    name, said = norm(speaker or ""), norm(text)
    if not name:
        return False
    return (len(speaker) > 60 or name == said or len(said.split()) >= 3 and said in name
            or len(name.split()) >= 4 and said.startswith(name))


class GemmaAttributes(unittest.TestCase):
    def setUp(self):
        if guard.elite_running():
            self.skipTest(f"{guard.ELITE} is running")
        if runtime.pending(DATA, llm_requirements=runtime.REQUIREMENTS_LLM):
            self.skipTest(f"{DATA}: setup --llm has steps to run")

    def copy(self, book):
        """A copy of the book's `book.json`, in a temporary folder, with speakers on."""
        if not os.path.isfile(os.path.join(book, "book.json")):
            self.skipTest(f"{book}: not imported")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        book_dir = os.path.join(tmp.name, os.path.basename(book))
        os.makedirs(book_dir)
        shutil.copy(os.path.join(book, "book.json"), book_dir)
        cast.set_speakers(book_dir, True)
        return book_dir

    def worker(self, book_dir, number, *args):
        """Runs the speakers worker on chapter `number` and returns its `"chapter"` record."""
        config = settings.Settings(os.path.join(DATA, runtime.SETTINGS))
        command = supervisor.speakers_command(book_dir, model=config.speakers_model, chapters=str(number),
                                              path=runtime.llm_path(DATA), python=config.python,
                                              guarded=config.guarded_programs)
        r = subprocess.run(command + list(args), env=supervisor.worker_env(hf_home=config.hf_home),
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3600)
        messages = [m for m in map(supervisor.message, r.stdout.splitlines()) if m]
        print("\n" + "\n".join(m["text"] for m in messages if "text" in m), file=sys.stderr)
        self.assertEqual(r.returncode, 0, r.stdout[-4000:] + r.stderr[-4000:])
        chapters = [m["record"] for m in messages if m[supervisor.worker.MARK] == "chapter"]
        self.assertEqual(len(chapters), 1, messages)
        print(f"record: {chapters[0]}", file=sys.stderr)
        return chapters[0]

    def assert_names_are_not_quotation_text(self, lines, chapter):
        texts = quotation_texts(chapter)
        echoes = {q: v["speaker"] for q, v in lines.items() if echoed(v["speaker"], texts[q])}
        self.assertEqual(echoes, {}, f"{len(echoes)} of {len(lines)} speakers are quotation text")

    def score_c004(self, book_dir):
        """Asserts that the written `c004` file names at least 95% of the speakers right."""
        with open(REFERENCE, encoding="utf-8") as f:
            reference = json.load(f)
        with open(cast.speakers_path(book_dir, "c004"), encoding="utf-8") as f:
            found = json.load(f)
        self.assertEqual(found["chapter_sha"], reference["chapter_sha"])
        self.assertEqual(set(found["lines"]), set(reference["lines"]))
        chapter = narration.select(narration.load_book(book_dir), {C004})[0]
        self.assert_names_are_not_quotation_text(found["lines"], chapter)
        wrong = {q: found["lines"][q]["speaker"] for q, c in reference["lines"].items()
                 if not right(found["lines"][q]["speaker"], c, reference["characters"])}
        print(f"{len(reference['lines']) - len(wrong)} of {len(reference['lines'])} right; wrong: {wrong}",
              file=sys.stderr)
        self.assertGreaterEqual((len(reference["lines"]) - len(wrong)) / len(reference["lines"]), 0.95, wrong)

    def test_gemma_names_at_least_95_percent_of_c004s_speakers_and_a_rerun_does_not_load_it(self):
        book_dir = self.copy(TALE)
        argv = ["--settings", os.path.join(DATA, runtime.SETTINGS), "speakers", "--book", book_dir,
                "--chapters", str(C004), "--on-elite", "stop"]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(argv)
        print(f"\n{out.getvalue()}", file=sys.stderr)
        self.assertEqual(code, 0, out.getvalue()[-4000:])
        self.assertNotIn("windows", out.getvalue())
        self.score_c004(book_dir)

        again = io.StringIO()
        with contextlib.redirect_stdout(again):
            self.assertEqual(cli.main(argv), 0)
        self.assertIn("0 chapters to attribute", again.getvalue())
        self.assertNotIn("PyTorch capped", again.getvalue())

    def test_gemma_names_at_least_95_percent_of_c004s_speakers_in_two_windows(self):
        book_dir = self.copy(TALE)
        record = self.worker(book_dir, C004, "--window-tokens", "5500")
        self.assertEqual(record["windows"], 2)
        self.assertLessEqual(record["prompt_tokens"], 5500)
        self.score_c004(book_dir)

    def test_gemma_attributes_monte_cristo_c033_in_windows(self):
        book_dir = self.copy(MONTE_CRISTO)
        record = self.worker(book_dir, C033)
        self.assertGreater(record["windows"], 1)
        self.assertLessEqual(record["prompt_tokens"], speakers.WINDOW_TOKENS)
        self.assertEqual(len(record["window_allocated_mb"]), record["windows"])
        chapter = narration.select(narration.load_book(book_dir), {C033})[0]
        stored = cast.read_speakers(book_dir, chapter)
        self.assertIsNotNone(stored)
        self.assertEqual(list(stored["lines"]), speakers.quotation_ids(chapter))
        named = sum(line["speaker"] is not None for line in stored["lines"].values())
        texts = quotation_texts(chapter)
        names = collections.Counter(line["speaker"] for line in stored["lines"].values())
        print(f"{named} of {len(stored['lines'])} quotations named; narrators {stored['narrators']}\n"
              f"names: {names.most_common()}", file=sys.stderr)
        for q, line in list(stored["lines"].items())[::11]:
            print(f"  {q} {line['speaker']!r}: {texts[q][:70]}", file=sys.stderr)
        self.assert_names_are_not_quotation_text(stored["lines"], chapter)
        self.assertGreater(named, len(stored["lines"]) // 2)


if __name__ == "__main__":
    unittest.main()
