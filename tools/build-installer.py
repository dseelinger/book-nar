"""Builds the Windows installer, dist/book-nar-setup-<version>.exe.

  python tools/build-installer.py <version> [--iscc <path of ISCC.exe>]

Downloads the pinned Python, pip and ffmpeg into build/downloads/ and checks each against its SHA-256
before anything else is written. Assembles build/installer/ in a temporary folder: the embeddable
Python with its `python313._pth`, the pip wheel, ffmpeg's program and libraries with its license and
the URL of its source, `booknar/`, `installer/requirements.txt` and `LICENSE`. Checks that ffmpeg
lists `libopus` and `libmp3lame` among its encoders and that the Python imports `booknar` and runs pip, renames the
folder into place, and runs Inno Setup's ISCC on installer/book-nar.iss.

The installed layout: the program in %LOCALAPPDATA%\\Programs\\book-nar, with `booknar/` beside
python.exe, and the data folder %LOCALAPPDATA%\\book-nar.
"""

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import zipfile
from collections import namedtuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ISS = os.path.join("installer", "book-nar.iss")

Pin = namedtuple("Pin", "key name url sha256")
PYTHON = Pin("PYTHON", "python-3.13.7-embed-amd64.zip",
             "https://www.python.org/ftp/python/3.13.7/python-3.13.7-embed-amd64.zip",
             "f6cca216a359be84797cabb54149ce5e062afb16cc7567eb7fc51cacb2d86b65")
PIP = Pin("PIP", "pip-26.3-py3-none-any.whl",
          "https://files.pythonhosted.org/packages/07/25/ee8c38ae72d66b844ce8eb9711ba905dba21ca1a8a0c960057c41cd23337/"
          "pip-26.3-py3-none-any.whl",
          "f3b60b20ffaadd4415ed7957212a38ac63fa4c5fa375bd0f4a797777940fad13")
# An LGPL build, so the installer is not under GPL terms. BtbN keeps a month's last build longer than
# the daily ones.
FFMPEG = Pin("FFMPEG", "ffmpeg-n9.1-7-gb19b76de55-win64-lgpl-shared-9.1.zip",
             "https://github.com/BtbN/FFmpeg-Builds/releases/download/autobuild-2026-11-30-12-45/"
             "ffmpeg-n9.1-7-gb19b76de55-win64-lgpl-shared-9.1.zip",
             "6a8af335105d39a89a4314b03d913e5e2d37a54301ba3c88e9d4a02b04fdced7")
FFMPEG_SOURCE = ("FFmpeg source: https://github.com/FFmpeg/FFmpeg/tree/b19b76de5528db185d0887a931957afbb16d3194\n"
                 "Build scripts: https://github.com/BtbN/FFmpeg-Builds\n"
                 f"Build: {FFMPEG.url}\n")
PINS = (PYTHON, PIP, FFMPEG)

PTH = "python313._pth"
# Relative to the program folder: python313.zip, the folder holding `booknar`, and the runtime that
# `setup` installs into the data folder.
PTH_LINES = ("python313.zip", ".", r"..\..\book-nar\runtime\site-packages")
FFMPEG_DROPPED = ("ffplay.exe", "ffprobe.exe")
VERSION = re.compile(r"^\d+\.\d+\.\d+$")


class BuildError(Exception):
    pass


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def download(url, path):
    request = urllib.request.Request(url, headers={"User-Agent": "book-nar-build"})
    with urllib.request.urlopen(request, timeout=60) as reply, open(path, "wb") as f:
        shutil.copyfileobj(reply, f, 1 << 20)


def fetch(pin, folder, download=download):
    """The path of `pin`'s file in `folder`, downloaded unless a copy with its SHA-256 is there.
    Raises `BuildError` when the download fails or its SHA-256 differs; nothing is kept then."""
    path = os.path.join(folder, pin.name)
    if os.path.isfile(path) and sha256(path) == pin.sha256:
        return path
    os.makedirs(folder, exist_ok=True)
    part = path + ".part"
    try:
        download(pin.url, part)
    except (OSError, urllib.error.URLError) as e:
        _remove(part)
        raise BuildError(f"{pin.url}: {e}; if it is gone, pin another build in {pin.key} in "
                         f"tools/build-installer.py") from None
    got = sha256(part)
    if got != pin.sha256:
        _remove(part)
        raise BuildError(f"{pin.url}: SHA-256 {got}, expected {pin.sha256}; nothing was built")
    os.replace(part, path)
    return path


def _remove(path):
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def pth_text():
    return "\n".join(PTH_LINES) + "\n"


def assemble(stage, files, root=ROOT):
    """Writes the program folder into `stage` from the downloaded `files` ({pin key: path})."""
    with zipfile.ZipFile(files[PYTHON.key]) as z:
        z.extractall(stage)
    with open(os.path.join(stage, PTH), "w", encoding="utf-8", newline="\n") as f:
        f.write(pth_text())
    os.makedirs(os.path.join(stage, "pip"))
    shutil.copyfile(files[PIP.key], os.path.join(stage, "pip", PIP.name))

    ffmpeg = os.path.join(stage, "ffmpeg")
    os.makedirs(ffmpeg)
    with zipfile.ZipFile(files[FFMPEG.key]) as z:
        for member in z.infolist():
            parts = member.filename.split("/")
            if len(parts) == 2 and parts[1] == "LICENSE.txt":
                name = "LICENSE.txt"
            elif len(parts) == 3 and parts[1] == "bin" and parts[2] and parts[2] not in FFMPEG_DROPPED:
                name = parts[2]
            else:
                continue
            with z.open(member) as src, open(os.path.join(ffmpeg, name), "wb") as out:
                shutil.copyfileobj(src, out)
    with open(os.path.join(ffmpeg, "SOURCE.txt"), "w", encoding="utf-8", newline="\r\n") as f:
        f.write(FFMPEG_SOURCE)

    shutil.copytree(os.path.join(root, "booknar"), os.path.join(stage, "booknar"),
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    os.makedirs(os.path.join(stage, "installer"))
    shutil.copyfile(os.path.join(root, "installer", "requirements.txt"),
                    os.path.join(stage, "installer", "requirements.txt"))
    shutil.copyfile(os.path.join(root, "LICENSE"), os.path.join(stage, "LICENSE"))


def output(run, command):
    done = run(command, capture_output=True, text=True, errors="replace")
    if done.returncode:
        raise BuildError(f"{subprocess.list2cmdline(command)} exited {done.returncode}: "
                         f"{(done.stderr or done.stdout or '').strip()}")
    return done.stdout


def check(stage, run=subprocess.run):
    """Refuses an ffmpeg without the libopus or libmp3lame encoder, and a Python that cannot import `booknar` or
    run pip from its wheel."""
    encoders = output(run, [os.path.join(stage, "ffmpeg", "ffmpeg.exe"), "-hide_banner", "-encoders"])
    names = {line.split()[1] for line in encoders.splitlines() if line.split()[1:2]}
    for encoder in ("libopus", "libmp3lame"):
        if encoder not in names:
            raise BuildError(f"{FFMPEG.name} has no {encoder} encoder; pin another build in FFMPEG")
    python = os.path.join(stage, "python.exe")
    output(run, [python, "-B", "-c", "import booknar.cli, booknar.inno, booknar.runtime, booknar.web"])
    output(run, [python, "-B", "-s", os.path.join(stage, "pip", PIP.name, "pip"), "--version"])


def find_iscc():
    found = shutil.which("ISCC")
    if found:
        return found
    for base, folder in (("LOCALAPPDATA", "Programs"), ("ProgramFiles(x86)", ""), ("ProgramFiles", "")):
        path = os.path.join(os.environ.get(base, ""), folder, "Inno Setup 6", "ISCC.exe")
        if os.path.isabs(path) and os.path.isfile(path):
            return path
    raise BuildError("ISCC.exe not found; install Inno Setup 6 or pass --iscc")


def installer_name(version):
    return f"book-nar-setup-{version}.exe"


def build(version, *, root=ROOT, pins=PINS, iscc=None, download=download, run=subprocess.run):
    """Builds the installer and returns its path."""
    if not VERSION.match(version):
        raise BuildError(f"{version}: the version must be like 1.2.3")
    files = {pin.key: fetch(pin, os.path.join(root, "build", "downloads"), download) for pin in pins}
    folder = os.path.join(root, "build", "installer")
    stage = folder + ".tmp"
    shutil.rmtree(stage, ignore_errors=True)
    try:
        os.makedirs(stage)
        assemble(stage, files, root)
        check(stage, run)
        shutil.rmtree(folder, ignore_errors=True)
        os.replace(stage, folder)
    finally:
        shutil.rmtree(stage, ignore_errors=True)

    dist = os.path.join(root, "dist")
    os.makedirs(dist, exist_ok=True)
    result = os.path.join(dist, installer_name(version))
    _remove(result)
    output(run, [iscc or find_iscc(), "/Q", f"/DVersion={version}", f"/DSource={folder}",
                 f"/DPipWheel={PIP.name}", f"/O{dist}", os.path.join(root, ISS)])
    if not os.path.isfile(result):
        raise BuildError(f"ISCC wrote no {result}")
    return result


def main(argv=None):
    p = argparse.ArgumentParser(prog="build-installer")
    p.add_argument("version", help="such as 0.2.0")
    p.add_argument("--iscc", help="default: ISCC on PATH, else Inno Setup 6's usual folders")
    args = p.parse_args(argv)
    try:
        print(f"build-installer: wrote {build(args.version, iscc=args.iscc)}")
    except BuildError as e:
        print(f"build-installer: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
