"""Narrates the five split sentences of #34 from chapter 4 of A Tale of Two Cities with Qwen on the GPU,
narration in one voice and speech in another, and checks each clip's voice with the speaker encoder."""

import json
import os
import shutil
import tempfile
import unittest

from booknar import cast, clips, engine, guard, narration, narrator, parts

BOOKS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "books")
TALE = os.path.join(BOOKS, "a-tale-of-two-cities")
SPEECH = os.path.join(BOOKS, "dracula")
SPLIT = ["c004.p028.s002", "c004.p045.s001", "c004.p093.s001", "c004.p099.s001", "c004.p100.s001"]
QUOTATIONS = ["c004.p028.q1", "c004.p045.q1", "c004.p045.q2", "c004.p093.q1", "c004.p099.q1", "c004.p099.q2",
              "c004.p100.q1"]


def narrator_of(folder):
    with open(os.path.join(folder, narrator.FOLDER, narrator.FILE), encoding="utf-8") as f:
        record = json.load(f)
    return record, os.path.join(folder, narrator.FOLDER, record["wav"])


class QwenVoices(unittest.TestCase):
    speech_words = True  # whether the speech voice is given the words of its clip

    def setUp(self):
        if guard.elite_running():
            self.skipTest(f"{guard.ELITE} is running")
        for folder in (TALE, SPEECH):
            if not os.path.isfile(os.path.join(folder, narrator.FOLDER, narrator.FILE)):
                self.skipTest(f"{folder} has no narrator")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.book_dir = os.path.join(tmp.name, "tale")
        os.makedirs(self.book_dir)
        shutil.copy(os.path.join(TALE, "book.json"), self.book_dir)
        record, wav = narrator_of(TALE)
        self.voice = narrator.import_voice(self.book_dir, wav, ref_text=record["ref_text"], seed=record["seed"],
                                           description=record["description"], model=record["model"])
        speech, speech_wav = narrator_of(SPEECH)
        cast.add_character(self.book_dir, "Speaker")
        self.speech = cast.give_voice(self.book_dir, "k1", speech_wav,
                                      ref_text=speech["ref_text"] if self.speech_words else "",
                                      description=speech["description"], seed=speech["seed"], model=speech["model"])
        cast.set_speakers(self.book_dir, True)
        self.chapter = narration.load_book(self.book_dir)["chapters"][4]
        os.makedirs(os.path.join(self.book_dir, cast.SPEAKERS))
        with open(cast.speakers_path(self.book_dir, "c004"), "w", encoding="utf-8") as f:
            json.dump({"format": cast.SPEAKERS_FORMAT, "version": cast.SPEAKERS_VERSION, "chapter": "c004",
                       "chapter_sha": self.chapter["sha256"], "lines": {q: {"speaker": "Speaker"} for q in QUOTATIONS},
                       "narrators": []}, f)
        # Every other sentence of c004 is recorded as done, so the run makes only the quoted ones.
        work = os.path.join(narration.work_dir(self.book_dir), "c004")
        log = narration.JsonLines(os.path.join(work, narration.DONE))
        for s, wanted in parts.Resolver(self.book_dir, self.voice).chapter(self.chapter).sentences:
            if s["id"] in SPLIT or wanted[0].voice["narrator_hash"] != self.voice["narrator_hash"]:
                continue
            with open(os.path.join(work, f"{s['id']}.flac"), "wb"):
                pass
            log.append({"id": s["id"], **parts.stamp(wanted[0])})

    def test_the_split_sentences_of_34_are_narrated_in_parts_each_in_its_voice(self):
        import librosa
        import numpy as np
        import soundfile as sf
        opened = []

        def open_engine():
            opened.append(engine.QwenEngine.load(model_path=engine.BASE_MODEL))
            return opened[0]

        made = narration.narrate(self.book_dir, numbers={4}, batch=8, writer=clips.FlacWriter(),
                                 elite_running=guard.elite_running, open_engine=open_engine)
        work = os.path.join(narration.work_dir(self.book_dir), "c004")
        done = narration.read_done(os.path.join(work, narration.DONE))
        made_ids = sorted(pid for pid, r in done.items() if "seed" in r)
        self.assertEqual(made, len(made_ids))
        for sid in SPLIT:
            self.assertIn(f"{sid}.part2", made_ids)

        qwen = opened[0]
        model = qwen._model.model
        refs = {h: np.asarray(qwen._prompts[h].ref_spk_embedding.float().cpu()).ravel()
                for h in (self.voice["narrator_hash"], self.speech)}
        spk_sr = model.speaker_encoder_sample_rate

        def cos(a, b):
            return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b)))

        for pid in made_ids:
            record = done[pid]
            audio, sr = sf.read(os.path.join(work, f"{pid}.flac"), dtype="float32")
            self.assertEqual((sr, len(audio)), (24000, record["samples"]))
            if sr != spk_sr:
                audio = librosa.resample(y=audio, orig_sr=sr, target_sr=spk_sr)
            found = np.asarray(model.extract_speaker_embedding(audio=audio, sr=spk_sr).float().cpu()).ravel()
            closest = max(refs, key=lambda h: cos(found, refs[h]))
            self.assertEqual(closest, record["narrator_sha"], pid)


if __name__ == "__main__":
    unittest.main()
