"""A voice sample cut from a sound file: ffmpeg decodes at most 120 s of the file's first audio stream
from a start time, as 24 kHz mono 16-bit, and `passage` finds the stretch of speech to keep.
`resample` converts a clip recorded from Windows (see `record`) the same way.
"""

import array
import subprocess
import sys

from booknar import passage

EXTENSIONS = (".wav", ".mp3", ".flac", ".m4a", ".ogg", ".opus")
MAX_BYTES = 200 * 1024 * 1024
WINDOW_S = 120
SAMPLE_RATE = 24000
MAX_START_S = 100 * 3600


class RecordingError(ValueError):
    pass


def clock(seconds):
    """`seconds` as `m:ss`, or `h:mm:ss` from an hour, rounded down to the second."""
    whole = int(seconds)
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def check_start(start_s):
    """`start_s` as a float. Raises RecordingError unless it is a time in seconds from 0 to 100 hours."""
    if isinstance(start_s, bool) or not isinstance(start_s, (int, float)) or not 0 <= start_s <= MAX_START_S:
        raise RecordingError("the start time must be from 0:00 to 100 hours")
    return float(start_s)


def decode_args(path, start_s):
    return ["-ss", f"{start_s:.3f}", "-t", str(WINDOW_S), "-i", path, "-map", "0:a:0", "-ac", "1",
            "-ar", str(SAMPLE_RATE), "-f", "s16le", "-"]


def decode(path, start_s, *, name, ffmpeg="ffmpeg"):
    """At most `WINDOW_S` seconds of the file `path`, called `name`, from `start_s`, as an
    `array("h")` of 24 kHz mono samples. Raises RecordingError when ffmpeg cannot read it."""
    done = subprocess.run([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", *decode_args(path, start_s)],
                          stdin=subprocess.DEVNULL, capture_output=True)
    if done.returncode:
        lines = done.stderr.decode("utf-8", "replace").replace(path, name).strip().splitlines()
        raise RecordingError(f"{name}: ffmpeg could not read the file" + (f": {lines[-1]}" if lines else ""))
    return passage.native(done.stdout)


def resample_args(rate):
    return ["-f", "f32le", "-ar", str(rate), "-ac", "1", "-i", "-", "-ar", str(SAMPLE_RATE), "-f", "s16le", "-"]


def resample(samples, rate, *, ffmpeg="ffmpeg"):
    """`samples`, an `array("f")` of mono samples at `rate`, as an `array("h")` at 24 kHz. Raises
    RecordingError when ffmpeg fails."""
    data = samples.tobytes()
    if sys.byteorder == "big":
        swapped = array.array("f", samples)
        swapped.byteswap()
        data = swapped.tobytes()
    done = subprocess.run([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", *resample_args(rate)],
                          input=data, capture_output=True)
    if done.returncode:
        lines = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise RecordingError("ffmpeg could not convert the recording" + (f": {lines[-1]}" if lines else ""))
    return passage.native(done.stdout)


def sample(pcm, start_s):
    """The passage of `pcm`, decoded from `start_s`, to make a sample from. Raises RecordingError."""
    if not pcm:
        raise RecordingError(f"the file has no sound after {clock(start_s)}")
    try:
        return passage.cut(pcm, SAMPLE_RATE, start_s == 0)
    except passage.NoPassage as e:
        raise RecordingError(f"from {clock(start_s)}, {e}") from None
