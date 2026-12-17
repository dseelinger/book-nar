import contextlib
import io
import json
import os
import tempfile
import unittest

from booknar import cli, export

RATE = 24000


class FakeFfmpeg:
    """Stands in for ffmpeg. Chapter copies hold their duration as text; the encode writes the sum of
    the listed files and records the chapter metadata it was given, and a decode reports that sum."""

    def __init__(self):
        self.calls = []
        self.fail = False
        self.decoded_offset = 0
        self.metadata = None
        self.listed = None

    def __call__(self, args):
        self.calls.append(args)
        if "lavfi" in args:
            with open(args[-1], "w", encoding="ascii") as f:
                f.write("2.0 silence")
            return 0, 0, ""
        if "pipe:1" in args:
            with open(args[args.index("-i") + 1], encoding="ascii") as f:
                seconds = float(f.readline().split()[0]) + self.decoded_offset
            return 0, round(seconds * RATE) * 2, ""
        if self.fail:
            return 1, 0, "[libmp3lame] something\nError while encoding\n"
        inputs = [args[i + 1] for i, a in enumerate(args) if a == "-i"]
        with open(inputs[0], encoding="utf-8") as f:
            self.listed = [line.split("'")[1] for line in f]
        total = 0.0
        for path in self.listed:
            with open(path, encoding="ascii") as f:
                total += float(f.read().split()[0])
        with open(inputs[1], encoding="utf-8", newline="") as f:
            self.metadata = f.read()
        with open(args[-1], "w", encoding="ascii") as f:
            f.write(f"{total}\nmp3")
        return 0, 0, ""

    def chapters(self):
        """`(start_ms, end_ms, title)` of each [CHAPTER] block, titles as written."""
        out, current = [], {}
        for line in self.metadata.split("\n"):
            if line == "[CHAPTER]":
                current = {}
            elif line.startswith("START="):
                current["start"] = int(line[6:])
            elif line.startswith("END="):
                current["end"] = int(line[4:])
            elif line.startswith("title="):
                out.append((current["start"], current["end"], line[6:]))
        return out


class WholeBook(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.book_dir = os.path.join(self.tmp.name, "moby-dick")
        os.makedirs(os.path.join(self.book_dir, "audio"))
        self.ffmpeg = FakeFfmpeg()
        self.make_book([("Preface", True, True), ("One", False, True), ("Two", False, True)])

    def make_book(self, chapters):
        """`chapters`: (title, front matter, complete); chapter n lasts 10 + n seconds."""
        entries = []
        for n, (title, front, complete) in enumerate(chapters):
            entry = {"id": f"c{n:03d}", "title": title, "front_matter": front, "complete": complete}
            if complete:
                entry.update(file=f"audio/{n:03d}.opus", duration_s=10.0 + n)
                with open(os.path.join(self.book_dir, "audio", f"{n:03d}.opus"), "w", encoding="ascii") as f:
                    f.write(f"{10.0 + n} opus")
            entries.append(entry)
        with open(os.path.join(self.book_dir, "manifest.json"), "w", encoding="utf-8") as f:
            json.dump({"format": "book-nar/manifest", "version": 2,
                       "book": {"title": "Moby: Dick", "author": "H. Melville"}, "chapters": entries}, f)

    def mp3s(self):
        folder = os.path.join(self.book_dir, "mp3")
        return sorted(os.listdir(folder)) if os.path.isdir(folder) else []

    def whole(self, report=None):
        return export.export_whole(self.book_dir, ffmpeg=self.ffmpeg, report=report)

    def test_the_book_is_written_as_one_file_named_for_its_folder_and_no_chapter_files(self):
        path = self.whole()
        self.assertEqual(path, os.path.join(self.book_dir, "mp3", "moby-dick.mp3"))
        self.assertEqual(self.mp3s(), ["moby-dick.mp3"])

    def test_chapters_start_where_their_audio_starts_with_two_seconds_between(self):
        self.whole()
        self.assertEqual(self.ffmpeg.chapters(), [(0, 10000, "Preface"), (12000, 23000, "One"),
                                                  (25000, 37000, "Two")])

    def test_the_chapters_are_joined_in_order_with_silence_between_and_none_around(self):
        self.whole()
        names = [os.path.basename(p) for p in self.ffmpeg.listed]
        self.assertEqual(names, ["000.opus", "silence.opus", "001.opus", "silence.opus", "002.opus"])

    def test_ffmpeg_reads_copies_of_the_chapter_files(self):
        self.whole()
        for path in self.ffmpeg.listed:
            self.assertNotEqual(os.path.dirname(os.path.abspath(path)), os.path.join(self.book_dir, "audio"))
            self.assertFalse(os.path.exists(path))

    def test_the_encode_asks_for_mono_mp3_at_64_kbps_with_id3v2_3_tags_and_keeps_titles(self):
        self.whole()
        args = next(a for a in self.ffmpeg.calls if "concat" in a)
        self.assertEqual(args[args.index("-c:a") + 1:args.index("-c:a") + 4], ["libmp3lame", "-b:a", "64k"])
        self.assertEqual(args[args.index("-ac") + 1], "1")
        self.assertEqual(args[args.index("-id3v2_version") + 1], "3")
        self.assertEqual(args[args.index("-map_chapters") + 1], "1")
        self.assertNotIn("-map_metadata", args)
        tags = [args[i + 1] for i, a in enumerate(args) if a == "-metadata"]
        self.assertEqual(tags, ["title=Moby: Dick", "album=Moby: Dick", "artist=H. Melville"])

    def test_a_title_with_equals_semicolon_hash_backslash_and_newline_is_escaped(self):
        self.make_book([("a=b;c#d\\e\nf", False, True)])
        self.whole()
        self.assertEqual(self.ffmpeg.chapters()[0][2], "a\\=b\\;c\\#d\\\\e\\")
        self.assertIn("title=a\\=b\\;c\\#d\\\\e\\\nf\n", self.ffmpeg.metadata)

    def test_complete_front_matter_is_included(self):
        self.whole()
        self.assertEqual(self.ffmpeg.chapters()[0][2], "Preface")

    def test_incomplete_front_matter_is_left_out(self):
        self.make_book([("Preface", True, False), ("One", False, True), ("Two", False, True)])
        self.whole()
        self.assertEqual([c[2] for c in self.ffmpeg.chapters()], ["One", "Two"])
        self.assertEqual(self.ffmpeg.chapters()[0][0], 0)

    def test_an_incomplete_chapter_refuses_the_export_naming_the_first_five_and_writes_nothing(self):
        self.make_book([("Preface", True, True)] + [(f"Ch{n}", False, n == 1) for n in range(1, 9)])
        with self.assertRaises(export.ExportError) as caught:
            self.whole()
        message = str(caught.exception)
        self.assertIn("7 chapters are not complete", message)
        for n in (2, 3, 4, 5, 6):
            self.assertIn(f"{n} (Ch{n})", message)
        self.assertNotIn("(Ch7)", message)
        self.assertEqual(self.mp3s(), [])
        self.assertEqual(self.ffmpeg.calls, [])

    def test_a_book_with_no_complete_chapter_is_refused(self):
        self.make_book([("Preface", True, False)])
        with self.assertRaisesRegex(export.ExportError, "no chapter is complete"):
            self.whole()

    def test_the_count_and_length_are_reported_before_ffmpeg_starts(self):
        seen = []
        self.whole(report=lambda count, seconds: seen.append((count, seconds, len(self.ffmpeg.calls))))
        self.assertEqual(seen, [(3, 10.0 + 11.0 + 12.0 + 4, 0)])

    def test_an_mp3_that_decodes_to_the_wrong_length_is_not_renamed_into_place(self):
        for offset in (0.2, -0.2):
            self.ffmpeg.decoded_offset = offset
            with self.assertRaisesRegex(export.ExportError, "decodes to"):
                self.whole()
        self.assertEqual(self.mp3s(), [])
        self.ffmpeg.decoded_offset = 0.09
        self.whole()
        self.assertEqual(self.mp3s(), ["moby-dick.mp3"])

    def test_a_failed_ffmpeg_leaves_no_file(self):
        self.ffmpeg.fail = True
        with self.assertRaisesRegex(export.ExportError, "ffmpeg exited 1 encoding: Error while encoding"):
            self.whole()
        self.assertEqual(self.mp3s(), [])

    def test_the_run_records_nothing(self):
        with open(os.path.join(self.book_dir, "manifest.json"), "rb") as f:
            before = f.read()
        self.whole()
        with open(os.path.join(self.book_dir, "manifest.json"), "rb") as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(sorted(os.listdir(self.book_dir)), ["audio", "manifest.json", "mp3"])


class Command(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.settings = os.path.join(self.tmp.name, "settings.json")
        with open(self.settings, "w", encoding="utf-8") as f:
            json.dump({}, f)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["--settings", self.settings, *argv])
        return code, out.getvalue(), err.getvalue()

    def test_whole_is_an_option_of_export(self):
        self.assertTrue(cli.parser().parse_args(["export", "--book", "b", "--whole"]).whole)
        self.assertFalse(cli.parser().parse_args(["export", "--book", "b"]).whole)

    def test_whole_with_chapters_exits_one_and_writes_nothing(self):
        book_dir = os.path.join(self.tmp.name, "book")
        os.makedirs(book_dir)
        code, out, err = self.run_cli("export", "--book", book_dir, "--whole", "--chapters", "1")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("--whole and --chapters", err)
        self.assertEqual(os.listdir(book_dir), [])


if __name__ == "__main__":
    unittest.main()
