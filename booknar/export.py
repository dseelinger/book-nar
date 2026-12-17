"""Writes a book's narrated chapters as MP3 files, `<book>/mp3/<number>.mp3`, for players that do not
read Opus.

A chapter is exported when the manifest lists it complete. ffmpeg encodes its Opus file as mono MP3
at 64 kbps with ID3v2.3 tags (title, album, artist, track as `position/count`), and the file is renamed
into place only when it decodes to within 0.1 s of the manifest's duration. Nothing records an
export. ffmpeg reads a copy of the Opus file, so a narration run can replace that file meanwhile.
"""

import os
import shutil
import tempfile

from booknar import atomic, encode, listen

FOLDER = "mp3"
CODEC = "libmp3lame"
BITRATE_KBPS = 64
CHANNELS = 1
TOLERANCE_S = 0.1
CHECK_RATE = 24000


class ExportError(ValueError):
    pass


def tags(book, entry):
    """The ID3 tags of chapter `entry` of `book`, a `listen.contents` result."""
    return {"title": entry["title"], "album": book["title"], "artist": book["author"],
            "track": f"{entry['number'] + 1}/{len(book['chapters'])}"}


def encode_mp3(source, output, tag_values, duration_s, ffmpeg=None):
    """Encodes the Opus file `source` to the MP3 file `output` with `tag_values`, and checks that it
    decodes to within `TOLERANCE_S` of `duration_s`. `ffmpeg(args)` is called as `encode.run_ffmpeg`
    is. Raises ExportError."""
    ffmpeg = ffmpeg or encode.run_ffmpeg
    name = os.path.basename(source)

    def call(args, doing):
        code, size, err = ffmpeg(args)
        if code != 0:
            last = err.strip().splitlines()[-1:] or ["no message"]
            raise ExportError(f"{name}: ffmpeg exited {code} {doing}: {last[0]}")
        return size

    with tempfile.TemporaryDirectory(prefix="booknar-export-") as tmp:
        copy = os.path.join(tmp, "chapter.opus")
        shutil.copyfile(source, copy)
        metadata = [arg for key, value in tag_values.items() for arg in ("-metadata", f"{key}={value}")]
        call(["-y", "-i", copy, "-map", "0:a", "-map_metadata", "-1", "-ac", str(CHANNELS), "-c:a", CODEC,
              "-b:a", f"{BITRATE_KBPS}k", "-id3v2_version", "3", *metadata, "-f", "mp3", output], "encoding")
        decoded = call(["-i", output, "-f", "s16le", "-ac", "1", "-ar", str(CHECK_RATE), "pipe:1"],
                       "decoding") / 2 / CHECK_RATE
    if abs(decoded - duration_s) > TOLERANCE_S:
        raise ExportError(f"{name}: the MP3 decodes to {decoded:.3f} s; the chapter is {duration_s:.3f} s")


def mp3_name(entry):
    return os.path.splitext(os.path.basename(entry["file"]))[0] + ".mp3"


def plan(book, numbers=None):
    """`(chapters to export, number skipped)`: the complete chapters of `book`, a `listen.contents`
    result, among `numbers` (every chapter when None), and how many incomplete ones were left out.
    Raises ExportError for a number the book does not have, an incomplete chapter named in `numbers`,
    or when no chapter is complete."""
    chapters = book["chapters"]
    if numbers is None:
        chosen = chapters
    else:
        missing = sorted(n for n in numbers if not 0 <= n < len(chapters))
        if missing:
            raise ExportError(f"--chapters: the book has chapters 0 to {len(chapters) - 1}, not {missing}")
        chosen = [c for c in chapters if c["number"] in numbers]
        incomplete = [c for c in chosen if not c["complete"]]
        if incomplete:
            names = ", ".join(f"{c['number']} ({c['title']})" for c in incomplete)
            raise ExportError(f"not complete, so not exported: chapter {names}")
    done = [c for c in chosen if c["complete"]]
    if not done:
        raise ExportError("no chapter is complete; narrate and encode a chapter first")
    return done, len(chosen) - len(done)


def export(book_dir, numbers=None, ffmpeg=None):
    """Writes the MP3 file of each complete chapter among `numbers` (every chapter when None).
    Returns `(paths written, number of incomplete chapters skipped)`. Raises ExportError, with nothing
    written when the chapters cannot be chosen."""
    try:
        book = listen.contents(book_dir)
    except listen.ListenError as e:
        raise ExportError(str(e)) from None
    chapters, skipped = plan(book, numbers)
    written = []
    for entry in chapters:
        target = os.path.join(book_dir, FOLDER, mp3_name(entry))
        source = os.path.join(book_dir, entry["file"])
        values = tags(book, entry)
        atomic.produce(target, lambda temp: encode_mp3(source, temp, values, entry["duration_s"], ffmpeg))
        written.append(target)
    return written, skipped
