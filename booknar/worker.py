"""The narration worker, `python -m booknar.worker`: the process `narrate` starts to load the model.

It narrates in-process and prints one JSON line per message, each with a `booknar` key: `"plan"` and
`"batch"` (with `text` and `record`), then `"done"` (with `made`). Exit codes: 0 done, 1 refused or
failed, 3 Elite Dangerous is running.
"""

import argparse
import json
import sys

from booknar import narration
from booknar.guard import EliteRunning

MARK = "booknar"


def parser():
    p = argparse.ArgumentParser(prog="booknar.worker", description="Narrate a book's pending sentences.")
    p.add_argument("--book", required=True)
    p.add_argument("--chapters")
    p.add_argument("--batch", type=int, required=True)
    p.add_argument("--model", required=True)
    return p


def emit(kind, **fields):
    print(json.dumps({MARK: kind, **fields}, ensure_ascii=False), flush=True)


def main(argv=None):
    args = parser().parse_args(argv)
    from booknar import clips, engine, guard
    try:
        numbers = narration.parse_chapters(args.chapters) if args.chapters else None
        made = narration.narrate(
            args.book, numbers=numbers, batch=args.batch, writer=clips.FlacWriter(),
            elite_running=guard.elite_running,
            report=lambda kind, text, record: emit(kind, text=text, record=record),
            open_engine=lambda wav, ref_text: engine.QwenEngine.load(wav, ref_text, model_path=args.model))
    except EliteRunning as e:
        print(f"booknar: {e}", file=sys.stderr, flush=True)
        return 3
    except (narration.NarrationError, OSError) as e:
        print(f"booknar: {e}", file=sys.stderr, flush=True)
        return 1
    emit("done", made=made)
    return 0


if __name__ == "__main__":
    sys.exit(main())
