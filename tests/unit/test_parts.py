import json
import os
import tempfile
import unittest

from booknar import atomic, book, design, encode, home, importer, manifest, narration, narrator, parts

RATE = 8000
MADE = "2030-01-01T00:00:00Z"


def golden():
    """What encode.input_hash and manifest.build returned for make_book before booknar/parts.py."""
    with open(os.path.join(os.path.dirname(__file__), "parts_golden.json"), encoding="utf-8") as f:
        return json.load(f)


def chapter(index, title, sentences_per_paragraph):
    return {"index": index, "title": title,
            "paragraphs": [[f"{title} paragraph {p} sentence {s} has words." for s in range(1, n + 1)]
                           for p, n in enumerate(sentences_per_paragraph, 1)]}


def write(path, data=b""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def make_book(root):
    """A book with a narrator, and done records and clips for chapters c001 and c002, as the code
    writes them. Returns the book folder and the narrator's `narrator.json` object."""
    book_dir = os.path.join(root, "book")
    chapters = [{"index": 0, "title": "Front", "paragraphs": [["Title page words."]]},
                chapter(1, "One", [3, 2]), chapter(2, "Two", [4])]
    b = book.from_chapters_json({"frontMatter": True, "chapters": chapters},
                                title="T", author="A", source="S", source_sha256="0" * 64)
    atomic.write_json(os.path.join(book_dir, book.FILE), b)
    home.ensure(book_dir)
    wav = os.path.join(root, "n.wav")
    write(wav, b"RIFF\x04\x00\x00\x00WAVEfirst")
    voice = narrator.import_voice(book_dir, wav, ref_text="The reference words.", description="Warm.",
                                  seed=7, model="VoiceDesign")
    for c in b["chapters"][1:]:
        folder = os.path.join(narration.work_dir(book_dir), c["id"])
        lines = []
        for n, s in enumerate((s for p in c["paragraphs"] for s in p["sentences"]), 1):
            write(os.path.join(folder, f"{s['id']}.flac"))
            lines.append({"id": s["id"], "text_sha": s["sha256"], "narrator_sha": voice["narrator_hash"],
                          "samples": 10 * s["words"] * n, "sample_rate": RATE, "seed": 1234 + n, "batch": 3,
                          "made_at": MADE})
        write(os.path.join(folder, "done.jsonl"),
              "".join(json.dumps(line) + "\n" for line in lines).encode("utf-8"))
    return book_dir, voice


def encode_first_chapter(book_dir, voice, input_sha=None):
    """Records chapter c001 as encoded, with `input_sha` or else the hash the code computes. Returns the
    chapter and its done records."""
    c = narration.load_book(book_dir)["chapters"][1]
    records = encode.finished(book_dir, c, parts.Resolver(book_dir, voice))
    write(os.path.join(book_dir, encode.AUDIO, encode.file_name(c)), b"OggS")
    atomic.write_json(os.path.join(narration.work_dir(book_dir), c["id"], encode.RECORD), {
        "format": encode.FORMAT, "version": encode.VERSION, "file": encode.relative_file(c),
        "input_sha": input_sha or encode.input_hash(c, records), "samples": 0, "sample_rate": RATE})
    return c, records


class Fixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.book_dir, self.voice = make_book(tmp.name)
        self.book = narration.load_book(self.book_dir)

    def done(self, cid):
        return narration.read_done(os.path.join(narration.work_dir(self.book_dir), cid, narration.DONE))

    def clip(self, sid):
        return os.path.join(narration.work_dir(self.book_dir), sid.split(".")[0], f"{sid}.flac")

    def first_sentence(self):
        return self.book["chapters"][1]["paragraphs"][0]["sentences"][0]


class Expected(Fixture):
    def test_every_sentence_has_one_part_with_its_own_id_text_and_hash(self):
        c = self.book["chapters"][1]
        found = parts.expected(c, self.voice)
        sentences = [s for p in c["paragraphs"] for s in p["sentences"]]
        self.assertEqual([s for s, _ in found], sentences)
        for s, wanted in found:
            self.assertEqual(wanted, [parts.Part(s["id"], s["text"], s["sha256"], self.voice)])

    def test_a_part_is_done_when_its_record_has_its_text_and_voice_and_its_clip_exists(self):
        s = self.first_sentence()
        (part,) = parts.of_sentence(s, self.voice)
        record = self.done("c001")[s["id"]]
        clip = self.clip(s["id"])
        self.assertTrue(parts.is_done(part, record, clip))
        self.assertFalse(parts.is_done(part, None, clip))
        self.assertFalse(parts.is_done(part, record, clip + ".missing"))
        self.assertFalse(parts.is_done(part, {**record, "text_sha": "0" * 64}, clip))
        self.assertFalse(parts.is_done(part, {**record, "narrator_sha": "0" * 64}, clip))
        (other,) = parts.of_sentence(s, {"narrator_hash": "0" * 64})
        self.assertFalse(parts.is_done(other, record, clip))

    def test_the_fields_a_part_stamps_on_a_record_are_the_ones_that_make_it_done(self):
        s = self.first_sentence()
        (part,) = parts.of_sentence(s, self.voice)
        record = {"id": s["id"], **parts.stamp(part)}
        self.assertTrue(parts.is_done(part, record, self.clip(s["id"])))
        self.assertEqual(parts.identity(record), (s["sha256"], self.voice["narrator_hash"]))


class Unchanged(Fixture):
    def pending(self, number):
        (planned,) = narration.plan(self.book, [self.book["chapters"][number]], self.book_dir,
                                    parts.Resolver(self.book_dir, self.voice), "flac")
        self.assertEqual(planned.redo, {})
        return [part.id for _, _, part in planned.pending]

    def test_every_sentence_of_a_narrated_book_is_still_done(self):
        self.assertEqual(self.pending(0), ["c000.p001.s001"])
        self.assertEqual(self.pending(1), [])
        self.assertEqual(self.pending(2), [])
        self.assertEqual(design.done_count(self.book_dir, self.voice), 9)

    def test_no_sentence_is_done_in_another_voice(self):
        self.assertEqual(design.done_count(self.book_dir, {"narrator_hash": "0" * 64}), 0)

    def test_a_sentence_whose_clip_is_missing_is_pending(self):
        sid = self.first_sentence()["id"]
        os.remove(self.clip(sid))
        self.assertEqual(self.pending(1), [sid])
        self.assertEqual(design.done_count(self.book_dir, self.voice), 8)

    def test_the_input_hash_is_the_one_the_code_computed_before_parts(self):
        c, records = encode_first_chapter(self.book_dir, self.voice)
        self.assertEqual(encode.input_hash(c, records), golden()["input"])

    def test_the_manifest_is_the_one_the_code_built_before_parts_but_for_version_2_and_its_new_fields(self):
        self.assertEqual(manifest.build(self.book_dir, model="Base"),
                         {**golden()["incomplete"], "version": 2, "voices": []})
        encode_first_chapter(self.book_dir, self.voice, golden()["input"])
        built = manifest.build(self.book_dir, model="Base")
        added = [(c.pop("file_bytes", None), c.pop("audio_id", None)) for c in built["chapters"] if c["complete"]]
        self.assertEqual([(isinstance(size, int), sha) for size, sha in added], [(True, golden()["input"])])
        self.assertEqual(built, {**golden()["complete"], "version": 2, "voices": []})

    def test_the_layout_places_each_clip_between_the_gaps(self):
        c, records = encode_first_chapter(self.book_dir, self.voice)
        lay = encode.layout(c, records)
        self.assertEqual([v for k, v in lay["parts"] if k == "clip"],
                         [s["id"] for p in c["paragraphs"] for s in p["sentences"]])
        self.assertEqual(lay["samples"], sum(r["samples"] for r in records) + 3 * 2400 + 6400)

    def test_replacing_a_book_counts_done_sentences_that_go_or_change(self):
        new = json.loads(json.dumps(self.book))
        sentences = new["chapters"][2]["paragraphs"][0]["sentences"]
        sentences.pop()
        sentences[0]["sha256"] = "0" * 64
        self.assertEqual(importer.generated_again(self.book_dir, new), (1, 1))


if __name__ == "__main__":
    unittest.main()
