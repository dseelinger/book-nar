"""A voice sample recorded from what Windows plays on the default output device, one recording at a time.

The recording runs on its own thread. Its packets are mixed to mono and fed to `passage` 10 ms at a
time, from the recording's start, with any time Windows sent no packets for filled with silence. It
stops by itself when the passage ends. The passage is converted to 24 kHz and made a sample; a
recording that is cancelled, that runs `LIMIT_S` without a passage, or whose passage has too little
speech makes none. Nothing recorded is written anywhere else.
"""

import array
import math
import sys
import threading
import time

from booknar import passage

LIMIT_S = 120
POLL_S = 0.02
GAP_S = 0.03  # a longer gap before a packet is filled with silence
TRIM_S = 5  # samples before a passage starts are dropped this many seconds at a time

IDLE, RECORDING, DONE, FAILED, CANCELLED = "idle", "recording", "done", "failed", "cancelled"


class Busy(RuntimeError):
    pass


class Take:
    """The packets of one recording, fed to a `passage.Passage` as they arrive."""

    def __init__(self, rate, channels):
        self.rate, self.channels = rate, channels
        self.size = round(rate * passage.FRAME_S)
        self.found = passage.Passage(from_beginning=False)
        self.mono = array.array("f")  # samples from `offset` on
        self.offset = 0
        self.fed = 0  # frames fed
        self.expected = 0.0  # where the next packet starts, in seconds from the start
        self.ended = False

    @property
    def speech_s(self):
        return self.found.speech_s

    def add(self, at_s, frames, data):
        """Takes a packet: `frames` frames at `at_s` seconds, as bytes of 32-bit floats, or None for
        silence. Returns True once the passage has ended."""
        if self.ended:
            return True
        if at_s - self.expected > GAP_S:
            self.mono.extend(array.array("f", bytes(4 * round((at_s - self.expected) * self.rate))))
        if data is None:
            self.mono.extend(array.array("f", bytes(4 * frames)))
        else:
            samples = array.array("f")
            samples.frombytes(data[:frames * self.channels * 4])
            if sys.byteorder == "big":
                samples.byteswap()
            if self.channels > 1:
                parts = [samples[c::self.channels] for c in range(self.channels)]
                samples = array.array("f", (sum(t) / self.channels for t in zip(*parts)))
            self.mono.extend(samples)
        self.expected = max(self.expected, at_s) + frames / self.rate
        return self._feed()

    def _feed(self):
        size = self.size
        while (self.fed + 1) * size <= self.offset + len(self.mono):
            at = self.fed * size - self.offset
            frame = self.mono[at:at + size]
            self.fed += 1
            if self.found.feed(20 * math.log10(math.sqrt(math.sumprod(frame, frame) / size) + 1e-9)):
                self.ended = True
                return True
        if self.found.start is None:
            # A passage starting at the next frame keeps the `LEAD_S` before it.
            keep = max(self.fed - passage.frames(passage.LEAD_S), 0) * size
            if keep - self.offset >= TRIM_S * self.rate:
                del self.mono[:keep - self.offset]
                self.offset = keep
        return False

    def clip(self):
        """The passage's mono samples. Raises passage.NoPassage."""
        start, end = self.found.result()
        return self.mono[start * self.size - self.offset:end * self.size - self.offset]


class Recorder:
    """Records on its own thread. `open_source()` opens the device on that thread (see `loopback`),
    `convert(samples, rate)` turns the passage into 24 kHz 16-bit samples, and `make(book, character,
    pcm)` makes the sample and returns its record."""

    def __init__(self, open_source, convert, make, *, supported=True, now=time.monotonic, sleep=time.sleep):
        self.open_source, self.convert, self.make = open_source, convert, make
        self.supported = supported
        self.now, self.sleep = now, sleep
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._thread = None
        self._status = {"state": IDLE}

    def status(self):
        """`state`, with `book`, `character`, `device`, `speech_s`, and `message` or `seed` once it ends."""
        with self._lock:
            return dict(self._status)

    def start(self, book, character):
        """Starts a recording for the book folder `book` and cast ID `character`, or the narrator.
        Raises Busy while one runs."""
        with self._lock:
            if self._status["state"] == RECORDING:
                raise Busy("a recording is already running; cancel it or wait for it to end")
            self._cancel.clear()
            self._status = {"state": RECORDING, "book": book, "character": character, "device": None,
                            "speech_s": 0.0}
            self._thread = threading.Thread(target=self._run, args=(book, character), name="record", daemon=True)
            self._thread.start()
            return dict(self._status)

    def cancel(self):
        """Ends the recording, leaving no sample."""
        with self._lock:
            self._cancel.set()
            return dict(self._status)

    def wait(self, timeout=None):
        """Waits for the recording's thread to end."""
        thread = self._thread
        if thread is not None:
            thread.join(timeout)

    def stop(self, timeout=10):
        """Cancels the recording and waits for its thread to end."""
        self.cancel()
        self.wait(timeout)

    def _end(self, state, **fields):
        with self._lock:
            self._status = dict(self._status, state=state, **fields)

    def _run(self, book, character):
        try:
            self._record(book, character)
        except Exception as e:
            self._end(FAILED, message=str(e) or type(e).__name__)

    def _record(self, book, character):
        try:
            source = self.open_source()
        except OSError as e:
            self._end(FAILED, message=str(e))
            return
        try:
            with self._lock:
                self._status["device"] = source.name
            if not source.float32:
                self._end(FAILED, message=f"{source.name} gives {source.bits}-bit samples; book-nar records "
                                          "only 32-bit float")
                return
            take = Take(source.rate, source.channels)
            began = self.now()
            source.start()
            while not self._cancel.is_set():
                ended = any(take.add(*packet) for packet in source.packets())
                with self._lock:
                    self._status["speech_s"] = take.speech_s
                if ended:
                    break
                if self.now() - began >= LIMIT_S:
                    self._end(FAILED, message=f"heard {take.speech_s:.1f} s of speech in {LIMIT_S // 60} minutes; "
                                              f"a sample needs {passage.TARGET_S} s")
                    return
                self.sleep(POLL_S)
            else:
                self._end(CANCELLED)
                return
        except OSError as e:
            self._end(FAILED, message=str(e))
            return
        finally:
            source.close()
        try:
            clip = take.clip()
        except passage.NoPassage as e:
            self._end(FAILED, message=str(e))
            return
        pcm = self.convert(clip, take.rate)
        with self._lock:
            # A cancel or a quit that came during the conversion still leaves no sample.
            if self._cancel.is_set():
                self._status = dict(self._status, state=CANCELLED)
                return
            record = self.make(book, character, pcm)
            self._status = dict(self._status, state=DONE, seed=record["seed"])
