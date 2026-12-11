"""The design worker, `python -m booknar.design_worker`: the process a design job starts to load the
VoiceDesign model.

It prints JSON lines as `booknar.worker` does: `"plan"`, one `"candidate"` per candidate made (with
`text` and `record`), then `"done"` (with `made`). Exit codes: 0 done, 1 refused or failed, 3 a guarded
program is running, 4 paused before the next candidate because `--pause-file` exists.

Give text that may start with `-` as `--description=<text>`.
"""

import argparse
import os
import sys

from booknar import design, narration, worker
from booknar.guard import EliteRunning


def parser():
    p = argparse.ArgumentParser(prog="booknar.design_worker", description="Design voice candidates.")
    p.add_argument("--book", required=True)
    p.add_argument("--description", required=True)
    p.add_argument("--ref-text", required=True)
    p.add_argument("--language", required=True)
    p.add_argument("--seeds", required=True, help="comma-separated seeds, one candidate each")
    p.add_argument("--model", required=True, help="the VoiceDesign model folder")
    p.add_argument("--character", help="the cast ID the candidates are for (default: the narrator)")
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
    args = parser().parse_args(argv)
    from booknar import engine, guard
    pause_file = args.pause_file
    programs = list(guard.DEFAULT) if args.guarded is None else args.guarded
    try:
        made = design.design(
            args.book, description=args.description, ref_text=args.ref_text, language=args.language,
            seeds=parse_seeds(args.seeds), model=design.model_name(args.model), character=args.character,
            open_designer=lambda: engine.QwenDesigner.load(args.model), elite_running=lambda: guard.running(programs),
            pause_requested=(lambda: os.path.exists(pause_file)) if pause_file else None,
            report=lambda kind, text, record: worker.emit(kind, text=text, record=record))
    except EliteRunning as e:
        print(f"booknar: {e}", file=sys.stderr, flush=True)
        return 3
    except narration.Paused as e:
        print(f"booknar: {e}", file=sys.stderr, flush=True)
        return worker.PAUSED
    except (design.DesignError, narration.NarrationError, OSError) as e:
        print(f"booknar: {e}", file=sys.stderr, flush=True)
        return 1
    worker.emit("done", made=made)
    return 0


if __name__ == "__main__":
    sys.exit(main())
