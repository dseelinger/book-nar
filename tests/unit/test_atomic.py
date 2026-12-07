import hashlib
import os
import tempfile
import unittest
from unittest import mock

from booknar import atomic


class Boom(Exception):
    pass


class AtomicWrite(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "book.json")
        atomic.write_bytes(self.path, b"previous\n")

    def assert_previous_file_whole_and_alone(self):
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), b"previous\n")
        self.assertEqual(os.listdir(self.tmp.name), ["book.json"])

    def test_a_failure_partway_through_writing_leaves_the_previous_file_and_no_partial_file(self):
        def fill(f):
            f.write(b"half of the new")
            raise Boom()

        with self.assertRaises(Boom):
            atomic.write(self.path, fill)
        self.assert_previous_file_whole_and_alone()

    def test_a_failed_rename_leaves_the_previous_file_and_no_partial_file(self):
        with mock.patch("booknar.atomic.os.replace", side_effect=OSError("rename refused")):
            with self.assertRaises(OSError):
                atomic.write_bytes(self.path, b"new\n")
        self.assert_previous_file_whole_and_alone()

    def test_a_failed_copy_leaves_the_previous_file_and_no_partial_file(self):
        with self.assertRaises(FileNotFoundError):
            atomic.copy(os.path.join(self.tmp.name, "missing.wav"), self.path)
        self.assert_previous_file_whole_and_alone()

    def test_a_write_replaces_the_previous_file(self):
        atomic.write_bytes(self.path, b"new\n")
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), b"new\n")
        self.assertEqual(os.listdir(self.tmp.name), ["book.json"])

    def test_a_write_creates_the_missing_folder(self):
        path = os.path.join(self.tmp.name, "books", "moby-dick", "book.json")
        atomic.write_bytes(path, b"{}\n")
        self.assertTrue(os.path.isfile(path))

    def test_copy_returns_the_sha256_of_the_bytes_it_wrote(self):
        source = os.path.join(self.tmp.name, "in.bin")
        data = bytes(range(256)) * 9000
        with open(source, "wb") as f:
            f.write(data)
        target = os.path.join(self.tmp.name, "out.bin")
        self.assertEqual(atomic.copy(source, target), hashlib.sha256(data).hexdigest())
        with open(target, "rb") as f:
            self.assertEqual(f.read(), data)


class JsonBytes(unittest.TestCase):
    def test_json_is_utf8_with_lf_endings_and_a_final_newline(self):
        raw = atomic.json_bytes({"title": "THE CHASE—FIRST DAY", "n": [1, 2]})
        self.assertEqual(raw.decode("utf-8"),
                         '{\n  "title": "THE CHASE—FIRST DAY",\n  "n": [\n    1,\n    2\n  ]\n}\n')


if __name__ == "__main__":
    unittest.main()
