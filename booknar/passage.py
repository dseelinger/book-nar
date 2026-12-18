"""The passage of a recording to make a voice sample from, found one 10 ms frame at a time.

A frame is speech when its level is above -60 dB and within 25 dB of the 95th percentile of the
frames so far that are above -60 dB, this one included. A gap in speech shorter than 0.3 s counts as
speech. The passage starts where speech resumes after the first pause of 0.3 s, or at the first
speech when the recording is taken from its beginning, and keeps 0.12 s of the pause before it. It
ends at the first pause of 0.5 s after 15 s of speech, keeping that pause, and is never longer than
30 s. A passage that ends sooner, at 30 s or where the recording ends, needs 10 s of speech.
"""

import array
import bisect
import math
import sys

FRAME_S = 0.01
QUIET_DB = -60.0
MARGIN_DB = 25.0
PERCENTILE = 95
BRIDGE_S = 0.3
START_PAUSE_S = 0.3
END_PAUSE_S = 0.5
LEAD_S = 0.12
TARGET_S = 15
LEAST_S = 10
LONGEST_S = 30
FULL_SCALE = 32768


class NoPassage(ValueError):
    """No passage can be taken; `speech_s` is the speech found, in seconds."""

    def __init__(self, message, speech_s=0.0):
        super().__init__(message)
        self.speech_s = speech_s


def frames(seconds):
    return round(seconds / FRAME_S)


def levels(pcm, sample_rate):
    """The level in dB of each whole 10 ms frame of `pcm`, 16-bit samples as an `array("h")`."""
    size = round(sample_rate * FRAME_S)
    for at in range(0, len(pcm) - size + 1, size):
        frame = pcm[at:at + size]
        yield 20 * math.log10(math.sqrt(math.sumprod(frame, frame) / size) / FULL_SCALE + 1e-9)


class Passage:
    """Fed frame levels by `feed`, in order; `result()` gives the passage as frame indexes."""

    def __init__(self, from_beginning):
        """`from_beginning`: the recording is taken from its beginning, so the first speech starts the passage."""
        self.from_beginning = from_beginning
        self._loud = []  # the levels above QUIET_DB so far, sorted
        self._count = 0  # frames fed
        self._quiet = 0  # frames since the last speech
        self._heard = False
        self._spoken = 0  # speech frames in the passage, short gaps included
        self._last = None  # the frame after the passage's last speech frame
        self.start = None
        self.end = None

    def _threshold(self):
        loud = self._loud
        if not loud:
            return QUIET_DB
        rank = PERCENTILE / 100 * (len(loud) - 1)
        low = math.floor(rank)
        high = min(low + 1, len(loud) - 1)
        level = loud[low] + (loud[high] - loud[low]) * (rank - low)
        return max(level - MARGIN_DB, QUIET_DB)

    @property
    def speech_s(self):
        return round(self._spoken * FRAME_S, 2)

    def feed(self, level):
        """Takes the next frame's level in dB. Returns True once the passage has ended."""
        if self.end is not None:
            return True
        at = self._count
        self._count += 1
        if level > QUIET_DB:
            bisect.insort(self._loud, level)
        speech = level > self._threshold()
        if self.start is None:
            if speech and (self.from_beginning or self._quiet >= frames(START_PAUSE_S)):
                self.start = max(at - frames(LEAD_S), 0)
                self._spoken, self._quiet, self._last = 1, 0, at + 1
            else:
                self._heard = self._heard or speech
                self._quiet = 0 if speech else self._quiet + 1
            return False
        if speech:
            self._spoken += 1 + (self._quiet if self._quiet < frames(BRIDGE_S) else 0)
            self._quiet, self._last = 0, at + 1
        else:
            self._quiet += 1
        if self._spoken >= frames(TARGET_S) and self._quiet >= frames(END_PAUSE_S) \
                or self._count - self.start >= frames(LONGEST_S):
            self._close()
        return self.end is not None

    def _close(self):
        self.end = min(self._count, self._last + frames(END_PAUSE_S))

    def result(self):
        """`(start, end)`: the passage's first frame and the frame after its last, ending it at the
        frames fed so far when it has not ended. Raises NoPassage when there is none."""
        if self.start is None:
            if not self._heard:
                raise NoPassage("found no speech")
            raise NoPassage(f"found no pause of {START_PAUSE_S} s in the speech to start the sample at")
        if self.end is None:
            self._close()
        if self._spoken < frames(LEAST_S):
            raise NoPassage(f"found {self.speech_s:.1f} s of speech; a sample needs at least {LEAST_S} s",
                            self.speech_s)
        return self.start, self.end


def cut(pcm, sample_rate, from_beginning):
    """The passage of `pcm`, 16-bit mono samples as an `array("h")`, as a new array. Raises NoPassage."""
    found = Passage(from_beginning)
    for level in levels(pcm, sample_rate):
        if found.feed(level):
            break
    start, end = found.result()
    size = round(sample_rate * FRAME_S)
    return pcm[start * size:end * size]


def native(data):
    """`array("h")` of little-endian 16-bit `data`."""
    pcm = array.array("h")
    pcm.frombytes(data[:len(data) // 2 * 2])
    if sys.byteorder == "big":
        pcm.byteswap()
    return pcm
