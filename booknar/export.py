"""Writes a book's narrated chapters as MP3 files, `<book>/mp3/<number>.mp3`, for players that do not
read Opus.

A chapter is exported when the manifest lists it complete. ffmpeg encodes its Opus file as mono MP3
at 64 kbps with ID3v2.3 tags (title, album, artist, track as `position/count`), and the file is renamed
into place only when it decodes to within 0.1 s of the manifest's duration. Nothing records an
export. ffmpeg reads a copy of the Opus file, so a narration run can replace that file meanwhile.

`export_whole` writes the whole book as one MP3, `<book>/mp3/<book folder>.mp3`: every complete chapter
in book order with `GAP_S` of silence between chapters, one ID3 chapter (CHAP) per chapter, and the same
length check. It is refused while a chapter that is not front matter is incomplete.

Both raise `narration.Refused` for a book that belongs to another PC.
"""

import os
import shutil
import tempfile

from booknar import atomic, encode, home, listen, narration

FOLDER = "mp3"
CODEC = "libmp3lame"
BITRATE_KBPS = 64
CHANNELS = 1
TOLERANCE_S = 0.1
CHECK_RATE = 24000
GAP_S = 2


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


def _check(book_dir):
    if why := home.elsewhere(book_dir):
        raise narration.Refused(why)


def export(book_dir, numbers=None, ffmpeg=None):
    """Writes the MP3 file of each complete chapter among `numbers` (every chapter when None).
    Returns `(paths written, number of incomplete chapters skipped)`. Raises ExportError, with nothing
    written when the chapters cannot be chosen."""
    _check(book_dir)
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


def plan_whole(book):
    """The chapters of `book`, a `listen.contents` result, that make the whole-book file: the complete
    ones. Raises ExportError when a chapter that is not front matter is incomplete, or none is complete."""
    missing = [c for c in book["chapters"] if not c["complete"] and not c["front_matter"]]
    if missing:
        first = ", ".join(f"{c['number']} ({c['title']})" for c in missing[:5])
        more = ", and more" if len(missing) > 5 else ""
        raise ExportError(f"{len(missing)} chapters are not complete, so the book is not exported whole: "
                          f"chapter {first}{more}")
    done = [c for c in book["chapters"] if c["complete"]]
    if not done:
        raise ExportError("no chapter is complete; narrate and encode a chapter first")
    return done


def escape_metadata(text):
    """`text` as an FFMETADATA1 value: `=`, `;`, `#`, `\\` and a newline are escaped with `\\`."""
    return "".join("\\" + ch if ch in "=;#\\\n" else ch for ch in text)


def chapter_metadata(chapters):
    """An FFMETADATA1 file, in milliseconds, with one chapter for each of `chapters` (title and
    `duration_s`), each starting `GAP_S` after the one before it ends."""
    lines = [";FFMETADATA1"]
    start = 0.0
    for c in chapters:
        end = start + c["duration_s"]
        lines += ["[CHAPTER]", "TIMEBASE=1/1000", f"START={round(start * 1000)}", f"END={round(end * 1000)}",
                  f"title={escape_metadata(c['title'])}"]
        start = end + GAP_S
    return "\n".join(lines) + "\n"


def whole_length(chapters):
    return sum(c["duration_s"] for c in chapters) + GAP_S * (len(chapters) - 1)


def export_whole(book_dir, ffmpeg=None, report=None):
    """Writes the whole book as one MP3 file and returns its path. `report(chapters, seconds)` is called
    with the number of chapters and the total length before ffmpeg starts. Raises ExportError, with
    nothing written when the book cannot be exported whole."""
    ffmpeg = ffmpeg or encode.run_ffmpeg
    _check(book_dir)
    try:
        book = listen.contents(book_dir)
    except listen.ListenError as e:
        raise ExportError(str(e)) from None
    chapters = plan_whole(book)
    total = whole_length(chapters)
    if report:
        report(len(chapters), total)
    name = os.path.basename(os.path.abspath(book_dir))
    target = os.path.join(book_dir, FOLDER, name + ".mp3")

    def call(args, doing):
        code, size, err = ffmpeg(args)
        if code != 0:
            last = err.strip().splitlines()[-1:] or ["no message"]
            raise ExportError(f"{name}: ffmpeg exited {code} {doing}: {last[0]}")
        return size

    def make(output):
        with tempfile.TemporaryDirectory(prefix="booknar-export-") as tmp:
            silence = os.path.join(tmp, "silence.opus")
            call(["-y", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-t", str(GAP_S), "-c:a", "libopus",
                  silence], "making the silence")
            lines = []
            for n, c in enumerate(chapters):
                copy = os.path.join(tmp, f"{n:03d}.opus")
                shutil.copyfile(os.path.join(book_dir, c["file"]), copy)
                if n:
                    lines.append(encode.concat_line(silence))
                lines.append(encode.concat_line(copy))
            listing = os.path.join(tmp, "list.txt")
            with open(listing, "w", encoding="utf-8") as f:
                f.writelines(lines)
            meta = os.path.join(tmp, "chapters.txt")
            with open(meta, "w", encoding="utf-8", newline="\n") as f:
                f.write(chapter_metadata(chapters))
            tag_values = {"title": book["title"], "album": book["title"], "artist": book["author"]}
            metadata = [arg for key, value in tag_values.items() for arg in ("-metadata", f"{key}={value}")]
            call(["-y", "-f", "concat", "-safe", "0", "-i", listing, "-i", meta, "-map", "0:a",
                  "-map_chapters", "1", "-ac", str(CHANNELS), "-c:a", CODEC, "-b:a", f"{BITRATE_KBPS}k",
                  "-id3v2_version", "3", *metadata, "-f", "mp3", output], "encoding")
            decoded = call(["-i", output, "-f", "s16le", "-ac", "1", "-ar", str(CHECK_RATE), "pipe:1"],
                           "decoding") / 2 / CHECK_RATE
        if abs(decoded - total) > TOLERANCE_S:
            raise ExportError(f"{name}: the MP3 decodes to {decoded:.3f} s; the chapters and silences "
                              f"are {total:.3f} s")

    atomic.produce(target, make)
    return target
