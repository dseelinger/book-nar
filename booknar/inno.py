"""What the Windows installer runs with the Python it installs: `configure`, `books` and `stop`.

  python -B -m booknar.inno configure --settings <file> --python <exe> --pip-wheel <whl> --ffmpeg <exe> --books <folder>
  python -B -m booknar.inno books --settings <file> --out <file>
  python -B -m booknar.inno stop --settings <file> [--port 8470]

`stop` exits 0 when no book-nar server is running afterward, and `STILL_RUNNING` when one is.
"""

import argparse
import ctypes
import http.client
import json
import os
import sys
import time

from booknar import atomic, desktop, settings, web

STILL_RUNNING = 3
STOP_S = 300  # the server stops once the worker has finished the batch in progress
SYNCHRONIZE = 0x00100000
WAIT_TIMEOUT = 0x102


def configure(settings_file, *, python, pip_wheel, ffmpeg, books):
    """Sets `python`, `pip_wheel`, `ffmpeg` and `books` in `settings_file`, keeping its other keys, and
    creates the books folder."""
    os.makedirs(books, exist_ok=True)
    os.makedirs(os.path.dirname(os.path.abspath(settings_file)), exist_ok=True)
    settings.Settings(settings_file).update({"python": python, "pip_wheel": pip_wheel, "ffmpeg": ffmpeg,
                                             "books": books})


def write_books(settings_file, out):
    """Writes the settings' books folder to the file `out`, in UTF-8."""
    atomic.write_bytes(out, settings.Settings(settings_file).books.encode("utf-8"))


def serving_pid(books):
    """The process ID that `<books>/serving.lock` names, or None."""
    try:
        with open(os.path.join(books, web.LOCK), encoding="utf-8") as f:
            pid = json.load(f).get("pid")
    except (OSError, ValueError, AttributeError):
        return None
    return pid if isinstance(pid, int) else None


def post_quit(port):
    connection = http.client.HTTPConnection(desktop.HOST, port, timeout=desktop.ANSWER_S)
    try:
        connection.request("POST", "/api/quit", body=b"{}", headers={"Content-Type": "application/json"})
        connection.getresponse().read()
    finally:
        connection.close()


def wait_for_exit(pid, seconds):
    """True when process `pid` has exited, or exits within `seconds`."""
    handle = ctypes.windll.kernel32.OpenProcess(SYNCHRONIZE, False, pid)
    if not handle:
        return True
    try:
        return ctypes.windll.kernel32.WaitForSingleObject(handle, int(seconds * 1000)) != WAIT_TIMEOUT
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)


def stop(books, port=desktop.PORT, *, check=desktop.check, post=post_quit, wait=wait_for_exit,
         clock=time.monotonic, sleep=time.sleep, timeout=STOP_S):
    """Asks the book-nar server on `port` to quit, then waits for its port to close and its process,
    named in the books folder's lock file, to exit. True when none is running afterward."""
    if check(port) != "book-nar":
        return True
    pid = serving_pid(books)
    post(port)
    deadline = clock() + timeout
    while check(port) is not None:
        if clock() >= deadline:
            return False
        sleep(desktop.POLL_S)
    return pid is None or wait(pid, max(0.0, deadline - clock()))


def main(argv=None):
    p = argparse.ArgumentParser(prog="booknar.inno")
    commands = p.add_subparsers(dest="command", required=True)
    con = commands.add_parser("configure")
    for name in ("--settings", "--python", "--pip-wheel", "--ffmpeg", "--books"):
        con.add_argument(name, required=True)
    bks = commands.add_parser("books")
    bks.add_argument("--settings", required=True)
    bks.add_argument("--out", required=True)
    stp = commands.add_parser("stop")
    stp.add_argument("--settings", required=True)
    stp.add_argument("--port", type=int, default=desktop.PORT)
    args = p.parse_args(argv)
    try:
        if args.command == "configure":
            configure(args.settings, python=args.python, pip_wheel=args.pip_wheel, ffmpeg=args.ffmpeg,
                      books=args.books)
        elif args.command == "books":
            write_books(args.settings, args.out)
        elif not stop(settings.Settings(args.settings).books, args.port):
            print(f"booknar: the server on port {args.port} did not stop within {STOP_S} s", file=sys.stderr)
            return STILL_RUNNING
    except (settings.SettingsError, OSError) as e:
        print(f"booknar: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
