"""The speakers worker, `python -m booknar.speakers_worker`: the process a speakers run, a voices job
or a design job with an empty description starts to load the language model.

It puts the `--path` entries ahead of everything else on `sys.path` and sets `runtime.LLM_ENV` before
any third-party import. It prints JSON lines as `booknar.worker` does: `"plan"`, `"memory"` once the
model has loaded, one `"chapter"` per chapter written or `"skipped"` per chapter too long for the
card (each with `text` and `record`), a `"groups"` when the names are grouped or cannot be, then
`"done"` (with `made`). Exit codes: 0 done, 1 refused or
failed, 3 a guarded program is running, 4 paused before the next chapter because `--pause-file` exists.

With `--describe` it describes characters' voices (see `describe.py`) and attributes nothing: one
`"description"` or `"skipped"` per character takes the place of those per chapter. With `--voice` it
describes one speaker's voice for a design job's samples (see `describe.describe_voice`), and exits 1
when the answer cannot be used.

Give text that may start with `-` as `--ref-text=<text>`.
"""

import argparse
import json
import os
import sys

from booknar import cast, describe, home, narration, runtime, speakers, worker
from booknar.guard import EliteRunning


def path_list(text):
    """`--path`: a JSON list of folders."""
    try:
        value = json.loads(text)
    except ValueError:
        value = None
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise argparse.ArgumentTypeError(f"{text!r} is not a JSON list of folders")
    return value


def seed_list(text):
    """`--seeds`: comma-separated whole numbers."""
    try:
        return [int(s) for s in text.split(",")]
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a list of whole numbers") from None


def parser():
    p = argparse.ArgumentParser(prog="booknar.speakers_worker", description="Attribute a book's quotations.")
    p.add_argument("--book", required=True)
    p.add_argument("--model", required=True, help="the language model folder")
    p.add_argument("--path", type=path_list, default=[],
                   help="folders to put ahead of the rest of sys.path, as a JSON list")
    p.add_argument("--chapters")
    p.add_argument("--again", action="store_true", help="run chapters made with an older prompt or model too")
    p.add_argument("--describe", type=describe.seed_map,
                   help="describe these characters' voices: a JSON object of cast IDs and their samples' seeds")
    p.add_argument("--voice", help="describe this speaker's voice: a cast ID, or narrator")
    p.add_argument("--ref-text", help="with --voice, the line its samples read")
    p.add_argument("--seeds", type=seed_list, default=[], help="with --voice, its samples' seeds, comma-separated")
    p.add_argument("--state", required=True, help="this PC's state folder")
    p.add_argument("--guarded", type=worker.program_list,
                   help="the programs to wait out, as a JSON list (default: Elite Dangerous)")
    p.add_argument("--pause-file", help="pause before the next chapter or character once this file exists")
    p.add_argument("--window-tokens", type=int, default=speakers.WINDOW_TOKENS,
                   help="the longest prompt, for tests that force a chapter into windows")
    return p


def main(argv=None):
    p = parser()
    args = p.parse_args(argv)
    if args.voice is not None and args.ref_text is None:
        p.error("give --ref-text with --voice")
    home.use(args.state)
    from booknar import guard
    missing = [folder for folder in args.path if not os.path.isdir(folder)]
    if missing:
        print(f"booknar: {missing[0]}: not found; run `python -m booknar setup --data <folder> --llm`",
              file=sys.stderr, flush=True)
        return 1
    if not os.path.isdir(args.model):
        print(f"booknar: {args.model}: the speaker model is not installed; run "
              f"`python -m booknar setup --data <folder> --llm`", file=sys.stderr, flush=True)
        return 1
    sys.path[:0] = args.path
    os.environ.update(runtime.LLM_ENV)
    pause_file = args.pause_file
    programs = list(guard.DEFAULT) if args.guarded is None else args.guarded
    options = {"model_folder": args.model,
               "open_model": lambda: worker.opened(speakers.GemmaModel.load(args.model)),
               "elite_running": lambda: guard.running(programs),
               "pause_requested": (lambda: os.path.exists(pause_file)) if pause_file else None,
               "report": lambda kind, text, record: worker.emit(kind, text=text, record=record)}
    try:
        narration.check(args.book)
        if args.voice is not None:
            made = describe.describe_voice(args.book, args.voice, args.ref_text, args.seeds, **options)
        elif args.describe is not None:
            made = describe.describe(args.book, args.describe, **options)
        else:
            numbers = narration.parse_chapters(args.chapters) if args.chapters else None
            made = speakers.attribute(args.book, numbers=numbers, again=args.again,
                                      window_tokens=args.window_tokens, **options)
    except EliteRunning as e:
        print(f"booknar: {e}", file=sys.stderr, flush=True)
        return 3
    except narration.Paused as e:
        print(f"booknar: {e}", file=sys.stderr, flush=True)
        return worker.PAUSED
    except (speakers.SpeakersError, cast.CastError, narration.NarrationError, OSError) as e:
        print(f"booknar: {e}", file=sys.stderr, flush=True)
        return 1
    worker.emit("done", made=made)
    return 0


if __name__ == "__main__":
    sys.exit(main())
