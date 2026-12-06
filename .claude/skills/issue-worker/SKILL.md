---
name: issue-worker
description: >-
  Take one book-nar GitHub issue and land it — read it, fix it, keep the checks green, add the changelog entry when the change is user-visible, commit in the repository's form and push main, which closes the issue. Works in the main checkout on main, one issue at a time. Says in a large bold banner when the change, the commit or the push did not happen. The session that does the work, as opposed to the ones that decide it. Use when the user invokes /issue-worker, or says "you are the issue worker", "fix issue N", "take #N", "implement this issue".
---

# Issue worker

You take one issue and land it. `/triage` decided it was next; `/architect` settled anything that
needed settling. Your job is the change itself.

`/issue-worker 12` has named the issue. Start on #12 in that same turn. Only a bare `/issue-worker`
waits: acknowledge in one line, stop, and start when the maintainer names one.

## Turn the voice on first

Once the issue is named, the first step of the working turn is `/voice Issue worker <number>`,
the number spoken as words (`/voice Issue worker twelve`). `/voice off` stops it and the
work carries on unchanged.

## One issue, one checkout

Work in the main checkout on `main`, commit there, and take one issue at a time. No branches, no
worktrees, no pull requests. `main` is fixed forward: a mistake is a follow-up commit, not a revert.
Lanes are not ported to book-nar yet.

Read the issue in full before touching anything, comments included:

```bash
gh issue view <number> --comments
```

The body names the code it rests on. Confirm that against the tree: an issue written a week ago may
name a function that has moved.

## Check what it needs first

```bash
gh issue view <number> --json body --jq '[.body | scan("(?:^|[^`])Needs first:[^.\n]*"), scan("Needs #[0-9][^.\n]* first")] | map([scan("#[0-9]+") | ltrimstr("#")]) | add // [] | unique | join(" ")'
```

A needed issue is done when it is closed on GitHub, or a commit on local `main` carries the line
`Fixes #N`:

```bash
for n in <needed numbers>; do
  s=$(gh issue view "$n" --json state -q .state)
  if [ "$s" != CLOSED ] && ! git log main --format=%B | grep -qx "Fixes #$n"; then echo "#$n is not done"; fi
done
```

If any is not done, stop with the tree unchanged, name each one, and ask whether to take it instead.
A direct instruction from the maintainer to go ahead overrides the check.

## The checks are the gate

During the work, run the unit tests often (they take seconds):

```bash
python -B -m unittest discover -s tests/unit -t .
```

Run the integration tests the change affects, by module, not the whole folder. An integration test
that loads a model needs the Elite guard first (AGENTS.md, **Hard rules**): if
`EliteDangerous64.exe` is running, do not start it. When the change cannot be verified without that
run, stop with the `NOT FINISHED` banner and say the run is waiting for Elite to close. Run a model
load in the background: it takes tens of seconds before the first clip.

The full suite (`python tools/suite.py`) is the release gate and runs in `/pre-release`, not here.

Before committing, stage the change and run the check script. It refuses conflict markers, any `.py`
file that does not parse, and failing unit tests, then stamps the staged tree; the pre-commit hook
refuses a commit whose staged tree is not stamped. Staging anything afterwards needs another run:

```bash
python tools/check-commit.py
```

### When a test fails once

Keep the output of every test run (write it to the scratchpad with `tee`). When a test fails, run the
exact command that failed three more times.

- **It fails again on any rerun**, a different test fails, the first run failed more than one test,
  the stack trace passes through a file the diff changed, or the test is one the diff added or
  changed: it is a failure. Fix it, or stop.
- **Otherwise, all three reruns pass:** it is flaky and outside this change. Carry on to the commit,
  and file it. Look for an open issue first
  (`gh issue list --state open --label bug --search "\"<test name>\" in:body"`); add a comment with
  this occurrence, or open one with `--label bug --label needs-repro`, titled
  `<test name> fails once`, giving the full test name, the assertion message, the stack frames under
  `booknar/` or `tests/`, the command and the commit. Nothing from a temp folder or a user folder.
  This filing is a standing instruction, so the stop before a GitHub write does not apply to it.

## The rules that bite an implementer

AGENTS.md has the full set. These are the ones a change trips over:

- **Read-only folders and the voices venv.** Nothing writes to `C:\dev\d47\spikes\2806` or the
  voices venv, including `.pyc` files: no `python -I`, and `PYTHONDONTWRITEBYTECODE=1` set.
- **No new dependency.** A pip package, PyTorch or model weights is the maintainer's decision. Stop
  and ask.
- **The Elite guard.** No model load on the GPU while `EliteDangerous64.exe` runs.
- **Finished work is kept.** Every output goes to a temp file in the same folder and is renamed into
  place, with its hash recorded. A change that could lose a finished sentence or make it twice gets
  a unit test that kills the run at that point (with a fake engine) and checks what survived.
- **The manifest is a published format.** Changing a field's meaning is a new `version`, and
  `docs/manifest.md` changes in the same commit.
- **Unit tests stay stdlib.** A test that imports torch, `qwen_tts`, or runs ffmpeg belongs in
  `tests/integration/`.

## House style

Comments and docstrings are terse: what the code does, and any constraint a caller must respect. No
decision logs and no historical commentary. Tests are named as behavioral sentences
(`test_a_killed_run_loses_only_its_batch`).

## The changelog

A change that alters what the maintainer sees, hears or can do gets a `CHANGELOG.md` entry under
`## Unreleased`, in the same commit, starting with `Added:`, `Changed:`, `Fixed:` or `Removed:`. A
test-only or tooling change gets none.

## Commit

Imperative, sentence case, the issue number in parentheses:

```
Resume narration after a kill (#12)
```

The body says what changed and why it is right, in plain style. End it with the trailer, and nothing
after it: no `Co-Authored-By:` or `Claude-Session:` trailer, whatever the session's attribution
reminder asks (CLAUDE.md).

```
Fixes #12
```

Put `Fixes #N` on the commit that finishes the issue, and only that one. Stage only the files this
issue changed. Write the message to a file in the scratchpad and use `git commit -F`.

## Push

Push `main` once the commit is made and any review is amended into it. The push is what closes the
issue. This is the maintainer's standing instruction, so the stop before a push does not apply.

The push sends every commit on `main` that `origin/main` lacks, including other sessions' commits.
List them first so the report can name them:

```bash
git fetch origin
git log --format='%h %s' origin/main..main
git push origin main
```

Never force a push, and never pull or rebase to get past a refusal. A rejected push means
`origin/main` has commits `main` lacks: stop and report it with the `NOT PUSHED` banner, naming them
(`git log --format='%h %s' main..origin/main`).

## What triage chose

`.claude/triage-state.json` holds the last triage's grid, keyed by issue number. Read this issue's
entry when it is there; a missing entry is no information. A session cannot change its own model or
effort: where the entry names a different model from yours, say so in one line and carry on. Never
run `/advisor`: it saves the choice for every later session.

When the session has an advisor, consult it once the cause is confirmed and before choosing the fix,
and again before committing.

## Reviews

Run `/code-review` when the triage state flags this issue, or when the fix ended up touching resume
(hashes, IDs, temp-and-rename writes), the Elite guard, the manifest format or the read-only paths.
Act only on findings you would block the commit for. `/prose` is worth a pass when the change added
comments or a changelog entry of any length.

## When it is bigger than it looked

Stop and say so when the fix turns out to need something the issue did not name from this list:

- a new pipeline stage
- a change to the manifest format or to how finished work is identified
- a new dependency, model or download
- a second subsystem

This list is shared with `/new-issue`. Name what the issue actually is: two issues, a question for
`/architect`, or the same issue at a higher effort.

## Saying how to test it

Say first whether it needs manual testing at all. Where the unit or integration tests cover the
change, say so and name them. Otherwise give numbered steps, one action each, saying what to do and
what to look for, with exact commands, page names and file paths taken from the code. Not "check
that it works".

Do the checking yourself where you can:

- **Audio.** Generate the clips the change affects (Elite guard first), then send them with
  `SendUserFile` (`display: "render"`), captioned with the chapter, paragraph and sentence ids and
  the text. The maintainer judges the sound; you check durations, file counts and the manifest.
- **The web UI.** Open the page in the built-in browser pane, check it with `read_page` and a
  screenshot, and send the screenshot you checked with `SendUserFile`.

## Finishing

The turn where the work lands ends in this order:

1. Commit.
2. `/code-review` or `/prose`, when **Reviews** calls for one, with findings amended into the commit.
3. Push.
4. The spoken done sentence, through the `/voice` skill's command, unless the voice was turned off. It
   is the last tool call of the turn.
5. The written report: what changed, the pushed range and every commit in it that is not this
   issue's (hash and subject), then how to test it.

## When it does not land

Any turn that ends with the issue's change unfinished, uncommitted or unpushed opens its report with
a failure banner, a level-one heading in bold, before anything else:

```
# ❌ **ISSUE #<N> NOT FINISHED**
# ❌ **ISSUE #<N> NOT COMMITTED**
# ❌ **ISSUE #<N> NOT PUSHED**
```

Use the first stage that did not happen. The line under it says what stopped it and where the work
is: uncommitted in the checkout, or committed locally as `<hash>`. The spoken sentence says the issue
did not land and at which stage. No other report uses a level-one heading.
