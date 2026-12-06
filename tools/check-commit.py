"""Checks the staged change, then stamps the staged tree so the pre-commit hook lets the commit through.

Refuses conflict markers in the staged diff, any tracked `.py` file that does not parse, and a
failing unit test. The pre-commit hook (.githooks/pre-commit) compares the stamp with
`git write-tree`. Stage the change first, then run this; staging anything afterwards needs another run.
"""

import ast
import os
import re
import subprocess
import sys

STAMP_NAME = "book-nar-checked-tree"
MARKER = re.compile(r"^(<{7}|>{7})( |$)")


def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout.strip()


def conflict_markers():
    """Each added line in the staged diff that opens or closes a merge conflict, as (path, line, text)."""
    diff = subprocess.run(
        ["git", "diff", "--cached", "-U0", "--no-color", "--no-ext-diff"],
        capture_output=True, encoding="utf-8", errors="replace", check=True).stdout
    found, path, line = [], None, 0
    for text in diff.splitlines():
        if text.startswith("+++ "):
            path = None if text == "+++ /dev/null" else text[4:].strip('"').removeprefix("b/")
        elif text.startswith("@@"):
            line = int(re.match(r"@@ -\S+ \+(\d+)", text).group(1))
        elif text.startswith("+") and path is not None:
            if MARKER.match(text[1:]):
                found.append((path, line, text[1:]))
            line += 1
    return found


def syntax_errors():
    """Each tracked or staged `.py` file that does not parse, as (path, message)."""
    errors = []
    for path in git("ls-files", "--cached", "--", "*.py").splitlines():
        if not os.path.isfile(path):
            continue
        with open(path, "rb") as f:
            source = f.read()
        try:
            ast.parse(source, filename=path)
        except SyntaxError as e:
            errors.append((path, f"line {e.lineno}: {e.msg}"))
    return errors


def unit_tests():
    """Runs the unit tests; True when they pass or there are none yet."""
    if not os.path.isdir(os.path.join("tests", "unit")):
        print("check-commit: no tests/unit folder yet, unit tests skipped", flush=True)
        return True
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
    command = [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests/unit", "-t", "."]
    print("check-commit:", " ".join(command[1:]), flush=True)
    code = subprocess.run(command, env=env).returncode
    return code in (0, 5)  # 5: no tests ran


def main():
    os.chdir(git("rev-parse", "--show-toplevel"))
    tree = git("write-tree")
    failed = False
    for path, line, text in conflict_markers():
        print(f"check-commit: {path}:{line}: conflict marker {text!r}", file=sys.stderr)
        failed = True
    for path, message in syntax_errors():
        print(f"check-commit: {path}: does not parse, {message}", file=sys.stderr)
        failed = True
    if failed or not unit_tests():
        print("check-commit: failed, no stamp written", file=sys.stderr)
        return 1
    if git("write-tree") != tree:
        print("check-commit: the index changed during the run, no stamp written", file=sys.stderr)
        return 1
    with open(git("rev-parse", "--git-path", STAMP_NAME), "w", encoding="ascii") as stamp:
        stamp.write(tree + "\n")
    print("check-commit: stamped", tree)
    return 0


if __name__ == "__main__":
    sys.exit(main())
