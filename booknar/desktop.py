"""`install`, `uninstall` and `launch`: book-nar as a Start menu app on Windows.

The shortcut runs `launch` with the `pythonw.exe` beside the settings' Python. `launch` starts
`serve` when no book-nar server answers on the port, then opens the page in an Edge app window.
Imports no audio or model library.
"""

import http.client
import json
import os
import shutil
import subprocess
import sys
import time

from booknar import settings, supervisor

NAME = "book-nar.lnk"
HOST, PORT = "127.0.0.1", 8470
LOG = "serve.log"
ANSWER_S = 20  # longer than Windows takes to refuse a connection, and than a status request takes
START_S = 60
EXITED_S = 10  # a server may exit because another one, still starting, holds the books folder
POLL_S = 0.5

# The values come from the environment, so no path is ever parsed as PowerShell.
SCRIPT = ("$ErrorActionPreference = 'Stop'; "
          "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:BOOKNAR_LINK); "
          "$s.TargetPath = $env:BOOKNAR_TARGET; "
          "$s.Arguments = $env:BOOKNAR_ARGUMENTS; "
          "$s.WorkingDirectory = $env:BOOKNAR_FOLDER; "
          "$s.Save()")


class DesktopError(Exception):
    pass


# The shortcuts.

def program(python):
    """The full path of the settings' `python`, which may be a bare name on PATH."""
    path = python if os.path.dirname(python) else shutil.which(python)
    if not path or not os.path.isfile(path):
        raise DesktopError(f"{python}: no such program; check \"python\" in the settings")
    return os.path.abspath(path)


def shortcut(python, settings_file, folder=settings.REPO):
    """`{"target", "arguments", "folder"}` of the shortcut that starts book-nar from `folder`, which
    holds the `booknar` package. `python` is the full path of a `python.exe`."""
    return {"target": os.path.join(os.path.dirname(python), "pythonw.exe"),
            "arguments": subprocess.list2cmdline(["-B", "-m", "booknar", "--settings",
                                                  os.path.abspath(settings_file), "launch"]),
            "folder": folder}


def make_link(path, spec):
    env = dict(os.environ, BOOKNAR_LINK=path, BOOKNAR_TARGET=spec["target"],
               BOOKNAR_ARGUMENTS=spec["arguments"], BOOKNAR_FOLDER=spec["folder"])
    done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", SCRIPT],
                          env=env, capture_output=True, text=True, errors="replace")
    if done.returncode:
        raise DesktopError(f"{path}: cannot create the shortcut: {done.stderr.strip()}")


def known_folders():
    """The user's Start menu programs folder and desktop, wherever they have been redirected to."""
    import ctypes

    found = []
    for csidl in (0x02, 0x10):  # CSIDL_PROGRAMS, CSIDL_DESKTOPDIRECTORY
        buffer = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buffer):
            raise DesktopError("cannot find the Start menu and desktop folders")
        found.append(buffer.value)
    return found


def install(folders, spec, make=make_link):
    """Writes the shortcut `spec` describes into each of `folders` and returns the paths written."""
    if not os.path.isfile(spec["target"]):
        raise DesktopError(f"{spec['target']}: not found; book-nar starts with the pythonw.exe beside "
                           f"\"python\"")
    paths = [os.path.join(folder, NAME) for folder in folders]
    for path in paths:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        make(path, spec)
    return paths


def uninstall(folders):
    """Removes the shortcut from each of `folders` and returns the paths removed."""
    removed = []
    for folder in folders:
        path = os.path.join(folder, NAME)
        try:
            os.remove(path)
        except FileNotFoundError:
            continue
        removed.append(path)
    return removed


# The launcher.

def check(port=PORT, timeout=ANSWER_S):
    """What is on the port: "book-nar", "other" for anything else that accepts a connection, or None
    when nothing does."""
    connection = http.client.HTTPConnection(HOST, port, timeout=timeout)
    try:
        try:
            connection.connect()
        except OSError:
            return None
        try:
            connection.request("GET", "/api/status")
            reply = connection.getresponse()
            ours = (reply.status == 200 and (reply.getheader("Server") or "").startswith("booknar")
                    and "state" in json.loads(reply.read()))
        except (OSError, ValueError, TypeError, http.client.HTTPException):
            return "other"
        return "book-nar" if ours else "other"
    finally:
        connection.close()


def server_command(python, settings_file, port=PORT):
    return [python, "-B", "-m", "booknar", "--settings", settings_file, "serve", "--port", str(port)]


def start_server(command, log, hf_home, folder=settings.REPO):
    """Starts `command` in `folder` with a console that has no window, which its workers inherit,
    appending its output to the file `log`."""
    env = supervisor.worker_env(hf_home=hf_home)
    env["PYTHONUNBUFFERED"] = "1"
    os.makedirs(os.path.dirname(log), exist_ok=True)
    with open(log, "ab") as out:
        return subprocess.Popen(command, cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=out,
                                stderr=subprocess.STDOUT,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def edge():
    """Edge's path, or None."""
    for root in ("ProgramFiles(x86)", "ProgramFiles"):
        path = os.path.join(os.environ.get(root, ""), "Microsoft", "Edge", "Application", "msedge.exe")
        if os.path.isabs(path) and os.path.isfile(path):
            return path
    return shutil.which("msedge")


def open_window(url):
    """Opens `url` in an Edge app window, or in the default browser without Edge."""
    found = edge()
    if found:
        subprocess.Popen([found, f"--app={url}"], close_fds=True)
    else:
        import webbrowser

        webbrowser.open(url)


def report(message):
    """Shows `message` to a user who may have no console."""
    if sys.stderr is not None:
        print(f"booknar: {message}", file=sys.stderr, flush=True)
        if sys.stderr.isatty():
            return
    if os.name == "nt":
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message, "book-nar", 0x10)


def launch(start, *, port=PORT, log, check=check, window=open_window, report=report, clock=time.monotonic,
           sleep=time.sleep):
    """Opens the page of the server on `port`, calling `start()` first when nothing is there; it
    returns the server's process. Returns 0, or 1 after reporting why no window was opened."""
    found = check(port)
    if found is None:
        process = start()
        deadline = clock() + START_S
        exited = False
        while found != "book-nar":
            if not exited and process.poll() is not None:
                exited, deadline = True, min(deadline, clock() + EXITED_S)
            if clock() >= deadline:
                what = "stopped while starting" if exited else f"did not answer within {START_S} s"
                report(f"the book-nar server {what}. See {log}")
                return 1
            sleep(POLL_S)
            found = check(port)
    if found != "book-nar":
        report(f"another program is using port {port}, so book-nar cannot start")
        return 1
    window(f"http://{HOST}:{port}/#listen")
    return 0
