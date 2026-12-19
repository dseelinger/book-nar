"""The design worker, `python -m booknar.design_worker`: the process a design or voices job starts to
load the VoiceDesign model. It is given one description, or `--characters` to read each one's from
its `descriptions/` file (see `describe.samples`).

It prints JSON lines as `booknar.worker` does: `"plan"`, one `"candidate"` per candidate made (with
`text` and `record`), then `"done"` (with `made`). Exit codes: 0 done, 1 refused or failed, 3 a guarded
program is running, 4 paused before the next candidate because `--pause-file` exists.

Give text that may start with `-` as `--description=<text>`.
"""

import argparse
import os
import sys

from booknar import cast, describe, design, home, narration, worker
from booknar.guard import EliteRunning


def parser():
    p = argparse.ArgumentParser(prog="booknar.design_worker", description="Design voice candidates.")
    p.add_argument("--book", required=True)
    p.add_argument("--description")
    p.add_argument("--ref-text")
    p.add_argument("--language", required=True)
    p.add_argument("--seeds", help="comma-separated seeds, one candidate each")
    p.add_argument("--characters", type=describe.seed_map,
                   help="a JSON object of cast IDs and their seeds, in place of --description, --ref-text, --seeds "
                        "and --character")
    p.add_argument("--model", required=True, help="the VoiceDesign model folder")
    p.add_argument("--character", help="the cast ID the candidates are for (default: the narrator)")
    p.add_argument("--state", required=True, help="this PC's state folder")
    p.add_argument("--guarded", type=worker.program_list,
                   help="the programs to wait out, as a JSON list (default: Elite Dangerous)")
    p.add_argument("--pause-file", help="pause before the next candidate once this file exists")
    return p


def parse_seeds(text):
    try:
        return [int(s) for s in text.split(",")]
    except ValueError:
        raise design.DesignError(f"--seeds: {text!r} is not a list of whole numbers") from None


def main(argv=None):
    p = parser()
    args = p.parse_args(argv)
    if args.characters is None and None in (args.description, args.ref_text, args.seeds):
        p.error("give --characters, or --description, --ref-text and --seeds")
    home.use(args.state)
    from booknar import engine, guard
    pause_file = args.pause_file
    programs = list(guard.DEFAULT) if args.guarded is None else args.guarded
    try:
        narration.check(args.book)
        samples = describe.samples(args.book, args.characters) if args.characters is not None else \
            [design.Samples(args.description, args.ref_text, parse_seeds(args.seeds), args.character)]
        made = design.design_all(
            args.book, samples, language=args.language, model=design.model_name(args.model),
            open_designer=lambda: engine.QwenDesigner.load(args.model), elite_running=lambda: guard.running(programs),
            pause_requested=(lambda: os.path.exists(pause_file)) if pause_file else None,
            report=lambda kind, text, record: worker.emit(kind, text=text, record=record))
    except EliteRunning as e:
        print(f"booknar: {e}", file=sys.stderr, flush=True)
        return 3
    except narration.Paused as e:
        print(f"booknar: {e}", file=sys.stderr, flush=True)
        return worker.PAUSED
    except (cast.CastError, design.DesignError, narration.NarrationError, OSError) as e:
        print(f"booknar: {e}", file=sys.stderr, flush=True)
        return 1
    worker.emit("done", made=made)
    return 0


if __name__ == "__main__":
    sys.exit(main())
