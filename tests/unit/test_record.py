import array
import contextlib
import io
import json
import os
import tempfile
import threading
import time
import unittest
from unittest import mock

from booknar import cast, design, jobs, passage, record, web
from tests.unit.test_jobs import write_book
from tests.unit.test_serve import FakeRunner as ServeRunner, FakeServer
from tests.unit.test_web import FakeRunner, headers

RATE = 1000  # samples per second, so 10 ms is 10 samples
LOUD, QUIET = 0.1, None  # a packet's amplitude; None is a packet Windows marks silent
PACKET_S = 0.1
DEVICE = "Speakers (Test Audio)"


def stereo(amplitude, frames):
    """`frames` stereo frames whose mix to mono is `amplitude`."""
    return array.array("f", [amplitude * 2, 0.0] * frames).tobytes()


def packets(stretches, at=0.0):
    """Packets of `PACKET_S` for `stretches`, a list of `(amplitude, seconds)`; amplitude "gap" sends
    nothing for that time, as Windows does while nothing plays."""
    out = []
    frames = round(PACKET_S * RATE)
    for amplitude, seconds in stretches:
        for _ in range(round(seconds / PACKET_S)):
            if amplitude != "gap":
                out.append((round(at, 6), frames, None if amplitude is None else stereo(amplitude, frames)))
            at += PACKET_S
    return out


def spoken(seconds, gap=0.2, word=1.0):
    """Speech for `seconds`, with a gap of `gap` after each `word` seconds of it."""
    out, left = [], seconds
    while left > 1e-9:
        out.append((LOUD, min(word, left)))
        left -= word
        if left > 1e-9:
            out.append((0.0, gap))
            left -= gap
    return out


class FakeSource:
    """Gives one second of its packets at each poll."""

    def __init__(self, sent=(), *, fail_after=None, float32=True, bits=32):
        self.name, self.rate, self.channels, self.bits, self.float32 = DEVICE, RATE, 2, bits, float32
        self.sent = list(sent)
        self.fail_after = fail_after
        self.polls = 0
        self.polled = threading.Event()
        self.started = self.closed = False

    def start(self):
        self.started = True

    def packets(self):
        self.polls += 1
        self.polled.set()
        if self.fail_after is not None and self.polls > self.fail_after:
            raise OSError("the output device went away")
        batch, self.sent = self.sent[:10], self.sent[10:]
        return batch

    def close(self):
        self.closed = True


class Clock:
    def __init__(self):
        self.t = 0.0

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds


class Recording(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.join(tmp.name, "books")
        self.book_dir = os.path.join(self.root, "moby-dick")
        write_book(self.book_dir)
        self.api = web.Api(FakeRunner(jobs.Queue(self.root)))
        self.converted = []
        self.source = FakeSource()
        self.clock = Clock()
        self.use(self.source)

    def use(self, source, *, clock=True, convert=None):
        self.source = source

        def opened():
            if isinstance(source, Exception):
                raise source
            return source

        timing = {"now": self.clock.now, "sleep": self.clock.sleep} if clock else {"sleep": lambda s: time.sleep(0.005)}
        self.api.recorder = record.Recorder(opened, convert or self.convert, self.api.make_recorded, **timing)

    def convert(self, samples, rate):
        self.converted.append((len(samples), rate))
        return array.array("h", [1000] * (len(samples) * 24 // 10))

    def call(self, method, path, body=None, local=True):
        status, kind, data, _ = self.api.handle(
            method, path, headers(Host="127.0.0.1:8470", Content_Type="application/json"),
            json.dumps(body or {}).encode(), local=local)
        return status, json.loads(data) if kind.startswith("application/json") else data.decode().strip()

    def record(self, body=None):
        status, reply = self.call("POST", "/api/record", body or {"book": "moby-dick"})
        self.assertEqual(status, 202, reply)
        self.api.recorder.wait(10)
        return self.call("GET", "/api/record")[1]

    def candidates(self):
        return design.view(self.book_dir)["candidates"]

    def test_a_recording_ends_by_itself_at_a_pause_after_fifteen_seconds_and_becomes_a_sample(self):
        self.source.sent = packets([(QUIET, 1.0)] + spoken(16.0) + [(QUIET, 1.0)] + spoken(20.0))
        status = self.record()
        self.assertEqual((status["state"], status["device"], status["available"]), ("done", DEVICE, True))
        self.assertGreaterEqual(status["speech_s"], 15.0)
        self.assertEqual(self.converted, [(round((17.5 - 0.88) * RATE), RATE)])
        self.assertTrue(self.source.closed)
        (row,) = self.candidates()
        stored = design.read(self.book_dir, status["seed"])
        self.assertEqual((row["seed"], stored["ref_text"], stored["model"]), (status["seed"], "", ""))
        self.assertTrue(stored["description"].startswith("Recorded from Windows, "), stored["description"])
        self.assertNotIn("file", stored)
        self.assertNotIn("character", stored)

    def test_a_minute_of_silence_first_is_not_counted_whether_windows_sends_silent_packets_or_none(self):
        for first in (QUIET, "gap"):
            with self.subTest(first=first):
                self.converted = []
                self.use(FakeSource(packets([(first, 60.0)] + spoken(16.0) + [(QUIET, 1.0)])))
                self.assertEqual(self.record()["state"], "done")
                self.assertEqual(self.converted, [(round((76.5 - 59.88) * RATE), RATE)])

    def test_a_recording_for_a_character_is_listed_for_it(self):
        cast.add_character(self.book_dir, "Ahab")
        self.source.sent = packets([(QUIET, 1.0)] + spoken(16.0) + [(QUIET, 1.0)])
        status = self.record({"book": "moby-dick", "character": "k1"})
        self.assertEqual(design.read(self.book_dir, status["seed"])["character"], "k1")
        self.assertEqual(self.call("POST", "/api/record", {"book": "moby-dick", "character": "k9"})[0], 404)

    def test_a_cancel_ends_the_recording_and_leaves_no_sample(self):
        self.use(FakeSource(), clock=False)
        self.assertEqual(self.call("POST", "/api/record", {"book": "moby-dick"})[0], 202)
        self.assertTrue(self.source.polled.wait(10))
        self.assertEqual(self.call("GET", "/api/record")[1]["state"], "recording")
        self.assertEqual(self.call("POST", "/api/record/cancel")[0], 200)
        self.api.recorder.wait(10)
        self.assertEqual(self.call("GET", "/api/record")[1]["state"], "cancelled")
        self.assertTrue(self.source.closed)
        self.assertEqual((self.candidates(), self.converted), ([], []))

    def test_a_cancel_during_the_conversion_still_leaves_no_sample(self):
        def convert(samples, rate):
            self.api.recorder.cancel()
            return self.convert(samples, rate)

        self.use(FakeSource(packets([(QUIET, 1.0)] + spoken(16.0) + [(QUIET, 1.0)])), convert=convert)
        self.assertEqual(self.record()["state"], "cancelled")
        self.assertEqual(self.candidates(), [])

    def test_quitting_the_server_ends_the_recording_and_leaves_no_sample(self):
        self.use(FakeSource(), clock=False)
        self.call("POST", "/api/record", {"book": "moby-dick"})
        self.assertTrue(self.source.polled.wait(10))
        self.api.recorder.stop()
        self.assertEqual(self.call("GET", "/api/record")[1]["state"], "cancelled")
        self.assertEqual(self.candidates(), [])

    def test_serve_stops_the_recorder_when_it_exits(self):
        books = os.path.join(os.path.dirname(self.root), "served")
        os.makedirs(books)
        with mock.patch.object(record.Recorder, "stop") as stop, contextlib.redirect_stdout(io.StringIO()):
            web.serve("127.0.0.1", 8470, books=books, state=books + "-state", server_class=FakeServer,
                      runner_class=ServeRunner,
                          card_check=lambda: (None, None))
        stop.assert_called_once_with()

    def test_two_minutes_without_enough_speech_stop_with_how_much_was_heard_and_no_sample(self):
        self.source.sent = packets([(QUIET, 1.0)] + spoken(5.0))
        status = self.record()
        self.assertEqual((status["state"], status["message"]),
                         ("failed", "heard 5.0 s of speech in 2 minutes; a sample needs 15 s"))
        self.assertGreaterEqual(self.clock.t, record.LIMIT_S)
        self.assertEqual((self.candidates(), self.converted), ([], []))

    def test_a_passage_with_too_little_speech_in_thirty_seconds_makes_no_sample(self):
        self.source.sent = packets([(QUIET, 1.0)] + [(LOUD, 0.1), (0.0, 0.4)] * 80)
        status = self.record()
        self.assertEqual(status["state"], "failed")
        self.assertIn("a sample needs at least 10 s", status["message"])
        self.assertEqual(self.candidates(), [])

    def test_a_second_request_is_refused_while_one_records(self):
        self.use(FakeSource(), clock=False)
        self.call("POST", "/api/record", {"book": "moby-dick"})
        self.addCleanup(self.api.recorder.stop)
        status, message = self.call("POST", "/api/record", {"book": "moby-dick"})
        self.assertEqual((status, message), (409, "a recording is already running; cancel it or wait for it to end"))

    def test_a_request_from_another_device_is_refused_and_not_offered_record(self):
        for path in ("/api/record", "/api/record/cancel"):
            self.assertEqual(self.call("POST", path, {"book": "moby-dick"}, local=False),
                             (403, "a voice can be recorded only on the PC that runs book-nar"))
        self.assertEqual(self.call("GET", "/api/record", local=False), (200, {"available": False}))
        self.assertEqual(self.source.polls, 0)

    def test_a_request_is_from_this_pc_when_its_client_address_is_the_one_it_connected_to(self):
        self.assertTrue(web.same_address("127.0.0.1", "127.0.0.1"))
        self.assertTrue(web.same_address("192.168.1.5", "192.168.1.5"))
        self.assertTrue(web.same_address("::ffff:192.168.1.5", "192.168.1.5"))
        self.assertTrue(web.same_address("fe80::1%3", "fe80::1%3"))
        self.assertFalse(web.same_address("192.168.1.7", "192.168.1.5"))
        self.assertFalse(web.same_address("127.0.0.1", "192.168.1.5"))
        self.assertFalse(web.same_address("", "127.0.0.1"))

    def test_the_handler_tells_the_api_whether_the_client_address_is_the_one_it_connected_to(self):
        for client, wanted in (("192.168.1.7", False), ("192.168.1.5", True)):
            api = mock.Mock()
            api.handle.side_effect = lambda *args, **kwargs: web.text(200, "")
            handler = web.handler(api).__new__(web.handler(api))
            handler.path, handler.headers = "/api/record", headers(Host="192.168.1.5:8470")
            handler.client_address = (client, 50000)
            handler.connection = mock.Mock(getsockname=lambda: ("192.168.1.5", 8470))
            handler.reply = lambda *args: None
            handler.dispatch("GET")
            self.assertIs(api.handle.call_args.kwargs["local"], wanted, client)

    def test_off_windows_record_is_not_offered_and_refused(self):
        self.api.recorder.supported = False
        self.assertEqual(self.call("GET", "/api/record"), (200, {"available": False}))
        self.assertEqual(self.call("POST", "/api/record", {"book": "moby-dick"})[0], 400)

    def test_a_device_that_fails_ends_the_recording_with_a_message_and_the_server_keeps_answering(self):
        cases = [(OSError("Windows has no output device"), "Windows has no output device"),
                 (FakeSource(packets(spoken(5.0)), fail_after=2), "the output device went away"),
                 (FakeSource(float32=False, bits=16), f"{DEVICE} gives 16-bit samples; book-nar records only 32-bit float")]
        for source, message in cases:
            with self.subTest(message=message):
                self.use(source)
                status = self.record()
                self.assertEqual((status["state"], status["message"]), ("failed", message))
                if isinstance(source, FakeSource):
                    self.assertTrue(source.closed)
        self.assertEqual(self.candidates(), [])
        self.assertEqual(self.call("GET", "/api/record")[0], 200)


class Description(unittest.TestCase):
    def test_a_recorded_sample_is_described_with_the_local_date_and_time(self):
        evening = time.mktime((2026, 12, 17, 20, 15, 0, 0, 0, -1))
        self.assertEqual(design.recorded_description(evening), "Recorded from Windows, December 17, 2026, 8:15 PM")
        morning = time.mktime((2026, 1, 5, 0, 7, 0, 0, 0, -1))
        self.assertEqual(design.recorded_description(morning), "Recorded from Windows, January 5, 2026, 12:07 AM")


class Take(unittest.TestCase):
    def test_stereo_is_mixed_to_mono_and_a_late_packet_is_preceded_by_silence(self):
        take = record.Take(RATE, 2)
        take.add(0.0, 10, array.array("f", [0.4, 0.2] * 10).tobytes())
        take.add(0.05, 10, None)
        self.assertEqual(len(take.mono), 60)
        self.assertAlmostEqual(take.mono[0], 0.3, places=6)
        self.assertEqual((take.mono[10], take.fed), (0.0, 6))


if __name__ == "__main__":
    unittest.main()
