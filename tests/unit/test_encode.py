import json
import os
import tempfile
import unittest
import wave
from unittest import mock

from booknar import atomic, book, clips, encode, engine, home, listen, manifest, narration, narrator, parts

RATE = 8000
SENTENCE_GAP = 2400  # 0.3 s at 8 kHz
PARAGRAPH_GAP = 6400  # 0.8 s


def chapter(index, title, sentences_per_paragraph):
    return {"index": index, "title": title,
            "paragraphs": [[f"{title} paragraph {p} sentence {s} has words." for s in range(1, n + 1)]
                           for p, n in enumerate(sentences_per_paragraph, 1)]}


class FlacNamedWav(clips.WavWriter):
    """WAV bytes under the clip extension the encoder reads."""
    extension = encode.EXTENSION


class Killed(BaseException):
    """Stands in for the process being killed."""


class FakeFfmpeg:
    """Stands in for ffmpeg: makes gap files, joins the concat list's WAV frames, and decodes to their
    length plus `decoded_offset` samples. With `fail_encode`, writes part of a file and exits 1."""

    def __init__(self, fail_encode=False, decoded_offset=0):
        self.fail_encode = fail_encode
        self.decoded_offset = decoded_offset
        self.calls = []
        self.listing = []
        self.joined = 0

    def __call__(self, args):
        self.calls.append(args)
        if "lavfi" in args:
            n = int(args[args.index("-af") + 1].split("=")[-1])
            with open(args[-1], "wb") as f:
                f.write(f"gap {n}".encode())
            return 0, 0, ""
        if "concat" in args:
            with open(args[args.index("-i") + 1], encoding="utf-8") as f:
                self.listing = [line[6:-1] for line in f.read().splitlines()[1:]]
            self.joined = sum(self.frames(path) for path in self.listing)
            with open(args[-1], "wb") as f:
                f.write(b"OggS part")
            if self.fail_encode:
                return 1, 0, "[libopus] something\nError while encoding\n"
            return 0, 0, ""
        if "s16le" in args:
            return 0, 2 * (self.joined + self.decoded_offset), ""
        raise AssertionError(f"unexpected ffmpeg call {args}")

    @staticmethod
    def frames(path):
        name = os.path.basename(path)
        if name.startswith("gap-"):
            return int(name[4:].split(".")[0])
        with wave.open(path) as w:
            return w.getnframes()


class Book(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.book_dir = os.path.join(self.tmp.name, "book")
        front = {"index": 0, "title": "Front", "paragraphs": [["Title page words."]]}
        self.chapters = [front, chapter(1, "One", [3, 2]), chapter(2, "Two", [4])]
        b = book.from_chapters_json({"frontMatter": True, "chapters": self.chapters},
                                    title="T", author="A", source="S", source_sha256="0" * 64)
        atomic.write_json(os.path.join(self.book_dir, book.FILE), b)
        home.ensure(self.book_dir)
        self.wav = os.path.join(self.tmp.name, "n.wav")
        self.write_narrator("The reference words.")
        self.ffmpeg = FakeFfmpeg()

    def write_narrator(self, ref_text):
        with open(self.wav, "wb") as f:
            f.write(b"RIFF\x04\x00\x00\x00WAVEfirst")
        narrator.import_voice(self.book_dir, self.wav, ref_text=ref_text, description="Warm.", seed=7,
                              model="VoiceDesign")

    def narrate(self, **kw):
        return narration.narrate(self.book_dir, open_engine=lambda: engine.FakeEngine(sample_rate=RATE),
                                 writer=FlacNamedWav(), elite_running=lambda: False,
                                 report=lambda *a: None, **kw)

    def update(self, **kw):
        kw.setdefault("ffmpeg", self.ffmpeg)
        return [c["id"] for c, _ in encode.update(self.book_dir, **kw)]

    def path(self, *parts):
        return os.path.join(self.book_dir, *parts)

    def work(self, *names):
        return os.path.join(narration.work_dir(self.book_dir), *names)

    def chapter(self, cid):
        return narration.load_book(self.book_dir)["chapters"][int(cid[1:])]

    def records(self, cid):
        voice = narration.load_narrator(self.book_dir)[0]
        return encode.finished(self.book_dir, self.chapter(cid), parts.Resolver(self.book_dir, voice))

    def redo(self, sid, made_at="2030-01-01T00:00:00Z"):
        """Appends a new done line for `sid`, as a regenerated clip would."""
        cid = sid.split(".")[0]
        done = narration.read_done(self.work(cid, "done.jsonl"))
        narration.JsonLines(self.work(cid, "done.jsonl")).append({**done[sid], "made_at": made_at})

    def manifest(self):
        return manifest.build(self.book_dir, model="Base")


class Encode(Book):
    def test_offsets_put_0_3_s_between_sentences_and_0_8_s_between_paragraphs(self):
        self.narrate()
        lay = encode.layout(self.chapter("c001"), self.records("c001"))
        clip = 7 * 80  # 7 words at 0.01 s, 8 kHz
        self.assertEqual(lay["sample_rate"], RATE)
        p1, p2 = lay["paragraphs"]
        self.assertEqual([(s["start"], s["end"]) for s in p1["sentences"]],
                         [(0, clip), (clip + SENTENCE_GAP, 2 * clip + SENTENCE_GAP),
                          (2 * clip + 2 * SENTENCE_GAP, 3 * clip + 2 * SENTENCE_GAP)])
        p2_start = p1["end"] + PARAGRAPH_GAP
        self.assertEqual([(s["start"], s["end"]) for s in p2["sentences"]],
                         [(p2_start, p2_start + clip), (p2_start + clip + SENTENCE_GAP, p2_start + 2 * clip + SENTENCE_GAP)])
        self.assertEqual((p1["start"], p1["end"]), (0, 3 * clip + 2 * SENTENCE_GAP))
        self.assertEqual((p2["start"], p2["end"]), (p2_start, lay["samples"]))
        self.assertEqual(lay["samples"], 5 * clip + 3 * SENTENCE_GAP + PARAGRAPH_GAP)

    def test_finished_chapters_are_encoded_with_their_clips_and_gaps_in_order(self):
        self.narrate()
        self.assertEqual(self.update(), ["c001", "c002"])
        self.assertTrue(os.path.isfile(self.path("audio", "001.opus")))
        self.assertTrue(os.path.isfile(self.path("audio", "002.opus")))
        self.assertFalse(os.path.exists(self.path("audio", "000.opus")))
        concat = [c for c in self.ffmpeg.calls if "concat" in c][-1]
        self.assertEqual(concat[concat.index("-c:a") + 1:concat.index("-c:a") + 4], ["libopus", "-b:a", "32k"])
        self.assertEqual([os.path.basename(p) for p in self.ffmpeg.listing],
                         ["c002.p001.s001.flac", "gap-2400.flac", "c002.p001.s002.flac", "gap-2400.flac",
                          "c002.p001.s003.flac", "gap-2400.flac", "c002.p001.s004.flac"])
        with open(self.work("c001", "encoded.json"), encoding="utf-8") as f:
            record = json.load(f)
        self.assertEqual(record["file"], "audio/001.opus")
        self.assertEqual(record["input_sha"], encode.input_hash(self.chapter("c001"), self.records("c001")))

    def test_the_gaps_between_paragraphs_are_listed_where_paragraphs_change(self):
        self.narrate(numbers={1})
        self.update()
        self.assertEqual([os.path.basename(p) for p in self.ffmpeg.listing],
                         ["c001.p001.s001.flac", "gap-2400.flac", "c001.p001.s002.flac", "gap-2400.flac",
                          "c001.p001.s003.flac", "gap-6400.flac", "c001.p002.s001.flac", "gap-2400.flac",
                          "c001.p002.s002.flac"])

    def test_a_chapter_with_a_pending_sentence_is_not_encoded(self):
        self.narrate(limit=3)
        self.assertEqual(self.update(), [])
        self.assertEqual(self.ffmpeg.calls, [])

    def test_an_unchanged_chapter_is_not_encoded_again(self):
        self.narrate()
        self.update()
        self.assertEqual(self.update(), [])
        self.assertEqual(self.update(force=True), ["c001", "c002"])

    def test_a_changed_clip_encodes_its_chapter_again(self):
        self.narrate()
        self.update()
        self.redo("c001.p002.s001")
        self.assertEqual(self.update(), ["c001"])

    def test_a_failed_encode_leaves_no_partial_opus(self):
        self.narrate(numbers={1})
        self.ffmpeg.fail_encode = True
        with self.assertRaisesRegex(encode.EncodeError, "c001: ffmpeg exited 1 encoding: Error while encoding"):
            self.update()
        self.assertEqual(os.listdir(self.path("audio")), [])
        self.assertFalse(os.path.exists(self.work("c001", "encoded.json")))
        self.assertEqual([n for n in os.listdir(self.work("c001")) if n.startswith(".")], [])

    def test_a_failed_encode_keeps_the_previous_opus_and_its_record(self):
        self.narrate(numbers={1})
        self.update()
        with open(self.path("audio", "001.opus"), "rb") as f:
            before = f.read()
        with open(self.work("c001", "encoded.json"), "rb") as f:
            record = f.read()
        self.redo("c001.p001.s001")
        self.ffmpeg.fail_encode = True
        with self.assertRaises(encode.EncodeError):
            self.update()
        self.assertEqual(os.listdir(self.path("audio")), ["001.opus"])
        with open(self.path("audio", "001.opus"), "rb") as f:
            self.assertEqual(f.read(), before)
        with open(self.work("c001", "encoded.json"), "rb") as f:
            self.assertEqual(f.read(), record)

    def test_a_file_that_decodes_more_than_0_1_s_off_is_not_kept(self):
        self.narrate(numbers={1})
        self.ffmpeg.decoded_offset = 801
        with self.assertRaisesRegex(encode.EncodeError, "decodes to"):
            self.update()
        self.assertEqual(os.listdir(self.path("audio")), [])
        self.ffmpeg.decoded_offset = -800
        self.assertEqual(self.update(), ["c001"])

    def test_clips_of_two_sample_rates_are_refused(self):
        self.narrate(numbers={1})
        records = self.records("c001")
        records[1] = {**records[1], "sample_rate": 24000}
        with self.assertRaisesRegex(encode.EncodeError, r"sample rates \[8000, 24000\]"):
            encode.layout(self.chapter("c001"), records)

    def test_a_quote_in_a_path_is_escaped_in_the_concat_list(self):
        self.assertEqual(encode.concat_line("C:\\books\\O'Brien\\a.flac"),
                         "file 'C:/books/O'\\''Brien/a.flac'\n")

    def test_the_input_hash_covers_the_gap_and_codec_settings(self):
        self.narrate(numbers={1})
        before = encode.input_hash(self.chapter("c001"), self.records("c001"))
        with mock.patch.dict(encode.SETTINGS, bitrate_kbps=48):
            self.assertNotEqual(encode.input_hash(self.chapter("c001"), self.records("c001")), before)


class Manifest(Book):
    def test_a_complete_chapter_has_its_file_and_offsets_in_seconds(self):
        self.narrate(numbers={1})
        self.update()
        c = self.manifest()["chapters"][1]
        lay = encode.layout(self.chapter("c001"), self.records("c001"))
        self.assertEqual(list(c), ["id", "title", "file", "file_bytes", "audio_id", "duration_s", "words", "complete",
                                   "front_matter", "paragraphs"])
        self.assertEqual(c["file_bytes"], os.path.getsize(self.path("audio", "001.opus")))
        self.assertEqual(c["audio_id"], encode.read_record(self.book_dir, {"id": "c001"})["input_sha"])
        self.assertEqual((c["id"], c["title"], c["file"], c["complete"], c["words"]),
                         ("c001", "One", "audio/001.opus", True, 35))
        self.assertEqual(c["duration_s"], round(lay["samples"] / RATE, 3))
        first = c["paragraphs"][0]["sentences"][0]
        self.assertEqual(first, {"id": "c001.p001.s001", "text": "One paragraph 1 sentence 1 has words.",
                                 "words": 7, "start_s": 0.0, "end_s": 0.07})
        second = c["paragraphs"][0]["sentences"][1]
        self.assertEqual((second["start_s"], second["end_s"]), (0.37, 0.44))
        self.assertEqual(c["paragraphs"][1]["start_s"], round(c["paragraphs"][0]["end_s"] + 0.8, 3))
        for p in c["paragraphs"]:
            self.assertEqual((p["start_s"], p["end_s"]), (p["sentences"][0]["start_s"], p["sentences"][-1]["end_s"]))
        self.assertEqual(c["paragraphs"][-1]["sentences"][-1]["end_s"], c["duration_s"])

    def test_a_chapter_not_yet_encoded_has_no_file_and_no_offsets(self):
        self.narrate(numbers={1})
        chapters = self.manifest()["chapters"]
        for c in chapters:
            self.assertFalse(c["complete"])
            for field in ("file", "file_bytes", "audio_id", "duration_s"):
                self.assertNotIn(field, c)
            for p in c["paragraphs"]:
                self.assertNotIn("start_s", p)
                for s in p["sentences"]:
                    self.assertEqual(set(s), {"id", "text", "words"})
        self.assertEqual([c["front_matter"] for c in chapters], [True, False, False])

    def test_the_book_narrator_and_audio_are_described_with_relative_paths(self):
        m = self.manifest()
        self.assertEqual((m["format"], m["version"]), ("book-nar/manifest", 2))
        self.assertEqual(m["book"], {"title": "T", "author": "A", "language": "en", "source": "S"})
        self.assertEqual(m["narrator"], {"description": "Warm.", "reference_audio": "narrator/narrator.wav",
                                         "reference_text": "The reference words.", "design_model": "VoiceDesign",
                                         "model": "Base", "mode": "icl"})
        self.assertEqual(m["audio"], {"codec": "opus", "container": "ogg", "bitrate_kbps": 32, "channels": 1})

    def test_a_redone_sentence_makes_its_chapter_incomplete_until_it_is_encoded_again(self):
        self.narrate()
        self.update()
        self.redo("c002.p001.s002")
        self.assertEqual([c["complete"] for c in self.manifest()["chapters"]], [False, True, False])
        self.update()
        self.assertEqual([c["complete"] for c in self.manifest()["chapters"]], [False, True, True])

    def test_a_new_narrator_makes_every_chapter_incomplete(self):
        self.narrate()
        self.update()
        self.write_narrator("Other reference words.")
        self.assertEqual([c["complete"] for c in self.manifest()["chapters"]], [False, False, False])

    def test_a_kill_between_the_rename_and_the_record_leaves_the_chapter_incomplete_and_it_is_encoded_again(self):
        self.narrate(numbers={1})
        real = atomic.write_json

        def write_json(path, obj):
            if path.endswith(encode.RECORD):
                raise Killed()
            real(path, obj)

        with mock.patch.object(atomic, "write_json", write_json), self.assertRaises(Killed):
            self.update()
        self.assertTrue(os.path.isfile(self.path("audio", "001.opus")))
        self.assertFalse(self.manifest()["chapters"][1]["complete"])
        self.assertEqual(self.update(), ["c001"])
        self.assertTrue(self.manifest()["chapters"][1]["complete"])

    def test_the_manifest_is_written_whole(self):
        self.narrate(numbers={1})
        self.update()
        written = manifest.write(self.book_dir, model="Base")
        with open(self.path("manifest.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f), written)
        self.assertEqual([n for n in os.listdir(self.book_dir) if n.endswith(".tmp")], [])

    def test_the_listen_page_reads_a_version_1_and_a_version_2_manifest_and_refuses_version_3(self):
        self.narrate(numbers={1})
        self.update()
        written = manifest.write(self.book_dir, model="Base")
        v1 = {k: v for k, v in written.items() if k != "voices"}
        for m in ({**v1, "version": 1}, written):
            atomic.write_json(self.path("manifest.json"), m)
            self.assertEqual([c["complete"] for c in listen.contents(self.book_dir)["chapters"]], [False, True, False])
            self.assertEqual(listen.chapter(self.book_dir, "c001")["paragraphs"], written["chapters"][1]["paragraphs"])
        atomic.write_json(self.path("manifest.json"), {**written, "version": 3})
        with self.assertRaisesRegex(listen.ListenError, "version 3"):
            listen.contents(self.book_dir)


if __name__ == "__main__":
    unittest.main()
