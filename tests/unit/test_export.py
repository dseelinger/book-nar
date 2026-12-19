import contextlib
import io
import json
import os
import tempfile
import unittest

from booknar import cli, export, narration

RATE = 24000


class FakeFfmpeg:
    """Stands in for ffmpeg: an encode writes a file, a decode reports `duration_s + decoded_offset`."""

    def __init__(self, durations):
        self.durations = durations
        self.calls = []
        self.fail = False
        self.decoded_offset = 0

    def __call__(self, args):
        self.calls.append(args)
        if "pipe:1" in args:
            source = args[args.index("-i") + 1]
            with open(source, "rb") as f:
                seconds = float(f.read().decode().split()[0]) + self.decoded_offset
            return 0, round(seconds * RATE) * 2, ""
        if self.fail:
            return 1, 0, "[libmp3lame] something\nError while encoding\n"
        with open(args[args.index("-i") + 1], "rb") as f:
            seconds = f.read().decode().split()[0]
        with open(args[-1], "w", encoding="ascii") as f:
            f.write(f"{seconds} mp3")
        return 0, 0, ""


class Exports(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.book_dir = os.path.join(self.tmp.name, "book")
        os.makedirs(os.path.join(self.book_dir, "audio"))
        self.make_book([("Preface", True, False), ("One", True, True), ("Two", True, False), ("Three", True, True)])
        self.ffmpeg = FakeFfmpeg({})

    def make_book(self, chapters):
        entries = []
        for n, (title, _, complete) in enumerate(chapters):
            entry = {"id": f"c{n:03d}", "title": title, "front_matter": n == 0, "complete": complete}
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

    def test_every_complete_chapter_is_written_numbered_as_its_opus_file_and_the_incomplete_are_counted(self):
        written, skipped = export.export(self.book_dir, ffmpeg=self.ffmpeg)
        self.assertEqual(self.mp3s(), ["001.mp3", "003.mp3"])
        self.assertEqual(written, [os.path.join(self.book_dir, "mp3", "001.mp3"),
                                   os.path.join(self.book_dir, "mp3", "003.mp3")])
        self.assertEqual(skipped, 2)

    def test_an_export_asks_for_mono_mp3_at_64_kbps_with_id3v2_3_tags(self):
        export.export(self.book_dir, {3}, ffmpeg=self.ffmpeg)
        args = self.ffmpeg.calls[0]
        self.assertEqual(args[args.index("-c:a") + 1:args.index("-c:a") + 4], ["libmp3lame", "-b:a", "64k"])
        self.assertEqual(args[args.index("-ac") + 1], "1")
        self.assertEqual(args[args.index("-id3v2_version") + 1], "3")
        self.assertEqual(args[args.index("-f") + 1], "mp3")
        tags = [args[i + 1] for i, a in enumerate(args) if a == "-metadata"]
        self.assertEqual(tags, ["title=Three", "album=Moby: Dick", "artist=H. Melville", "track=4/4"])

    def test_ffmpeg_reads_a_copy_of_the_opus_file_and_not_the_file_itself(self):
        export.export(self.book_dir, {1}, ffmpeg=self.ffmpeg)
        source = self.ffmpeg.calls[0][self.ffmpeg.calls[0].index("-i") + 1]
        self.assertNotEqual(os.path.abspath(source), os.path.abspath(os.path.join(self.book_dir, "audio", "001.opus")))
        self.assertFalse(os.path.exists(source))

    def test_a_named_chapter_that_is_not_complete_is_refused_and_nothing_is_written(self):
        with self.assertRaisesRegex(export.ExportError, r"chapter 2 \(Two\)"):
            export.export(self.book_dir, {1, 2}, ffmpeg=self.ffmpeg)
        self.assertEqual(self.mp3s(), [])
        self.assertEqual(self.ffmpeg.calls, [])

    def test_a_chapter_number_the_book_does_not_have_is_refused(self):
        with self.assertRaisesRegex(export.ExportError, "chapters 0 to 3, not \\[9\\]"):
            export.export(self.book_dir, {9}, ffmpeg=self.ffmpeg)

    def test_a_book_with_no_complete_chapter_is_refused(self):
        self.make_book([("Preface", True, False), ("One", False, False)])
        with self.assertRaisesRegex(export.ExportError, "no chapter is complete"):
            export.export(self.book_dir, ffmpeg=self.ffmpeg)

    def test_a_manifest_that_is_not_json_is_refused_by_name(self):
        with open(os.path.join(self.book_dir, "manifest.json"), "w", encoding="utf-8") as f:
            f.write("{")
        with self.assertRaisesRegex(export.ExportError, "manifest.json: not JSON"):
            export.export(self.book_dir, ffmpeg=self.ffmpeg)

    def test_an_mp3_that_decodes_to_the_wrong_length_is_not_renamed_into_place(self):
        export.export(self.book_dir, {1}, ffmpeg=self.ffmpeg)
        target = os.path.join(self.book_dir, "mp3", "001.mp3")
        with open(target, encoding="ascii") as f:
            before = f.read()
        for offset in (0.2, -0.2):
            self.ffmpeg.decoded_offset = offset
            with self.assertRaisesRegex(export.ExportError, "decodes to"):
                export.export(self.book_dir, {1}, ffmpeg=self.ffmpeg)
        with open(target, encoding="ascii") as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(self.mp3s(), ["001.mp3"])
        self.ffmpeg.decoded_offset = 0.09
        export.export(self.book_dir, {1}, ffmpeg=self.ffmpeg)

    def test_a_failed_ffmpeg_names_the_file_and_leaves_no_file(self):
        self.ffmpeg.fail = True
        with self.assertRaisesRegex(export.ExportError, "001.opus: ffmpeg exited 1 encoding: Error while encoding"):
            export.export(self.book_dir, {1}, ffmpeg=self.ffmpeg)
        self.assertEqual(self.mp3s(), [])

    def test_every_run_writes_the_files_again_and_changes_no_record(self):
        with open(os.path.join(self.book_dir, "manifest.json"), "rb") as f:
            before = f.read()
        export.export(self.book_dir, ffmpeg=self.ffmpeg)
        calls = len(self.ffmpeg.calls)
        export.export(self.book_dir, ffmpeg=self.ffmpeg)
        self.assertEqual(len(self.ffmpeg.calls), 2 * calls)
        with open(os.path.join(self.book_dir, "manifest.json"), "rb") as f:
            self.assertEqual(f.read(), before)
        self.assertFalse(os.path.exists(narration.work_dir(self.book_dir)))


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

    def test_export_takes_a_book_and_the_chapters_encode_takes(self):
        args = cli.parser().parse_args(["export", "--book", "b", "--chapters", "19-21"])
        self.assertEqual((args.book, args.chapters, args.run), ("b", "19-21", cli.run_export))

    def test_a_refused_export_exits_one_with_a_message(self):
        book_dir = os.path.join(self.tmp.name, "book")
        os.makedirs(book_dir)
        with open(os.path.join(book_dir, "manifest.json"), "w", encoding="utf-8") as f:
            f.write("{")
        code, out, err = self.run_cli("export", "--book", book_dir)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("not JSON", err)


if __name__ == "__main__":
    unittest.main()
