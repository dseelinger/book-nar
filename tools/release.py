"""Cuts a release: renames `## Unreleased` in CHANGELOG.md to the version, builds the installer with
`tools/build-installer.py`, commits, tags, pushes main and the tag, and publishes a GitHub release
whose notes are that changelog section, with the installer attached.

  python tools/release.py patch|minor --title "<seven words or fewer>" [--dry-run]

Refuses unless: on main, the tree is clean, HEAD matches origin/main, `tools/suite.py` stamped HEAD,
and `## Unreleased` has at least one entry. No tag yet counts as v0.0.0.

Exit codes: 0 released, 1 refused or failed before anything left the machine, 3 pushed but the
GitHub release was not created.
"""

import argparse
import os
import re
import subprocess
import sys
import tempfile

SUITE_STAMP = "book-nar-suite-passed"
TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
UNRELEASED = "## Unreleased"
UNRELEASED_LINE = re.compile(r"^## Unreleased[ \t]*$", re.M)
NEXT_HEADING = re.compile(r"^## ", re.M)
VERSION_LINE = re.compile(r'^__version__\s*=\s*"[^"]*"', re.M)
UNSIGNED = ("The installer is not code-signed, so Windows SmartScreen warns when it is first run: choose "
            "**More info**, then **Run anyway**.")


def git(*args, check=True):
    return subprocess.run(["git", *args], capture_output=True, text=True, check=check).stdout.strip()


def refuse(message):
    print(f"release: {message}", file=sys.stderr)
    return 1


def newest_version():
    versions = [tuple(int(n) for n in m.groups()) for t in git("tag", "--list", "v*").splitlines()
                if (m := TAG.match(t))]
    return max(versions, default=(0, 0, 0))


def next_version(current, increment):
    major, minor, patch = current
    return (major, minor + 1, 0) if increment == "minor" else (major, minor, patch + 1)


def split_changelog(text):
    """(before, unreleased entries, after) around the `## Unreleased` section."""
    heading = UNRELEASED_LINE.search(text)
    following = NEXT_HEADING.search(text, heading.end())
    end = following.start() if following else len(text)
    return text[:heading.start()], text[heading.end():end].strip("\n"), text[end:]


def installer(version):
    return os.path.join("dist", f"book-nar-setup-{version}.exe")


def publish(tag, title, entries, asset, run=subprocess.run):
    """Creates the GitHub release for `tag` with `entries` and the unsigned-installer note as its
    notes, and the file `asset` attached. Returns gh's exit code."""
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as notes:
        notes.write(f"{entries}\n\n{UNSIGNED}\n")
    try:
        return run(["gh", "release", "create", tag, "--verify-tag", "--title", f"{tag} — {title}",
                    "--notes-file", notes.name, asset]).returncode
    finally:
        os.unlink(notes.name)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("increment", choices=["patch", "minor"])
    parser.add_argument("--title", required=True)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    os.chdir(git("rev-parse", "--show-toplevel"))
    if len(args.title.split()) > 7:
        return refuse("the title has more than seven words")
    if git("rev-parse", "--abbrev-ref", "HEAD") != "main":
        return refuse("not on main")
    if git("status", "--porcelain"):
        return refuse("the working tree has changes or untracked files")
    git("fetch", "origin", "main", "--tags", "--quiet")
    head = git("rev-parse", "HEAD")
    if head != git("rev-parse", "origin/main"):
        return refuse("HEAD does not match origin/main")
    stamp_path = git("rev-parse", "--git-path", SUITE_STAMP)
    stamp = open(stamp_path, encoding="ascii").read().strip() if os.path.isfile(stamp_path) else ""
    if stamp != head:
        return refuse("the full suite has not passed on HEAD; run python tools/suite.py")
    with open("CHANGELOG.md", encoding="utf-8") as f:
        changelog = f.read()
    if not UNRELEASED_LINE.search(changelog):
        return refuse("CHANGELOG.md has no '## Unreleased' heading")
    before, entries, after = split_changelog(changelog)
    if not entries:
        return refuse("'## Unreleased' has no entries")

    current = newest_version()
    version = ".".join(str(n) for n in next_version(current, args.increment))
    tag = f"v{version}"
    heading = f"## {version} — {args.title}"
    print(f"release: v{'.'.join(str(n) for n in current)} -> {tag}", flush=True)
    if args.dry_run:
        print(f"release: dry run; would write '{heading}' and publish:\n\n{entries}")
        return 0

    with open("CHANGELOG.md", "w", encoding="utf-8", newline="\n") as f:
        f.write(f"{before}{UNRELEASED}\n\n{heading}\n\n{entries}\n\n{after}".rstrip("\n") + "\n")
    staged = ["CHANGELOG.md"]
    init = os.path.join("booknar", "__init__.py")
    if os.path.isfile(init):
        with open(init, encoding="utf-8") as f:
            source = f.read()
        if VERSION_LINE.search(source):
            with open(init, "w", encoding="utf-8", newline="\n") as f:
                f.write(VERSION_LINE.sub(f'__version__ = "{version}"', source))
            staged.append(init)
    git("add", *staged)
    if subprocess.run([sys.executable, "tools/check-commit.py"]).returncode != 0:
        git("checkout", "HEAD", "--", *staged)
        return refuse("tools/check-commit.py failed on the release commit; nothing committed")
    if subprocess.run([sys.executable, "tools/build-installer.py", version]).returncode != 0:
        git("checkout", "HEAD", "--", *staged)
        return refuse("tools/build-installer.py failed; nothing committed")
    git("commit", "-m", f"Release {tag}", "-m", f"{args.title}.")
    git("tag", "-a", tag, "-m", f"{tag} — {args.title}")
    print(f"release: committed and tagged {tag}", flush=True)
    push = subprocess.run(["git", "push", "--atomic", "origin", "main", tag])
    if push.returncode != 0:
        return refuse(f"push refused; the release commit and tag {tag} are local only")
    print(f"release: pushed main and {tag}", flush=True)

    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as notes:
        notes.write(entries + "\n")
    created = subprocess.run(["gh", "release", "create", tag, "--verify-tag",
                              "--title", f"{tag} — {args.title}", "--notes-file", notes.name])
    os.unlink(notes.name)
    if created.returncode != 0:
        print(f"release: {tag} is pushed but the GitHub release was not created", file=sys.stderr)
        return 3
    print(f"release: published {tag}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
