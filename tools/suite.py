"""Runs the full test suite, unit then integration, and stamps HEAD when it passes on a clean tree.

`/pre-release` runs this and `tools/release.py` refuses a HEAD without the stamp. Integration tests
run under the voices venv (read-only, see AGENTS.md) and are refused while Elite Dangerous runs.

Exit codes: 0 passed, 1 failed, 2 Elite Dangerous is running or the check for it failed.
"""

import glob
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from booknar import guard  # noqa: E402

STAMP_NAME = "book-nar-suite-passed"
VOICES_PYTHON = r"C:\dev\the-heavens-declare\data\spikes\voices\venv\Scripts\python.exe"
ELITE = guard.ELITE


def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout.strip()


def run(label, python, folder, extra_env):
    if not glob.glob(os.path.join(folder, "**", "test_*.py"), recursive=True):
        print(f"suite: {label}: no tests yet", flush=True)
        return True
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", **extra_env)
    command = [python, "-B", "-m", "unittest", "discover", "-s", folder, "-t", "."]
    print(f"suite: {label}:", " ".join(command[1:]), flush=True)
    return subprocess.run(command, env=env).returncode in (0, 5)


def main():
    os.chdir(git("rev-parse", "--show-toplevel"))
    head = git("rev-parse", "HEAD")
    if not run("unit", sys.executable, os.path.join("tests", "unit"), {}):
        print("suite: FAILED (unit)", file=sys.stderr)
        return 1
    integration = os.path.join("tests", "integration")
    if glob.glob(os.path.join(integration, "**", "test_*.py"), recursive=True):
        try:
            found = guard.running([ELITE])
        except OSError as e:
            print(f"suite: {e}; integration tests not started", file=sys.stderr)
            return 2
        if found:
            print(f"suite: {ELITE} is running; integration tests not started", file=sys.stderr)
            return 2
    hf_home = os.path.abspath(".hf-home")
    os.makedirs(hf_home, exist_ok=True)
    env = {"HF_HOME": hf_home, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
           "HF_HUB_DISABLE_SYMLINKS_WARNING": "1"}
    if not run("integration", VOICES_PYTHON, integration, env):
        print("suite: FAILED (integration)", file=sys.stderr)
        return 1
    if git("status", "--porcelain"):
        print("suite: PASSED on a tree with changes; no stamp written")
        return 0
    if git("rev-parse", "HEAD") != head:
        print("suite: PASSED but HEAD moved during the run; no stamp written")
        return 0
    with open(git("rev-parse", "--git-path", STAMP_NAME), "w", encoding="ascii") as stamp:
        stamp.write(head + "\n")
    print("suite: PASSED, stamped", head)
    return 0


if __name__ == "__main__":
    sys.exit(main())
