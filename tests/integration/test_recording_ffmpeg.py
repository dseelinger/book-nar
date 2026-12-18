"""Makes voice samples from an MP3 with a cover picture, with the real ffmpeg, through the Voice page's
upload route."""

import json
import os
import subprocess
import tempfile
import unittest
import wave

from booknar import design, jobs, web
from tests.unit.test_jobs import write_book
from tests.unit.test_web import FakeRunner, headers

# A tone for 1 s then 0.2 s of silence, again and again, silent from 20 s to 21 s; 40 s long.
SOUND = "0.3*sin(2*PI*220*t)*gt(mod(t,1.2),0.2)*not(between(t,20,21))"


class FfmpegSample(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.join(tmp.name, "books")
        self.book_dir = os.path.join(self.root, "moby-dick")
        write_book(self.book_dir)
        sound, cover = os.path.join(tmp.name, "sound.wav"), os.path.join(tmp.name, "cover.png")
        self.mp3 = os.path.join(tmp.name, "reader.mp3")
        for args in (["-f", "lavfi", "-i", f"aevalsrc='{SOUND}':s=44100:d=40", sound],
                     ["-f", "lavfi", "-i", "color=c=red:s=64x64", "-frames:v", "1", cover],
                     ["-i", sound, "-i", cover, "-map", "0:a", "-map", "1:v", "-c:a", "libmp3lame", "-ac", "2",
                      "-c:v", "mjpeg", "-disposition:v", "attached_pic", "-id3v2_version", "3", self.mp3]):
            subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-y", *args], check=True)
        self.api = web.Api(FakeRunner(jobs.Queue(self.root)))

    def send(self, start):
        with open(self.mp3, "rb") as f:
            body = f.read()
        status, kind, reply, _ = self.api.handle(
            "POST", f"/api/voice/sample?book=moby-dick&name=reader.mp3&start={start}",
            headers(Host="127.0.0.1:8470", Content_Type="application/octet-stream", Content_Length=str(len(body))),
            body)
        self.assertEqual(status, 201, reply)
        return json.loads(reply)

    def clip_s(self, record):
        with wave.open(design.wav_path(self.book_dir, record["seed"]), "rb") as w:
            self.assertEqual((w.getnchannels(), w.getsampwidth(), w.getframerate()), (1, 2, 24000))
            return w.getnframes() / w.getframerate()

    def test_a_sample_from_the_start_ends_at_the_pause_after_fifteen_seconds(self):
        record = self.send(0)
        # From the first tone at 0.2 s, less 0.12 s, to the end of the tone at 20 s and 0.5 s of the pause.
        self.assertAlmostEqual(self.clip_s(record), 20.5 - 0.08, delta=0.1)
        self.assertEqual((record["ref_text"], record["description"]), ("", "reader.mp3 at 0:00"))

    def test_a_sample_from_mid_speech_starts_after_the_first_long_pause_and_ends_with_the_file(self):
        record = self.send(5.5)
        # The 0.2 s gaps are too short; the tone resumes at 21 s and the file ends at 40 s.
        self.assertAlmostEqual(self.clip_s(record), 40 - (21 - 0.12), delta=0.1)
        self.assertEqual(record["description"], "reader.mp3 at 0:05")
        self.assertEqual(sorted(os.listdir(self.root)), ["moby-dick"])


if __name__ == "__main__":
    unittest.main()
