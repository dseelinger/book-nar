import array
import contextlib
import io
import json
import os
import sys
import tempfile
import types
import unittest
import wave
from unittest import mock

from booknar import atomic, casting, cli, design, engine, jobs, narration, narrator, passage, recording, web
from tests.unit.test_cast import wav
from tests.unit.test_design import DESCRIPTION, LINE
from tests.unit.test_jobs import write_book
from tests.unit.test_web import FakeRunner, headers

SPEECH, PAUSE = -20.0, -90.0


def run(levels, from_beginning):
    """`(start, end)` in seconds of the passage of `levels`, a list of `(level, seconds)`."""
    found = passage.Passage(from_beginning)
    for level, seconds in levels:
        for _ in range(passage.frames(seconds)):
            if found.feed(level):
                break
    start, end = found.result()
    return start * passage.FRAME_S, end * passage.FRAME_S


def spoken(seconds, gap=0.2, word=1.0):
    """Speech for `seconds`, with a gap of `gap` after each `word` seconds of it."""
    out, left = [], passage.frames(seconds)
    while left > 0:
        out.append((SPEECH, min(passage.frames(word), left) * passage.FRAME_S))
        left -= passage.frames(word)
        if left > 0:
            out.append((PAUSE, gap))
            left -= passage.frames(gap)
    return out


class Rule(unittest.TestCase):
    """Where a sample's passage starts and ends."""

    def assertSeconds(self, found, wanted):
        self.assertEqual(tuple(round(x, 2) for x in found), wanted)

    def test_a_start_in_mid_speech_waits_for_the_first_pause_and_ends_at_a_pause_after_fifteen_seconds(self):
        levels = [(SPEECH, 2.0), (PAUSE, 0.2), (SPEECH, 1.0), (PAUSE, 0.4)] + spoken(16.0) \
            + [(PAUSE, 0.4)] + spoken(1.0) + [(PAUSE, 0.6)] + spoken(10.0)
        # Speech resumes at 3.6 s, after a 0.4 s pause; the 0.2 s gap before it is not one.
        # 16 s of speech with short gaps reaches 15 s; the 0.4 s pause is too short; the 0.6 s one ends it.
        self.assertSeconds(run(levels, from_beginning=False), (3.48, 3.6 + 16.0 + 0.4 + 1.0 + 0.5))

    def test_a_start_at_the_beginning_begins_at_the_first_speech(self):
        levels = [(PAUSE, 1.0)] + spoken(16.0) + [(PAUSE, 1.0)]
        self.assertSeconds(run(levels, from_beginning=True), (0.88, 17.5))
        self.assertSeconds(run([(SPEECH, 16.0), (PAUSE, 1.0)], from_beginning=True), (0.0, 16.5))

    def test_a_start_in_silence_begins_at_the_first_speech_after_it(self):
        self.assertSeconds(run([(PAUSE, 60.0)] + spoken(16.0) + [(PAUSE, 1.0)], from_beginning=False),
                           (59.88, 76.5))

    def test_speech_with_no_pause_ends_at_thirty_seconds(self):
        self.assertSeconds(run([(SPEECH, 45.0)], from_beginning=True), (0.0, 30.0))
        self.assertSeconds(run([(PAUSE, 0.5), (SPEECH, 45.0)], from_beginning=False), (0.38, 30.38))

    def test_a_recording_that_ends_with_ten_seconds_of_speech_gives_a_passage_without_its_last_silence(self):
        self.assertSeconds(run(spoken(11.8) + [(PAUSE, 3.0)], from_beginning=True), (0.0, 12.3))
        self.assertSeconds(run(spoken(11.8), from_beginning=True), (0.0, 11.8))

    def test_too_little_speech_is_refused_with_how_much_was_found(self):
        with self.assertRaises(passage.NoPassage) as caught:
            run(spoken(8.0) + [(PAUSE, 3.0)], from_beginning=True)
        self.assertEqual(caught.exception.speech_s, 8.0)
        self.assertIn("found 8.0 s of speech; a sample needs at least 10 s", str(caught.exception))
        with self.assertRaises(passage.NoPassage) as caught:
            run([(PAUSE, 20.0)], from_beginning=True)
        self.assertEqual(str(caught.exception), "found no speech")
        with self.assertRaises(passage.NoPassage) as caught:
            run([(SPEECH, 20.0)], from_beginning=False)
        self.assertIn("found no pause", str(caught.exception))

    def test_long_pauses_within_thirty_seconds_leave_too_little_speech(self):
        levels = [(PAUSE, 0.5)] + [(SPEECH, 0.8), (PAUSE, 2.2)] * 12
        with self.assertRaises(passage.NoPassage) as caught:
            run(levels, from_beginning=False)
        self.assertEqual(caught.exception.speech_s, 8.0)

    def test_a_frame_more_than_25_db_below_the_loud_frames_is_not_speech(self):
        # Speech at -20 dB, then 1 s at -50 dB: a pause, though it is above -60 dB.
        levels = spoken(16.0) + [(-50.0, 1.0)] + spoken(5.0)
        self.assertSeconds(run(levels, from_beginning=True), (0.0, 16.5))
        # Quiet speech at -50 dB alone is speech.
        self.assertSeconds(run([(-50.0, 16.0), (PAUSE, 1.0)], from_beginning=True), (0.0, 16.5))

    def test_levels_are_measured_per_ten_milliseconds_of_sixteen_bit_samples(self):
        loud = array.array("h", [16384, -16384] * 120)
        found = list(passage.levels(loud + array.array("h", [0] * 240) + array.array("h", [5] * 100), 24000))
        self.assertEqual(len(found), 2)
        self.assertAlmostEqual(found[0], -6.02, places=2)
        self.assertLess(found[1], -170)


def pcm_of(levels, rate=recording.SAMPLE_RATE):
    """16-bit samples whose 10 ms frames have the levels of `levels`, a list of `(level, seconds)`."""
    out = array.array("h")
    for level, seconds in levels:
        amplitude = round(10 ** (level / 20) * passage.FULL_SCALE)
        out.extend([amplitude, -amplitude] * (round(seconds * rate) // 2))
    return out


class Recording(unittest.TestCase):
    def test_the_sample_is_the_passages_samples(self):
        pcm = pcm_of([(PAUSE, 1.0), (SPEECH, 16.0), (PAUSE, 1.0)])
        clip = recording.sample(pcm, 0)
        self.assertEqual(len(clip), round(16.62 * recording.SAMPLE_RATE))
        self.assertEqual(clip.tolist(), pcm[round(0.88 * 24000):round(17.5 * 24000)].tolist())

    def test_a_file_with_no_sound_after_the_start_is_refused_naming_the_time(self):
        with self.assertRaisesRegex(recording.RecordingError, "no sound after 1:01:05"):
            recording.sample(array.array("h"), 3665.2)
        with self.assertRaisesRegex(recording.RecordingError, "from 2:05, found 3.0 s of speech"):
            recording.sample(pcm_of([(PAUSE, 1.0), (SPEECH, 3.0), (PAUSE, 1.0)]), 125)

    def test_ffmpeg_decodes_the_first_audio_stream_from_the_start_for_at_most_two_minutes(self):
        self.assertEqual(recording.decode_args("in.mp3", 83.5),
                         ["-ss", "83.500", "-t", "120", "-i", "in.mp3", "-map", "0:a:0", "-ac", "1", "-ar", "24000",
                          "-f", "s16le", "-"])


class Upload(unittest.TestCase):
    """`POST /api/voice/sample`."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.join(self.tmp.name, "books")
        self.book_dir = os.path.join(self.root, "moby-dick")
        write_book(self.book_dir)
        self.decoded = []
        self.pcm = pcm_of([(PAUSE, 1.0), (SPEECH, 16.0), (PAUSE, 1.0)])
        self.runner = FakeRunner(jobs.Queue(self.root, folder=os.path.join(self.tmp.name, "state")))
        self.api = web.Api(self.runner, decoder=self.decode)

    def decode(self, path, start_s, name):
        with open(path, "rb") as f:
            self.decoded.append((os.path.basename(path), f.read(), start_s, name))
        return self.pcm

    def send(self, query, body=b"sound bytes", content_type="application/octet-stream", length=None):
        fields = {"Host": "127.0.0.1:8470", "Content-Type": content_type,
                  "Content-Length": str(len(body) if length is None else length)}
        status, kind, reply, _ = self.api.handle("POST", f"/api/voice/sample?{query}", headers(**fields), body)
        return status, json.loads(reply) if kind == "application/json" else reply.decode()

    def call(self, method, target, body=None):
        fields = {"Host": "127.0.0.1:8470"}
        data = b""
        if method != "GET":
            fields["Content-Type"] = "application/json"
            data = json.dumps(body or {}).encode()
        status, kind, reply, _ = self.api.handle(method, target, headers(**fields), data)
        return status, json.loads(reply) if kind == "application/json" else reply.decode()

    def test_a_sample_made_while_a_design_job_is_queued_takes_a_seed_no_job_uses(self):
        status, job = self.call("POST", "/api/voice/design", {"book": "moby-dick", "description": DESCRIPTION,
                                                              "ref_text": LINE, "language": "English"})
        self.assertEqual((status, job["seeds"]), (201, [1, 2, 3]))
        written = []
        real_bytes, real_json = atomic.write_bytes, atomic.write_json

        def write_bytes(path, *args, **kwargs):
            written.append(os.path.basename(path))
            return real_bytes(path, *args, **kwargs)

        def write_json(path, *args, **kwargs):
            written.append(os.path.basename(path))
            return real_json(path, *args, **kwargs)

        with mock.patch.object(atomic, "write_bytes", write_bytes), mock.patch.object(atomic, "write_json", write_json):
            status, record = self.send("book=moby-dick&name=C%3A%5Cfolder%5Cdracula+01.mp3&start=83.4")
        self.assertEqual(status, 201, record)
        self.assertEqual(list(dict.fromkeys(n for n in written if n.startswith("4."))), ["4.wav", "4.json"])
        self.assertEqual(self.decoded, [("sound.mp3", b"sound bytes", 83.4, "dracula 01.mp3")])
        self.assertEqual({k: record[k] for k in ("seed", "description", "ref_text", "model", "file", "start_s")},
                         {"seed": 4, "description": "dracula 01.mp3 at 1:23", "ref_text": "", "model": "",
                          "file": "dracula 01.mp3", "start_s": 83.4})
        self.assertNotIn("character", record)
        self.assertEqual(design.read(self.book_dir, 4), record)
        with wave.open(design.wav_path(self.book_dir, 4), "rb") as w:
            self.assertEqual((w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()),
                             (1, 2, 24000, round(16.62 * 24000)))
        self.assertEqual(sorted(os.listdir(self.root)), ["moby-dick"])
        status, again = self.call("POST", "/api/voice/design", {"book": "moby-dick", "description": DESCRIPTION,
                                                                "ref_text": LINE, "language": "English"})
        self.assertEqual(again["seeds"], [5, 6, 7])

    def test_the_voice_page_lists_the_sample_with_its_file_and_time(self):
        self.send("book=moby-dick&name=reader.flac&start=0")
        status, view = self.call("GET", "/api/voice/moby-dick")
        (row,) = view["candidates"]
        self.assertEqual((row["seed"], row["file"], row["start_s"], row["duration_s"], row["ref_text"]),
                         (1, "reader.flac", 0.0, 16.62, ""))

    def test_a_sample_chosen_for_the_narrator_is_narrated_without_words(self):
        self.send("book=moby-dick&name=reader.m4a&start=0")
        status, reply = self.call("POST", "/api/voice/choose", {"book": "moby-dick", "seed": 1})
        self.assertEqual(status, 200, reply)
        record, clip = narration.load_narrator(self.book_dir)
        self.assertEqual((record["ref_text"], record["model"], record["description"]), ("", "", "reader.m4a at 0:00"))
        self.assertEqual(record["narrator_hash"], narrator.narrator_hash(design.read(self.book_dir, 1)["wav_sha256"], ""))
        voices = narration.load_voices(self.book_dir, [record], record, clip)
        self.assertEqual(voices[record["narrator_hash"]].ref_text, "")

    def test_a_sample_made_for_a_character_is_listed_for_it_and_given_to_it(self):
        from booknar import cast
        cast.add_character(self.book_dir, "Ahab")
        status, record = self.send("book=moby-dick&name=ahab.wav&start=12&character=k1")
        self.assertEqual((status, record["character"]), (201, "k1"))
        self.assertEqual(self.call("GET", "/api/voice/moby-dick")[1]["candidates"], [])
        (row,) = self.call("GET", "/api/voice/moby-dick?character=k1")[1]["candidates"]
        self.assertEqual((row["seed"], row["file"], row["start_s"]), (1, "ahab.wav", 12.0))
        given, count = casting.give_sample(self.book_dir, "k1", 1)
        self.assertEqual((given, count), (True, 0))
        voice = cast.character(cast.read(self.book_dir), "k1")["voices"][0]["voice"]
        self.assertEqual(cast.read_voice(self.book_dir, voice)["ref_text"], "")
        self.assertEqual(self.send("book=moby-dick&name=ahab.wav&start=0&character=k9")[0], 404)

    def test_too_little_speech_is_refused_and_leaves_nothing(self):
        self.pcm = pcm_of([(PAUSE, 1.0), (SPEECH, 6.0), (PAUSE, 1.0)])
        status, message = self.send("book=moby-dick&name=a.ogg&start=65")
        self.assertEqual(status, 400)
        self.assertIn("from 1:05, found 6.0 s of speech; a sample needs at least 10 s", message)
        self.assertEqual(design.used_seeds(self.book_dir), set())
        self.assertEqual(os.listdir(self.root), ["moby-dick"])

    def test_refused_uploads_are_refused_before_the_file_is_read(self):
        for query, length, wanted in (("book=moby-dick&name=a.txt&start=0", None, 400),
                                      ("book=moby-dick&name=a&start=0", None, 400),
                                      ("book=nobody&name=a.mp3&start=0", None, 404),
                                      ("book=moby-dick&name=a.mp3&start=-1", None, 400),
                                      ("book=moby-dick&name=a.mp3&start=nan", None, 400),
                                      ("book=moby-dick&name=a.mp3&start=1e9", None, 400),
                                      ("book=moby-dick&name=a.opus&start=0", recording.MAX_BYTES + 1, 413)):
            with self.subTest(query=query):
                self.assertEqual(self.send(query, length=length)[0], wanted)
        self.assertEqual(self.send("book=moby-dick&name=a.mp3&start=0", content_type="application/json")[0], 415)
        self.assertEqual(self.decoded, [])
        self.assertEqual(os.listdir(self.root), ["moby-dick"])

    def test_a_file_ffmpeg_cannot_read_is_refused_with_its_message(self):
        def fail(path, start_s, name):
            raise recording.RecordingError(f"{name}: ffmpeg could not read the file: Invalid data")

        self.api.decoder = fail
        status, message = self.send("book=moby-dick&name=a.mp3&start=0")
        self.assertEqual(status, 400)
        self.assertIn("a.mp3: ffmpeg could not read the file", message)
        self.assertEqual(os.listdir(self.root), ["moby-dick"])

    def test_the_upload_may_send_more_than_the_usual_limit(self):
        api = mock.Mock()
        api.handle.side_effect = lambda *args, **kwargs: web.text(200, "")
        handler = web.handler(api).__new__(web.handler(api))
        handler.path = "/api/voice/sample?name=a.mp3"
        handler.headers = headers(Content_Length=str(web.MAX_BODY + 1))
        handler.rfile = io.BytesIO(b"x" * 8)
        status = []
        handler.reply = lambda *args: status.append(args[0])
        handler.dispatch("POST")
        self.assertEqual((status, api.handle.call_args[0][3] is handler.rfile, handler.rfile.tell()), ([200], True, 0))


class Words(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.book_dir = os.path.join(self.tmp.name, "book")
        write_book(self.book_dir)

    def test_voice_import_still_refuses_an_empty_reference_text(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            code = cli.main(["voice", "import", "--book", self.book_dir, "--wav", wav(self.tmp.name, "a.wav"),
                             "--ref-text", " ", "--description", "d", "--seed", "1", "--model", "m"])
        self.assertEqual(code, 1)
        self.assertIn("the reference text is empty", err.getvalue())
        self.assertFalse(os.path.exists(os.path.join(self.book_dir, narrator.FOLDER)))

    def test_a_voice_of_blank_words_is_refused_but_one_of_no_words_is_not(self):
        with self.assertRaises(narrator.NarratorError):
            narrator.import_voice(self.book_dir, wav(self.tmp.name, "a.wav"), ref_text="  ", description="d",
                                  seed=None, model="")
        record = narrator.import_voice(self.book_dir, wav(self.tmp.name, "a.wav"), ref_text="", description="d",
                                       seed=None, model="")
        self.assertEqual(record["ref_text"], "")

    def test_the_engine_clones_a_voice_without_words_from_its_speaker_embedding_alone(self):
        model = mock.Mock()
        model.create_voice_clone_prompt.side_effect = lambda **kw: [kw]
        fake = types.ModuleType("soundfile")
        fake.read = lambda path, dtype: ([0.0], 24000)
        qwen = engine.QwenEngine(model, torch=None)
        with mock.patch.dict(sys.modules, {"soundfile": fake}):
            without = qwen.prompt(engine.Voice("a", "a.wav", ""))
            words = qwen.prompt(engine.Voice("b", "b.wav", "Some words."))
        self.assertEqual((without["ref_text"], without["x_vector_only_mode"]), (None, True))
        self.assertEqual((words["ref_text"], words["x_vector_only_mode"]), ("Some words.", False))


if __name__ == "__main__":
    unittest.main()
