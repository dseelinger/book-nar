"""The command line: `python -m booknar <command>`.

Modules imported here load no audio or model library (torch, numpy, soundfile). Exit codes: 0 done,
1 refused or failed, 3 a guarded program is running and `narrate --on-elite stop` was given.

`--settings` names the settings file (see `settings`); a command reads only the keys it uses. A command
on a book reads `state`, whose folder holds the book's work files.
"""

import argparse
import os
import sys

from booknar import book, cast, encode, engine, export, home, importer, jobs, manifest, narration, narrator, settings
from booknar.guard import EliteRunning


def parser():
    p = argparse.ArgumentParser(prog="booknar", description="Narrate public-domain books.")
    p.add_argument("--settings", default=settings.FILE, help="the settings file (default: settings.json "
                                                             "in the repository)")
    commands = p.add_subparsers(dest="command", required=True)

    imp = commands.add_parser("import", help="import a .txt, .epub, .docx or chapters.json into <book>/book.json")
    imp.add_argument("file", help="a .txt, .epub, .docx, or .json in the d47 spike layout")
    imp.add_argument("--book", required=True, help="the book's folder, such as books/moby-dick")
    imp.add_argument("--title", help="default: the one the .txt, .epub or .docx names")
    imp.add_argument("--author", help="default: the one the .txt or .epub names; a .docx needs this")
    imp.add_argument("--source", help="where the text came from; default: the file's name")
    imp.add_argument("--replace", action="store_true", help="import over the folder's book.json")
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

    nar = commands.add_parser("narrate", help="generate the pending sentences of a book's chapters")
    nar.add_argument("--book", required=True, help="the book's folder, holding book.json and narrator/")
    nar.add_argument("--chapters", help="chapter numbers, such as 19, 19,21 or 19-22; "
                                        "default: every chapter but front matter")
    nar.add_argument("--batch", type=int, default=8, help="sentences per model call (default 8)")
    nar.add_argument("--model", default=None, help="the Qwen3-TTS Base model folder")
    nar.add_argument("--on-elite", choices=("wait", "stop"), default="wait",
                     help="while a guarded program runs: wait for it to exit and carry on (default), or stop")
    nar.add_argument("--min-free-mb", type=int, default=None,
                     help="free GPU memory needed to start, in MB; default: from the batch size")
    nar.set_defaults(run=run_narrate)

    spk = commands.add_parser("speakers", help="find who speaks each quotation of a book with speakers on, "
                                               "with Gemma 4")
    spk.add_argument("--book", help="the book's folder, holding book.json and cast.json (required)")
    spk.add_argument("--chapters", help="chapter numbers, such as 19, 19,21 or 19-22; "
                                        "default: every chapter but front matter")
    spk.add_argument("--again", action="store_true",
                     help="also run chapters attributed with an older prompt or model")
    spk.add_argument("--on-elite", choices=("wait", "stop"), default="wait",
                     help="while a guarded program runs: wait for it to exit and carry on (default), or stop")
    spk.set_defaults(run=run_speakers, parser=spk)
    spk_commands = spk.add_subparsers(dest="speakers_command", metavar="assign")
    asn = spk_commands.add_parser("assign", help="say who speaks one quotation")
    # SUPPRESS keeps a `--book` given before `assign`.
    asn.add_argument("--book", default=argparse.SUPPRESS, help="the book's folder (required)")
    asn.add_argument("quotation", help="the quotation's ID, such as c004.p099.q1")
    asn.add_argument("speaker", help="a character's name, or narrator")
    asn.set_defaults(run=run_speakers_assign, parser=asn)

    enc =commands.add_parser("encode", help="encode finished chapters to <book>/audio/ and write the manifest")
    enc.add_argument("--book", required=True, help="the book's folder, holding book.json")
    enc.add_argument("--chapters", help="chapter numbers, such as 19, 19,21 or 19-22; default: every chapter")
    enc.add_argument("--force", action="store_true", help="encode finished chapters whose file is current too")
    enc.add_argument("--model", default=None, help="the Qwen3-TTS Base model folder, named in the manifest")
    enc.set_defaults(run=run_encode)

    exp = commands.add_parser("export", help="write each complete chapter as an MP3 file in <book>/mp3/, or with --whole the book as one")
    exp.add_argument("--book", required=True, help="the book's folder, holding manifest.json")
    exp.add_argument("--chapters", help="chapter numbers, such as 19, 19,21 or 19-22; default: every chapter")
    exp.add_argument("--whole", action="store_true",
                     help="write the whole book as one MP3 with chapter markers, <book>/mp3/<book folder>.mp3")
    exp.set_defaults(run=run_export, parser=exp)

    man = commands.add_parser("manifest", help="write <book>/manifest.json")
    man.add_argument("--book", required=True, help="the book's folder, holding book.json")
    man.add_argument("--model", default=None, help="the Qwen3-TTS Base model folder, named in the manifest")
    man.set_defaults(run=run_manifest)

    srv = commands.add_parser("serve", help="serve the progress and queue page")
    srv.add_argument("--host", default="127.0.0.1", help="address to listen on (default 127.0.0.1)")
    srv.add_argument("--port", type=int, default=8470, help="port to listen on (default 8470)")
    srv.add_argument("--model", default=None, help="the Qwen3-TTS Base model folder")
    srv.set_defaults(run=run_serve)

    for name, run, what in (("install", run_install, "add"), ("uninstall", run_uninstall, "remove")):
        sh = commands.add_parser(name, help=f"{what} the book-nar shortcuts in the Start menu and on the desktop")
        sh.add_argument("--start-menu", help="default: the user's Start menu programs folder")
        sh.add_argument("--desktop", help="default: the user's desktop")
        sh.set_defaults(run=run)

    stp = commands.add_parser("setup", help="install narration's packages and models into a data folder")
    stp.add_argument("--data", required=True, help="the data folder; its settings.json is pointed at what is "
                                                   "installed")
    stp.add_argument("--llm", action="store_true", help="also install the language model runtime and Gemma 4, "
                                                       "which books with speakers on need (about 24 GB)")
    stp.set_defaults(run=run_setup)

    lch = commands.add_parser("launch", help="start serve if it is not running and open the page in a window")
    lch.add_argument("--port", type=int, default=8470, help="port of the server (default 8470)")
    lch.set_defaults(run=run_launch)
    return p


def model_name(path, config=None):
    """The Base model's name: the folder name of `path`, else of the settings' `base_model`, else
    `engine.BASE_MODEL_NAME`."""
    if not path and config is not None and config.has("base_model"):
        path = config.base_model
    return os.path.basename(os.path.normpath(path)) if path else engine.BASE_MODEL_NAME


def book_settings(args):
    """The settings of a command on a book, after making their state folder the process's."""
    config = settings.Settings(args.settings)
    home.use(config.state)
    return config


def run_import(args):
    book_settings(args)
    b, again = importer.import_file(args.file, args.book, title=args.title, author=args.author,
                                    source=args.source, replace=args.replace)
    chapters = b["chapters"]
    sentences = sum(len(p["sentences"]) for c in chapters for p in c["paragraphs"])
    words = sum(c["words"] for c in chapters)
    print(f"wrote {os.path.join(args.book, book.FILE)}: {len(chapters)} chapters, "
          f"{sentences:,} sentences, {words:,} words")
    if again is not None:
        gone, changed = again
        print(f"{gone + changed:,} done sentences will be generated again: {gone:,} whose ID is gone, "
              f"{changed:,} whose text changed")


def run_voice_import(args):
    if not args.ref_text.strip():
        raise narrator.NarratorError("the reference text is empty")
    book_settings(args)
    narration.check(args.book)
    r = narrator.import_voice(args.book, args.wav, ref_text=args.ref_text, description=args.description,
                              seed=args.seed, model=args.model)
    print(f"wrote {os.path.join(args.book, narrator.FOLDER, narrator.FILE)}: "
          f"wav sha256 {r['wav_sha256']}, narrator hash {r['narrator_hash']}")


def run_narrate(args):
    from booknar import gpu, guard, supervisor

    if args.chapters:
        narration.parse_chapters(args.chapters)
    config = book_settings(args)
    model = args.model or config.base_model
    programs = config.guarded_programs
    hf_home = config.hf_home
    finish = finisher(args.book, args.chapters, model_name(model), ffmpeg=config.ffmpeg)
    command = supervisor.worker_command(args.book, batch=args.batch, chapters=args.chapters, model=model,
                                        python=config.python, guarded=programs)
    narration.take(args.book)
    return supervisor.supervise(command, batch=args.batch, min_free_mb=args.min_free_mb,
                                on_elite=args.on_elite, elite_running=lambda: guard.running(programs),
                                gpu_memory=gpu.memory, start=lambda c: supervisor.start_process(c, hf_home),
                                finish=finish, held=lambda: narration.blocked(args.book))


def run_speakers_assign(args):
    if not args.book:
        args.parser.error("the following arguments are required: --book")
    book_settings(args)
    narration.check(args.book)
    stored = cast.read(args.book)
    characters = stored["characters"] if stored else []
    key = cast.name_key(args.speaker)
    if key == cast.NARRATOR:
        character_id, name = cast.NARRATOR, "the book's narrator"
    else:
        found = cast.by_name(stored, args.speaker) or next(
            (c for c in characters if cast.name_key(c["name"]) == key), None)
        if found is None:
            names = ", ".join(c["name"] for c in characters) or "none yet"
            raise cast.Unknown(f"the cast has no character named {args.speaker!r} (characters: {names})")
        character_id, name = found["id"], found["name"]
    cast.assign_line(args.book, args.quotation, character_id)
    print(f"{args.quotation}: assigned to {name}")


def run_speakers(args):
    from booknar import gpu, guard, runtime, speakers, supervisor

    if not args.book:
        args.parser.error("the following arguments are required: --book")
    if args.chapters:
        narration.parse_chapters(args.chapters)
    config = book_settings(args)
    programs = config.guarded_programs
    hf_home = config.hf_home
    llm = config.for_speakers()
    command = supervisor.speakers_command(args.book, model=llm.speakers_model, chapters=args.chapters,
                                          again=args.again, path=runtime.llm_path(os.path.dirname(llm.path)),
                                          python=llm.python, guarded=programs)
    narration.take(args.book)
    return supervisor.supervise(command, batch=1, min_free_mb=gpu.SPEAKERS_FREE_MB, need_for="speaker attribution",
                                on_elite=args.on_elite, elite_running=lambda: guard.running(programs),
                                gpu_memory=gpu.memory, start=lambda c: supervisor.start_process(c, hf_home),
                                held=lambda: speakers.blocked(args.book), unit="chapters", verb="attributed")


def finisher(book_dir, chapters, model, out=None, err=None, ffmpeg="ffmpeg"):
    """`supervise`'s `finish` for a run of `chapters` (a `--chapters` value or None): encodes the
    finished chapters with the program `ffmpeg` and writes the manifest, returning False when that
    failed."""
    numbers = narration.parse_chapters(chapters) if chapters else None

    def finish(chapter):
        try:
            if chapter is None:
                ids = {c["id"] for c in narration.select(narration.load_book(book_dir), numbers)}
            else:
                ids = {chapter}
            encode_and_write(book_dir, ids=ids, force=False, model=model, out=out, ffmpeg=ffmpeg)
        except (encode.EncodeError, narration.NarrationError, OSError) as e:
            print(f"booknar: {e}", file=err or sys.stderr, flush=True)
            return False
        return True

    return finish


def encode_and_write(book_dir, *, ids, force, model, out=None, ffmpeg="ffmpeg"):
    """Encodes the finished chapters among `ids` (every chapter when None) with the program `ffmpeg`
    and writes the manifest, printing a line for each."""
    def run(args):
        return encode.run_ffmpeg(args, ffmpeg)

    for chapter, lay in encode.update(book_dir, ids=ids, force=force, ffmpeg=run):
        print(f"encoded {os.path.join(book_dir, encode.AUDIO, encode.file_name(chapter))}: "
              f"{chapter['id']} {chapter['title']}, {lay['samples'] / lay['sample_rate']:.1f} s",
              file=out or sys.stdout, flush=True)
    write_manifest(book_dir, model, out)


def write_manifest(book_dir, model, out=None):
    m = manifest.write(book_dir, model=model)
    complete = sum(c["complete"] for c in m["chapters"])
    print(f"wrote {os.path.join(book_dir, manifest.FILE)}: {complete} of {len(m['chapters'])} chapters complete",
          file=out or sys.stdout, flush=True)


def run_serve(args):
    from booknar import web
    config = settings.Settings(args.settings)
    return web.serve(args.host, args.port, books=config.books, state=config.state, config=config, model=args.model)


def shortcut_folders(args):
    from booknar import desktop

    if args.start_menu and args.desktop:
        return [args.start_menu, args.desktop]
    start_menu, on_desktop = desktop.known_folders()
    return [args.start_menu or start_menu, args.desktop or on_desktop]


def run_install(args):
    from booknar import desktop

    config = settings.Settings(args.settings)
    try:
        spec = desktop.shortcut(desktop.program(config.python), config.path)
        for path in desktop.install(shortcut_folders(args), spec):
            print(f"wrote {path}")
    except desktop.DesktopError as e:
        print(f"booknar: {e}", file=sys.stderr)
        return 1


def run_uninstall(args):
    from booknar import desktop

    try:
        removed = desktop.uninstall(shortcut_folders(args))
    except desktop.DesktopError as e:
        print(f"booknar: {e}", file=sys.stderr)
        return 1
    for path in removed:
        print(f"removed {path}")
    if not removed:
        print("no book-nar shortcut to remove")


def run_setup(args):
    from booknar import runtime

    config = settings.Settings(args.settings)
    try:
        return runtime.setup(args.data, pip_wheel=lambda: runtime.pip_wheel_of(config),
                             llm_requirements=runtime.REQUIREMENTS_LLM if args.llm else None)
    except runtime.SetupError as e:
        print(f"booknar: {e}", file=sys.stderr)
        return 1


def run_launch(args):
    from booknar import desktop

    try:
        config = settings.Settings(args.settings)
        log = os.path.join(config.state, desktop.LOG)

        def start():
            command = desktop.server_command(desktop.program(config.python), config.path, args.port)
            return desktop.start_server(command, log, config.hf_home)

        return desktop.launch(start, port=args.port, log=log)
    except (desktop.DesktopError, settings.SettingsError, OSError) as e:
        desktop.report(str(e))
        return 1


def run_encode(args):
    config = book_settings(args)
    ids = None
    if args.chapters:
        ids = {c["id"] for c in narration.select(narration.load_book(args.book),
                                                 narration.parse_chapters(args.chapters))}
    encode_and_write(args.book, ids=ids, force=args.force, model=model_name(args.model, config),
                     ffmpeg=config.ffmpeg)


def run_export(args):
    if args.whole and args.chapters:
        raise export.ExportError("--whole and --chapters cannot be used together")
    numbers = narration.parse_chapters(args.chapters) if args.chapters else None
    config = book_settings(args)

    def run(ffmpeg_args):
        return encode.run_ffmpeg(ffmpeg_args, config.ffmpeg)

    if args.whole:
        def report(count, seconds):
            minutes = round(seconds / 60)
            print(f"exporting {count} chapters, {minutes // 60} h {minutes % 60} min")

        print(f"exported {export.export_whole(args.book, ffmpeg=run, report=report)}")
        return
    written, skipped = export.export(args.book, numbers, ffmpeg=run)
    for path in written:
        print(f"exported {path}")
    if skipped:
        print(f"skipped {skipped} chapters that are not complete")


def run_manifest(args):
    write_manifest(args.book, model_name(args.model, book_settings(args)))


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        with home.using(None):  # a command names its state folder or has none
            code = args.run(args)
    except EliteRunning as e:
        print(f"booknar: {e}", file=sys.stderr)
        return 3
    except (book.BookError, cast.CastError, narrator.NarratorError, narration.NarrationError, encode.EncodeError,
            export.ExportError,
            jobs.QueueError, settings.SettingsError, OSError) as e:
        print(f"booknar: {e}", file=sys.stderr)
        return 1
    return code or 0
