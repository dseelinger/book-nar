"""Clip writers: one sentence's audio to a binary file object, peak-limited to 0.99, 16-bit PCM.

`FlacWriter` needs numpy and soundfile and imports them only when it writes. `WavWriter` is stdlib.
"""

import array
import sys
import wave

PEAK = 0.99


class FlacWriter:
    extension = "flac"

    def write(self, f, audio, sample_rate):
        import numpy as np
        import soundfile as sf
        audio = np.asarray(audio, dtype=np.float32).reshape(-1)
        peak = float(np.max(np.abs(audio))) if audio.size else 0.0
        if peak > PEAK:
            audio = audio * (PEAK / peak)
        sf.write(f, audio, sample_rate, format="FLAC", subtype="PCM_16")


class WavWriter:
    extension = "wav"

    def write(self, f, audio, sample_rate):
        samples = [float(x) for x in audio]
        peak = max((abs(x) for x in samples), default=0.0)
        scale = PEAK / peak if peak > PEAK else 1.0
        pcm = array.array("h", (max(-32768, min(32767, round(x * scale * 32767))) for x in samples))
        if sys.byteorder == "big":
            pcm.byteswap()
        with wave.open(f, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sample_rate)
            w.writeframes(pcm.tobytes())
