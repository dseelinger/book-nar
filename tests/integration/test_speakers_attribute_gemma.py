"""Runs `booknar speakers` with Gemma on A Tale of Two Cities `c004`, The Count of Monte Cristo `c033`
and Dracula `c007`, and groups the names of A Tale of Two Cities `c004` to `c006`. `c004`'s answers, asked whole and forced into two windows, are scored against the
hand labels of spike #35 in `speakers_c004.json`. `c033` is too long to ask whole; it holds a story
that stops and resumes. `c007` holds letters under headings that name their writers.

The data folder is `BOOKNAR_DATA`, else the repository; `setup --llm` must have filled it. Each book is
under `books/`, copied into a temporary folder with speakers turned on, so the real book is not
changed. An answer is right when it is one of its character's accepted names, compared lowercased with
punctuation removed and a leading "the" dropped, or holds a long name of that character and of no
other. No speaker given may be a quotation's own words.
"""

import bisect
import collections
import contextlib
import io
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

from booknar import (atomic, cast, cli, grouping, guard, home, narration, parts, quotes, runtime, settings, speakers,
                     supervisor)
from tests.unit.test_cast import wav

DATA = os.path.abspath(os.environ.get("BOOKNAR_DATA", settings.REPO))
BOOKS = os.path.join(settings.REPO, "books")
TALE = os.path.join(BOOKS, "a-tale-of-two-cities")
MONTE_CRISTO = os.path.join(BOOKS, "the-count-of-monte-cristo")
REFERENCE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "speakers_c004.json")
DRACULA = os.path.join(BOOKS, "dracula")
C004 = 4
C007 = 7
C033 = 33
PASTRINI = {"signor pastrini", "pastrini", "the host", "the narrator"}
BOOK_VOICE = {"narrator_hash": "book"}  # stands for the book's narrator record
TITLES = {"mr", "mrs", "miss", "hon", "sir", "lady", "lord"}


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


def lines_by_id(book_dir, chapter):
    return {line["id"]: line for line in parts.Resolver(book_dir, BOOK_VOICE).lines(chapter)}


def tellers_own_words(chapter):
    """The paragraphs of `c033`'s story, from p122 to p221 and from p228 to p268, that do not open on a
    quotation inside the story."""
    found = []
    for p in chapter["paragraphs"]:
        number = int(p["id"][-3:])
        text = " ".join(s["text"] for s in p["sentences"])
        if (122 <= number <= 221 or 228 <= number <= 268) and not text.lstrip("“ ﻿").startswith("‘"):
            found.append(p)
    return found


def narration_not_in_the_book_voice(chapter, resolved, first):
    """`{sentence id: speaker}` for the narration, from paragraph `first` on and outside carried
    quotations, that `resolved` gives another voice than `BOOK_VOICE`."""
    regions = quotes.carried(chapter["paragraphs"])
    by_sentence = {s["id"]: found for s, found in resolved.sentences}
    wrong = {}
    for p in chapter["paragraphs"]:
        if p["id"] < first:
            continue
        region = regions.get(p["id"])
        position = 0
        for sentence, placed in zip(p["sentences"], quotes.place(quotes.parse(p))):
            found = by_sentence[sentence["id"]]
            ends = list(itertools.accumulate(len(part.text) for part in found))
            for start, span in placed:
                if span.kind == "narration" and not (region and start < region.end):
                    part = found[bisect.bisect_right(ends, start - position)]
                    if part.voice != BOOK_VOICE:
                        wrong[sentence["id"]] = part.speaker
            position += len(sentence["text"])
    return wrong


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
        home.ensure(book_dir)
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
        with home.using(settings.Settings(os.path.join(DATA, runtime.SETTINGS)).state):
            self.addCleanup(shutil.rmtree, home.folder(book_dir), ignore_errors=True)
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

    def test_gemma_groups_every_lorry_name_of_c004_to_c006_and_no_manette_name_with_them(self):
        book_dir = self.copy(TALE)
        b = narration.load_book(book_dir)
        stand_in = {"backend": "fake", "model": "fake", "revision": None, "quantization": None}
        for number, c in enumerate(b["chapters"]):
            if not c["front_matter"] and number not in (4, 5, 6):
                atomic.write_json(cast.speakers_path(book_dir, c["id"]),
                                  speakers.record(c, stand_in, {}, [], "2026-12-17T00:00:00Z"))
        config = settings.Settings(os.path.join(DATA, runtime.SETTINGS))
        command = supervisor.speakers_command(book_dir, model=config.speakers_model, chapters="4-6",
                                              path=runtime.llm_path(DATA), python=config.python,
                                              guarded=config.guarded_programs)
        r = subprocess.run(command, env=supervisor.worker_env(hf_home=config.hf_home), capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=3600)
        messages = [m for m in map(supervisor.message, r.stdout.splitlines()) if m]
        print("\n" + "\n".join(m["text"] for m in messages if "text" in m), file=sys.stderr)
        self.assertEqual(r.returncode, 0, r.stdout[-4000:] + r.stderr[-4000:])
        self.assertEqual(sum(m[supervisor.worker.MARK] == "chapter" for m in messages), 3)
        record = grouping.read(book_dir)
        self.assertIsNotNone(record, messages[-3:])
        print(f"groups: {record['groups']}; asked {record['asked']}, left out {record['left_out']}", file=sys.stderr)
        lorry = {n.name for n in grouping.names(book_dir) if "lorry" in n.name.casefold()}
        self.assertGreaterEqual(len(lorry), 2, lorry)
        found = [g for g in record["groups"] if lorry & set(g)]
        self.assertEqual(len(found), 1, record["groups"])
        self.assertLessEqual(lorry, set(found[0]))
        self.assertEqual([n for n in found[0] if "manette" in n.casefold()], [])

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
        with self.subTest("the teller's own words take Pastrini"):
            self.check_teller(book_dir, chapter)
        with self.subTest("narration from p222 is the book narrator's"):
            self.check_narration(book_dir, chapter, stored)

    def check_teller(self, book_dir, chapter):
        lines = lines_by_id(book_dir, chapter)
        for head in ("c033.p067.q1", "c033.p115.q1", "c033.p228.q1"):
            print(f"head: {lines[head]}", file=sys.stderr)
        paragraphs = tellers_own_words(chapter)
        self.assertEqual(len(paragraphs), 59)
        wrong = {}
        for p in paragraphs:
            line = lines[quotes.parse(p).quotations[0].id]
            if line["state"] == "continues":
                line = lines[line["of"]]
            if cast.name_key(line.get("name") or "") not in PASTRINI:
                wrong[p["id"]] = line.get("name")
        print(f"{59 - len(wrong)} of 59 paragraphs in the teller's own words take Pastrini; wrong: {wrong}",
              file=sys.stderr)
        self.assertGreaterEqual((59 - len(wrong)) / 59, 0.95, wrong)

    def check_narration(self, book_dir, chapter, stored):
        """Gives every proposed narrator a voice, so a stretch that keeps its name is read in it."""
        names = {cast.name_key(s["name"]): s["name"] for s in stored["narrators"] if s["name"]}
        for name in names.values():
            character = cast.add_character(book_dir, name)
            cast.give_voice(book_dir, character, wav(os.path.dirname(book_dir), f"{character}.wav"),
                            ref_text="Words.", description=name, seed=1, model="VoiceDesign")
        resolved = parts.Resolver(book_dir, BOOK_VOICE).chapter(chapter)
        self.assertEqual(narration_not_in_the_book_voice(chapter, resolved, "c033.p222"), {})

    def test_gemma_keeps_the_writer_that_each_dracula_c007_letter_heading_names(self):
        book_dir = self.copy(DRACULA)
        self.worker(book_dir, C007)
        chapter = narration.select(narration.load_book(book_dir), {C007})[0]
        stored = cast.read_speakers(book_dir, chapter)
        self.assertIsNotNone(stored)
        lines = lines_by_id(book_dir, chapter)
        continued = quotes.continuations(chapter["paragraphs"])
        heads = [h for h in dict.fromkeys(r.head for r in quotes.carried(chapter["paragraphs"]).values())
                 if h not in continued]
        ids = [p["id"] for p in chapter["paragraphs"]]
        checked = []
        for n, head in enumerate(heads):
            i = ids.index(head.rpartition(".")[0])
            before = " ".join(span.text for spans in quotes.parse(chapter["paragraphs"][i - 1]).sentences
                              for span in spans if span.kind == "narration") if i else ""
            writer = stored["lines"][head]["speaker"]
            words = [w for w in re.findall(r"[^\W\d_]{3,}", writer or "") if w[0].isupper() and w.lower() not in TITLES]
            print(f"head: {lines[head]} proposed {writer!r} after {before!r}", file=sys.stderr)
            if any(re.search(rf"\b{w}\b", before) for w in words):
                self.assertNotIn("resumes", lines[head])
                if n:
                    checked.append(head)
        self.assertTrue(checked, "no heading after the first story names the proposed writer")


if __name__ == "__main__":
    unittest.main()
