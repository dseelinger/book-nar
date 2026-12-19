"""The narration worker, `python -m booknar.worker`: the process `narrate` starts to load the model.

It narrates in-process and prints one JSON line per message, each with a `booknar` key: `"plan"`,
`"memory"` once the model has loaded, `"capped"` for each clip that reached the length limit, and
`"batch"` (each with `text` and `record`), then `"done"` (with `made`). Exit codes: 0 done, 1 refused or
failed, 3 a guarded program is running, 4 paused.

With `--pause-file`, the worker exits with 4 before its next batch once that file exists.
"""

import argparse
import json
import os
import sys

from booknar import home, narration
from booknar.guard import EliteRunning

MARK = "booknar"
PAUSED = 4


def parser():
    p = argparse.ArgumentParser(prog="booknar.worker", description="Narrate a book's pending sentences.")
    p.add_argument("--book", required=True)
    p.add_argument("--chapters")
    p.add_argument("--batch", type=int, required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--state", required=True, help="this PC's state folder")
    p.add_argument("--guarded", type=program_list,
                   help="the programs to wait out, as a JSON list (default: Elite Dangerous)")
    p.add_argument("--pause-file", help="pause before the next batch once this file exists")
    return p


def program_list(text):
    """`--guarded`: a JSON list of program names."""
    try:
        value = json.loads(text)
    except ValueError:
        value = None
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise argparse.ArgumentTypeError(f"{text!r} is not a JSON list of program names")
    return value


def emit(kind, **fields):
    print(json.dumps({MARK: kind, **fields}, ensure_ascii=False), flush=True)


def opened(loaded):
    """Emits a `"memory"` message naming the engine's memory cap, when it has one, and returns it."""
    cap = getattr(loaded, "cap", None)
    if cap is not None:
        cap_mb, free_mb, total_mb = cap
        emit("memory", text=f"PyTorch capped at {cap_mb:,} MB: {free_mb:,} MB of the GPU's {total_mb:,} MB "
                            f"were free", record={"cap_mb": cap_mb, "free_mb": free_mb, "total_mb": total_mb})
    return loaded


def main(argv=None):
    args = parser().parse_args(argv)
    home.use(args.state)
    from booknar import clips, engine, guard
    pause_file = args.pause_file
    programs = list(guard.DEFAULT) if args.guarded is None else args.guarded
    try:
        numbers = narration.parse_chapters(args.chapters) if args.chapters else None
        made = narration.narrate(
            args.book, numbers=numbers, batch=args.batch, writer=clips.FlacWriter(),
            elite_running=lambda: guard.running(programs),
            report=lambda kind, text, record: emit(kind, text=text, record=record),
            pause_requested=(lambda: os.path.exists(pause_file)) if pause_file else None,
            open_engine=lambda: opened(engine.QwenEngine.load(model_path=args.model)))
    except EliteRunning as e:
        print(f"booknar: {e}", file=sys.stderr, flush=True)
        return 3
    except narration.Paused as e:
        print(f"booknar: {e}", file=sys.stderr, flush=True)
        return PAUSED
    except (narration.NarrationError, OSError) as e:
        print(f"booknar: {e}", file=sys.stderr, flush=True)
        return 1
    emit("done", made=made)
    return 0


if __name__ == "__main__":
    sys.exit(main())
