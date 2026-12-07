"""The command line: `python -m booknar <command>`.

Modules imported here load no audio or model library (torch, numpy, soundfile).
"""

import argparse
import os
import sys

from booknar import book, narrator


def parser():
    p = argparse.ArgumentParser(prog="booknar", description="Narrate public-domain books.")
    commands = p.add_subparsers(dest="command", required=True)

    imp = commands.add_parser("import", help="import a chapters.json into <book>/book.json")
    imp.add_argument("chapters", help="chapters.json in the d47 spike layout")
    imp.add_argument("--book", required=True, help="the book's folder, such as books/moby-dick")
    imp.add_argument("--title", required=True)
    imp.add_argument("--author", required=True)
    imp.add_argument("--source", required=True, help="where the text came from")
    imp.set_defaults(run=run_import)

    voice = commands.add_parser("voice", help="manage the book's narrator")
    voice_commands = voice.add_subparsers(dest="voice_command", required=True)
    vimp = voice_commands.add_parser("import", help="import a narrator clip into <book>/narrator/")
    vimp.add_argument("--book", required=True, help="the book's folder, holding book.json")
    vimp.add_argument("--wav", required=True, help="the reference clip")
    vimp.add_argument("--ref-text", required=True, help="the exact words spoken in the clip")
    vimp.add_argument("--description", required=True, help="the voice description it was designed from")
    vimp.add_argument("--seed", required=True, type=int)
    vimp.add_argument("--model", required=True, help="the model that designed it")
    vimp.set_defaults(run=run_voice_import)
    return p


def run_import(args):
    b = book.import_chapters_json(args.chapters, args.book, title=args.title, author=args.author,
                                  source=args.source)
    chapters = b["chapters"]
    sentences = sum(len(p["sentences"]) for c in chapters for p in c["paragraphs"])
    words = sum(c["words"] for c in chapters)
    print(f"wrote {os.path.join(args.book, book.FILE)}: {len(chapters)} chapters, "
          f"{sentences:,} sentences, {words:,} words")


def run_voice_import(args):
    r = narrator.import_voice(args.book, args.wav, ref_text=args.ref_text, description=args.description,
                              seed=args.seed, model=args.model)
    print(f"wrote {os.path.join(args.book, narrator.FOLDER, narrator.FILE)}: "
          f"wav sha256 {r['wav_sha256']}, narrator hash {r['narrator_hash']}")


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        args.run(args)
    except (book.BookError, narrator.NarratorError, OSError) as e:
        print(f"booknar: {e}", file=sys.stderr)
        return 1
    return 0
