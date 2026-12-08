---
name: release
description: Cut a book-nar patch or minor release with tools/release.py — check the branch and the suite stamp, choose a title from the unreleased changelog entries, rename `## Unreleased` to the version, build the Windows installer, commit, tag, push main and the tag, and publish a GitHub release whose notes are that changelog section, with the installer attached. When the suite stamp is missing, runs the gate and fixes forward first. Shows progress as a checklist. Use when the user invokes /release, /release patch or /release minor, or says "cut a release", "release a patch", "release a minor".
---

# Release

You cut the release with `tools/release.py` and say plainly whether it was published. The script
does the work; you keep a checklist and write one plain sentence as each stage finishes.

## The argument

- `patch` or `minor`.
- No argument: ask with `AskUserQuestion`, Patch or Minor, before anything else runs.
- `major`, or anything else: refuse. A major release is cut by the maintainer with the script.

The invocation is the confirmation, including for the push of `main` and the tag and the GitHub
release. Do not ask again.

## Turn the voice on first

Run `/voice Release`. `/voice off` stops it.

## The checklist

Set the list right after the argument with `mcp__ccd_turn__update_plan`:

1. Check the branch
2. Check the suite stamp
3. Choose the title
4. Commit and tag the release
5. Push main and the tag
6. Publish the GitHub release
7. Write the report

When a fix is needed, send the whole list again with these inserted after "Check the suite stamp":
"Fix <the failure, in a few words>", "Push the fix", "Run the suite again".

## Check the branch

```bash
git status --porcelain; git rev-parse --abbrev-ref HEAD
git fetch origin main --tags --quiet
git rev-list --left-right --count origin/main...HEAD
```

- Not on `main`, or the tree is dirty (untracked files count): report it and stop. Do not commit,
  stash or delete anything to get past it.
- Ahead of `origin/main` with a clean tree: push `main`.
- Behind: `git pull --ff-only`. Diverged: report it and stop.

## Check the suite stamp

```bash
python tools/release.py <patch|minor> --title "x" --dry-run
```

A refusal saying the full suite has not passed on `HEAD` means the gate has to run: follow
`/pre-release` (read `.claude/skills/pre-release/SKILL.md`) in this session, fixing forward, until
`tools/suite.py` stamps `HEAD`. Exit code 2 from the suite (Elite is running) stops the release:
report it. Any other refusal is reported as the script printed it, and the release stops.

## Choose the title

Read the entries under `## Unreleased` in `CHANGELOG.md` and write a title of seven words or fewer
naming what they share, literal, no flourish (`Resume survives a killed worker`). Where they share
nothing, name the largest.

## Cut it

```bash
python tools/release.py <patch|minor> --title "<title>"
```

Its lines map to the checklist: `vX -> vY` (the version), `committed and tagged`, `pushed main and
vY`, `published vY`. Before the commit it builds `dist/book-nar-setup-<version>.exe` with
`tools/build-installer.py`, which needs Inno Setup 6 and downloads its pinned files into
`build/downloads/` the first time. Exit 1 means it refused or failed before anything left the
machine: report the line it printed. Exit 3 means `main` and the tag are pushed but the GitHub release was not created:
read the `gh` error, fix what is outside the code (sign-in, network) and create it by hand with the
same title, the changelog section and the line `release.py` adds about SmartScreen as notes, and the
installer attached:

```bash
gh release create v<version> --verify-tag --title "v<version> — <title>" --notes-file <section file> dist/book-nar-setup-<version>.exe
```

Never move or delete a tag, never `--force`, and never weaken a test to get a release out. No Claude
attribution in the release notes.

## Output

The first line is a level-two heading:

```
## ✅ Release v<version> published
## ❌ Release v<version> stopped at <stage>
```

Under it, a short list: the version, the release URL
(`https://github.com/dseelinger/book-nar/releases/tag/v<version>`), the commits it contains since the
last tag (`git log --format='%h %s' <previous tag>..v<version>`), and anything still open. If there
were fixes, a table: the test, the cause in a clause, the commit subject.
