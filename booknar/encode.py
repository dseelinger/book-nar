"""Encodes a finished chapter into `<book>/audio/<number>.opus`, such as `audio/019.opus` for `c019`.

A chapter is finished when every one of its sentences is done (see `narration`). Its clips are joined
in book order with 0.3 s of silence between the sentences of a paragraph and 0.8 s between
paragraphs, and ffmpeg encodes them as mono Opus at 32 kbps in an Ogg file. The file is renamed into
place only when it decodes to within 0.1 s of the clips plus the gaps.

After the rename, `work/<chapter id>/encoded.json` records the input hash: the SHA-256 of the
settings and of each sentence's ID and done record, in order. A chapter's file is current when that
hash matches the hash of its done records now. Imports no audio library; ffmpeg is the program the
caller names, `ffmpeg` on PATH by default.
"""

import hashlib
import json
import os
import subprocess
import tempfile

from booknar import atomic, clips, narration

AUDIO = "audio"
RECORD = "encoded.json"
FORMAT = "booknar-encoded"
VERSION = 1
EXTENSION = clips.FlacWriter.extension
SENTENCE_GAP_S = 0.3
PARAGRAPH_GAP_S = 0.8
CODEC = "opus"
CONTAINER = "ogg"
BITRATE_KBPS = 32
CHANNELS = 1
TOLERANCE_S = 0.1
SETTINGS = {"sentence_gap_s": SENTENCE_GAP_S, "paragraph_gap_s": PARAGRAPH_GAP_S, "codec": CODEC,
            "container": CONTAINER, "bitrate_kbps": BITRATE_KBPS, "channels": CHANNELS}
HASHED = ("text_sha", "narrator_sha", "samples", "sample_rate", "seed", "made_at")


class EncodeError(ValueError):
    pass


def file_name(chapter):
    return f"{int(chapter['id'][1:]):03d}.opus"


def relative_file(chapter):
    return f"{AUDIO}/{file_name(chapter)}"


def finished(book_dir, chapter, narrator_sha):
    """The done records of the chapter's sentences in book order, or None while any is pending."""
    folder = os.path.join(book_dir, narration.WORK, chapter["id"])
    done = narration.read_done(os.path.join(folder, narration.DONE))
    records = []
    for p in chapter["paragraphs"]:
        for s in p["sentences"]:
            record = done.get(s["id"])
            if not narration.is_done(s, record, narrator_sha, narration.clip_path(folder, s["id"], record, EXTENSION)):
                return None
            records.append(record)
    return records


def input_hash(chapter, records):
    ids = [s["id"] for p in chapter["paragraphs"] for s in p["sentences"]]
    parts = [[sid, *(record.get(k) for k in HASHED)] for sid, record in zip(ids, records, strict=True)]
    data = json.dumps({"settings": SETTINGS, "clips": parts}, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def layout(chapter, records):
    """Where each sentence and gap falls in the chapter's file, in samples.

    Returns `{"sample_rate", "samples", "paragraphs", "parts"}`: each paragraph is
    `{"id", "start", "end", "sentences": [{"id", "start", "end"}]}`, and `parts` lists the file's
    contents in order as `("clip", sentence id)` or `("gap", samples)`. Raises EncodeError when the
    clips have more than one sample rate.
    """
    rates = {record["sample_rate"] for record in records}
    if len(rates) != 1:
        raise EncodeError(f"{chapter['id']}: its clips have sample rates {sorted(rates)}; expected one")
    rate = rates.pop()
    gaps = {"sentence": round(rate * SENTENCE_GAP_S), "paragraph": round(rate * PARAGRAPH_GAP_S)}
    by_id = dict(zip((s["id"] for p in chapter["paragraphs"] for s in p["sentences"]), records, strict=True))
    position = 0
    paragraphs = []
    parts = []
    for p in chapter["paragraphs"]:
        sentences = []
        for n, s in enumerate(p["sentences"]):
            if parts:
                gap = gaps["sentence" if n else "paragraph"]
                parts.append(("gap", gap))
                position += gap
            end = position + by_id[s["id"]]["samples"]
            sentences.append({"id": s["id"], "start": position, "end": end})
            parts.append(("clip", s["id"]))
            position = end
        paragraphs.append({"id": p["id"], "start": sentences[0]["start"], "end": sentences[-1]["end"],
                           "sentences": sentences})
    return {"sample_rate": rate, "samples": position, "paragraphs": paragraphs, "parts": parts}


def read_record(book_dir, chapter):
    try:
        with open(os.path.join(book_dir, narration.WORK, chapter["id"], RECORD), encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return None


def is_current(book_dir, chapter, records):
    """True when the chapter's file exists and was encoded from `records` with today's settings."""
    record = read_record(book_dir, chapter)
    return (isinstance(record, dict) and record.get("input_sha") == input_hash(chapter, records)
            and os.path.isfile(os.path.join(book_dir, AUDIO, file_name(chapter))))


def run_ffmpeg(args, program="ffmpeg"):
    """Runs ffmpeg, `program`, with `args`. Returns `(exit code, number of bytes written to stdout,
    stderr text)`."""
    with tempfile.TemporaryFile() as err:
        p = subprocess.Popen([program, "-hide_banner", "-nostdin", "-v", "error", *args],
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=err)
        size = 0
        try:
            while chunk := p.stdout.read(1 << 16):
                size += len(chunk)
        finally:
            p.stdout.close()
            code = p.wait()
        err.seek(0)
        return code, size, err.read().decode("utf-8", "replace")


def concat_line(path):
    """A concat demuxer `file` line for `path`: forward slashes, single-quoted."""
    return "file '" + os.path.abspath(path).replace("\\", "/").replace("'", "'\\''") + "'\n"


def encode_chapter(book_dir, chapter, records, ffmpeg=None):
    """Encodes the chapter from its done records and writes its `encoded.json`. Returns its layout.

    `ffmpeg(args)` is called as `run_ffmpeg` is; by default it is `run_ffmpeg`.
    """
    ffmpeg = ffmpeg or run_ffmpeg
    lay = layout(chapter, records)
    rate = lay["sample_rate"]
    cid = chapter["id"]
    folder = os.path.join(book_dir, narration.WORK, cid)
    target = os.path.join(book_dir, AUDIO, file_name(chapter))

    def call(args, doing):
        code, size, err = ffmpeg(args)
        if code != 0:
            last = err.strip().splitlines()[-1:] or ["no message"]
            raise EncodeError(f"{cid}: ffmpeg exited {code} {doing}: {last[0]}")
        return size

    with tempfile.TemporaryDirectory(dir=folder, prefix=".encode-") as tmp:
        gaps = {}
        for kind, value in lay["parts"]:
            if kind == "gap" and value not in gaps:
                gaps[value] = os.path.join(tmp, f"gap-{value}.{EXTENSION}")
                call(["-y", "-f", "lavfi", "-i", f"anullsrc=r={rate}:cl=mono", "-af", f"atrim=end_sample={value}",
                      "-c:a", "flac", "-sample_fmt", "s16", gaps[value]], f"making {value} samples of silence")
        listing = os.path.join(tmp, "list.txt")
        by_id = dict(zip((s["id"] for p in chapter["paragraphs"] for s in p["sentences"]), records, strict=True))
        with open(listing, "w", encoding="utf-8", newline="\n") as f:
            f.write("ffconcat version 1.0\n")
            for kind, value in lay["parts"]:
                f.write(concat_line(gaps[value] if kind == "gap"
                                    else narration.clip_path(folder, value, by_id[value], EXTENSION)))

        def make(temp):
            call(["-y", "-f", "concat", "-safe", "0", "-i", listing, "-map", "0:a", "-ac", str(CHANNELS),
                  "-c:a", "libopus", "-b:a", f"{BITRATE_KBPS}k", "-f", CONTAINER, temp], "encoding")
            decoded = call(["-i", temp, "-f", "s16le", "-ac", "1", "-ar", str(rate), "pipe:1"], "decoding") // 2
            if abs(decoded - lay["samples"]) > TOLERANCE_S * rate:
                raise EncodeError(f"{cid}: the encoded file decodes to {decoded / rate:.3f} s; "
                                  f"its clips and gaps are {lay['samples'] / rate:.3f} s")

        atomic.produce(target, make)
    atomic.write_json(os.path.join(folder, RECORD), {
        "format": FORMAT,
        "version": VERSION,
        "file": relative_file(chapter),
        "input_sha": input_hash(chapter, records),
        "samples": lay["samples"],
        "sample_rate": rate,
    })
    return lay


def update(book_dir, *, ids=None, force=False, ffmpeg=None):
    """Encodes each finished chapter whose file is missing or not current, or every finished chapter
    with `force`. `ids` limits it to those chapter IDs. Returns `(chapter, layout)` for each encoded."""
    b = narration.load_book(book_dir)
    narrator_record, _ = narration.load_narrator(book_dir)
    encoded = []
    for chapter in b["chapters"]:
        if ids is not None and chapter["id"] not in ids:
            continue
        records = finished(book_dir, chapter, narrator_record["narrator_hash"])
        if records is None or (not force and is_current(book_dir, chapter, records)):
            continue
        encoded.append((chapter, encode_chapter(book_dir, chapter, records, ffmpeg)))
    return encoded
