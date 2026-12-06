---
name: pre-release
description: Run book-nar's release gate before a release is cut — the full test suite, unit and integration, exactly as tools/release.py requires it — fix what fails, push main once it is green, and leave HEAD stamped so /release can cut it. Tags and publishes nothing. Use when the user invokes /pre-release, or says "check the suite before I release", "is the tree green", "run the full suite", "get this ready to cut".
---

# Pre-release

You run the gate `tools/release.py` requires, so a failure is found here rather than during the
release. What you deliver is a green suite, the fixes that made it green, `origin/main` carrying
them, the suite stamp on `HEAD`, and a straight answer on whether the release will be refused for
another reason.

`/pre-release` carries no argument. Start in the turn it arrives in.

## Turn the voice on first

Run `/voice Pre-release`. The integration tests load a model and take minutes.
`/voice off` stops it.

## The gate is one command

```bash
python tools/suite.py
```

It runs the unit tests, then the integration tests under the voices venv, and writes the stamp
`tools/release.py` checks, but only when the suite passes on a clean tree whose `HEAD` did not move.
Run it in the background. Exit code 2 means `EliteDangerous64.exe` is running: the integration tests
were not started. Say so and stop; never work around the guard.

## Three kinds of failure

- **A unit test.** Decide whether the test or the code is wrong. Default to the code.
- **An integration test.** Same, and read the run's output before guessing: a model, a path or
  ffmpeg can fail for reasons outside the code (a missing weights folder is the machine, not the
  code; report it).
- **A check-commit refusal** (a file that does not parse, a conflict marker). Fix the file.

## Never fix a test by weakening it

Deleting it, skipping it, loosening an assertion or widening a tolerance ships the defect. If a test
makes a wrong claim, name the claim and say why it is wrong before you touch it.

Run each failure by itself before diagnosing it:

```bash
python -B -m unittest tests.unit.<module>.<Class>.<test>
```

A test that fails in the suite and passes alone is shared state or ordering. Report it; do not call
it green.

## Work the loop small

After a fix, re-run the one module, not the suite. Delegate a run to `test-runner` and a fix whose
cause and fix are already named to `implementer`, one at a time. The suite comes back once, at the
end, after the fixes are committed, and only that run counts.

## Commit the fixes

The repository's form (AGENTS.md, **House conventions**), no attribution trailer. A fix that changes
what the maintainer sees, hears or can do gets a `CHANGELOG.md` entry under `## Unreleased` in the
same commit. Stage, run `python tools/check-commit.py`, then commit.

## Push once, at the end

Once every fix is committed and the final suite run is green, push `main`. Green first, then push;
the stamp is on `HEAD`, which the push does not change.

```bash
git fetch origin
git log --format='%h %s' origin/main..main
git push origin main
```

List what went by subject, including commits this session did not write. Push `main` only; no tags.

## What else refuses the release

`tools/release.py` refuses when any of these is false. Check them after the push and report only the
ones that fail:

- The working tree is clean, untracked files included. Name a stray file; do not commit it or add it
  to `.gitignore` uninvited.
- The branch is `main`, and `HEAD` matches `origin/main`.
- The suite stamp names `HEAD`.
- `CHANGELOG.md` has entries under `## Unreleased`.

## Output

Short, in this order:

1. One line: green or not, and how long the suite took.
2. A failures table, only when there were failures: module, test, the cause in a clause, what you
   did. Anything not fixed is a row too.
3. What was pushed, or one line saying nothing was.
4. The preconditions still false, one line each.
5. When green, the release line: `/release patch` or `/release minor`. A capability added or removed
   under `## Unreleased` makes it minor.

## What this does not do

It tags nothing, publishes nothing, renames no changelog heading and chooses no version.
