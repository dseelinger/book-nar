import glob
import json
import os
import tempfile
import unittest

from booknar import guard, settings


class Settings(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "settings.json")

    def write(self, data):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(data if isinstance(data, str) else json.dumps(data))
        return settings.Settings(self.path)

    def test_a_missing_file_refuses_a_required_key_naming_the_file_and_the_key(self):
        with self.assertRaises(settings.SettingsError) as e:
            settings.Settings(self.path).python
        self.assertEqual(str(e.exception), f'{self.path}: not found; it must name "python" (see settings.example.json)')

    def test_a_file_written_after_a_missing_file_was_refused_is_read(self):
        s = settings.Settings(self.path)
        with self.assertRaises(settings.SettingsError):
            s.python
        self.write({"python": "py.exe"})
        self.assertEqual(s.python, "py.exe")

    def test_a_missing_required_key_is_refused_naming_the_file_and_the_key(self):
        s = self.write({"python": "py.exe", "design_model": "d"})
        with self.assertRaises(settings.SettingsError) as e:
            s.base_model
        self.assertEqual(str(e.exception), f'{self.path}: no "base_model" setting')

    def test_a_relative_path_is_relative_to_the_settings_folder(self):
        s = self.write({"python": os.path.join("venv", "python.exe"), "base_model": "models/Base",
                        "hf_home": "hf", "books": os.path.join("..", "shelf"), "ffmpeg": "bin/ffmpeg.exe"})
        folder = self.tmp.name
        self.assertEqual(s.python, os.path.join(folder, "venv", "python.exe"))
        self.assertEqual(s.base_model, os.path.join(folder, "models", "Base"))
        self.assertEqual(s.hf_home, os.path.join(folder, "hf"))
        self.assertEqual(s.books, os.path.join(os.path.dirname(folder), "shelf"))
        self.assertEqual(s.ffmpeg, os.path.join(folder, "bin", "ffmpeg.exe"))

    def test_an_absolute_path_is_kept(self):
        model = os.path.join(os.path.abspath(os.sep), "models", "Base")
        self.assertEqual(self.write({"base_model": model}).base_model, model)

    def test_a_program_named_without_a_folder_is_left_for_path_to_find(self):
        s = self.write({"python": "python.exe", "ffmpeg": "ffmpeg"})
        self.assertEqual((s.python, s.ffmpeg), ("python.exe", "ffmpeg"))

    def test_the_defaults_are_the_repository_folders_ffmpeg_on_path_and_elite(self):
        for s in (settings.Settings(self.path), self.write({})):
            self.assertEqual(s.hf_home, os.path.join(self.tmp.name, ".hf-home"))
            self.assertEqual(s.books, os.path.join(self.tmp.name, "books"))
            self.assertEqual(s.ffmpeg, "ffmpeg")
            self.assertEqual(s.guarded_programs, ["EliteDangerous64.exe"])

    def test_an_empty_guarded_list_watches_nothing(self):
        self.assertEqual(self.write({"guarded_programs": []}).guarded_programs, [])

    def test_a_guarded_list_that_is_not_a_list_of_names_is_refused(self):
        for bad in ("EliteDangerous64.exe", [1], [""], None):
            with self.subTest(bad=bad), self.assertRaises(settings.SettingsError) as e:
                self.write({"guarded_programs": bad}).guarded_programs
            self.assertIn(f'{self.path}: "guarded_programs"', str(e.exception))

    def test_a_file_that_is_not_a_json_object_is_refused_naming_the_file_and_the_key(self):
        for text in ("{not json", "[]"):
            with self.subTest(text=text), self.assertRaises(settings.SettingsError) as e:
                self.write(text).guarded_programs
            self.assertIn(self.path, str(e.exception))
            self.assertIn('"guarded_programs"', str(e.exception))

    def test_the_default_file_is_settings_json_in_the_repository(self):
        self.assertEqual(settings.FILE, os.path.join(settings.REPO, "settings.json"))
        self.assertEqual(settings.DEFAULTS["guarded_programs"], list(guard.DEFAULT))

    def test_the_example_file_names_every_key(self):
        with open(os.path.join(settings.REPO, "settings.example.json"), encoding="utf-8") as f:
            example = json.load(f)
        self.assertEqual(set(example), {"python", "base_model", "design_model", "speakers_model", "speakers_setup",
                                        "pip_wheel", *settings.DEFAULTS})
        self.assertEqual(example["guarded_programs"], ["EliteDangerous64.exe"])

    def test_speakers_run_with_these_settings_when_speakers_setup_is_absent_or_empty(self):
        for data in ({}, {"speakers_setup": ""}):
            config = settings.Settings(data=data)
            self.assertIs(config.for_speakers(), config)

    def test_speakers_run_with_the_settings_of_the_folder_that_speakers_setup_names(self):
        path = os.path.join(settings.REPO, "settings.json")
        found = settings.Settings(path, data={"speakers_setup": "other"}).for_speakers()
        self.assertEqual(found.path, os.path.join(settings.REPO, "other", "settings.json"))

    def test_no_module_names_a_path_on_the_maintainers_machine(self):
        for path in glob.glob(os.path.join(settings.REPO, "booknar", "**", "*.*"), recursive=True):
            with self.subTest(path=path), open(path, encoding="utf-8", errors="replace") as f:
                self.assertNotIn("the-heavens-declare", f.read())


if __name__ == "__main__":
    unittest.main()
