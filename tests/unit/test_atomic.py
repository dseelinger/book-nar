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


def produce_bytes(path, data):
    def make(temp):
        with open(temp, "wb") as f:
            f.write(data)

    atomic.produce(path, make)


class RefusedRename(unittest.TestCase):
    WRITERS = (atomic.write_bytes, produce_bytes)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "manifest.json")

    def assert_alone_with(self, data):
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), data)
        self.assertEqual(os.listdir(self.tmp.name), ["manifest.json"])

    def write_refused(self, writer, times, error):
        """Writes b"new" over b"previous" with a rename that raises `error` for its first `times`
        calls, on a fake clock. Returns what the write raised, the calls and each sleep's seconds."""
        atomic.write_bytes(self.path, b"previous")
        real, calls, sleeps = os.replace, [], []

        def replace(src, dst):
            calls.append(dst)
            if len(calls) > 1000:
                raise AssertionError("the rename is still being retried")
            if len(calls) <= times:
                raise error
            real(src, dst)

        raised = None
        with mock.patch("booknar.atomic.os.replace", side_effect=replace), \
                mock.patch.object(atomic, "_monotonic", lambda: 100.0 + sum(sleeps)), \
                mock.patch.object(atomic, "_sleep", sleeps.append):
            try:
                writer(self.path, b"new")
            except OSError as e:
                raised = e
        return raised, len(calls), sleeps

    def test_a_rename_refused_twice_then_allowed_leaves_the_new_file_and_no_temporary_file(self):
        for writer in self.WRITERS:
            with self.subTest(writer=writer.__name__):
                raised, calls, sleeps = self.write_refused(writer, 2, PermissionError(13, "Access is denied"))
                self.assertIsNone(raised)
                self.assertEqual((calls, len(sleeps)), (3, 2))
                self.assert_alone_with(b"new")

    def test_a_rename_refused_for_5_seconds_raises_and_leaves_only_the_previous_file(self):
        for writer in self.WRITERS:
            with self.subTest(writer=writer.__name__):
                error = PermissionError(13, "Access is denied")
                raised, _, sleeps = self.write_refused(writer, 1000, error)
                self.assertIs(raised, error)
                self.assertAlmostEqual(sum(sleeps), 5.0, delta=0.1)
                self.assert_alone_with(b"previous")

    def test_any_other_error_from_the_rename_is_raised_at_once(self):
        for writer in self.WRITERS:
            with self.subTest(writer=writer.__name__):
                error = OSError(28, "No space left on device")
                raised, calls, sleeps = self.write_refused(writer, 1000, error)
                self.assertIs(raised, error)
                self.assertEqual((calls, sleeps), (1, []))
                self.assert_alone_with(b"previous")

    @unittest.skipUnless(os.name == "nt", "only Windows refuses to rename onto an open file")
    def test_a_reader_that_closes_during_the_retries_does_not_fail_the_write(self):
        for writer in self.WRITERS:
            with self.subTest(writer=writer.__name__):
                atomic.write_bytes(self.path, b"previous")
                real, refusals = os.replace, []
                with open(self.path, "rb") as reader:
                    def replace(src, dst):
                        try:
                            real(src, dst)
                        except PermissionError as e:
                            refusals.append(e)
                            reader.close()
                            raise

                    with mock.patch("booknar.atomic.os.replace", side_effect=replace):
                        writer(self.path, b"new")
                self.assertGreaterEqual(len(refusals), 1)
                self.assert_alone_with(b"new")


class JsonBytes(unittest.TestCase):
    def test_json_is_utf8_with_lf_endings_and_a_final_newline(self):
        raw = atomic.json_bytes({"title": "THE CHASE—FIRST DAY", "n": [1, 2]})
        self.assertEqual(raw.decode("utf-8"),
                         '{\n  "title": "THE CHASE—FIRST DAY",\n  "n": [\n    1,\n    2\n  ]\n}\n')


if __name__ == "__main__":
    unittest.main()
