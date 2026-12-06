# AGENTS.md

## What book-nar is

A tool that turns public-domain books into narrated audio with Qwen3-TTS. It runs overnight on the
maintainer's PC while the GPU is idle, writes one Opus file per chapter and a versioned JSON
manifest a player can read. MIT license (`LICENSE`); Qwen3-TTS is Apache-2.0.

Planned direction: a local web UI, then OCR of scanned originals and a translation stage, so a
free work in another language can be translated into English and then narrated. The pipeline is a
chain of resumable stages: source, OCR, text, translation, narration text, audio, manifest.

## Writing style

Mannered prose substitutes metaphor and flourish for direct statement. Instead
of "a parameter worth varying," the mannered writer produces "a dial worth
turning." Instead of "this point still matters," they write "this point earns
its keep." The phrases exist to display the writer, not to convey the idea,
and readers can tell. That is why mannered prose irritates: it makes the
reader work harder so the writer can perform. It is also imprecise. Metaphors
drag in connotations the writer did not choose and cannot control. The fix is
to say what you mean. When a literal phrase is available, use it.

Apply this to comments, commit messages, docstrings, issue bodies, the changelog and any prose you
write, not to code identifiers or established technical terms. Use American spelling.

## When to stop

Keep going when a step needs no input. Stop first before anything that leaves this checkout: a
push, a GitHub write, files outside the repository, a download of a package or model weights, or a
run that loads a model on the GPU while Elite Dangerous is running. The skills in `.claude/skills/`
name the standing exceptions (for example, `/issue-worker` pushes `main`).

## Hard rules

- **Read-only reference folders.** Never write to `C:\dev\d47\spikes\2806` or to
  `C:\dev\the-heavens-declare\data\spikes\voices`. Running that venv's `python.exe` and reading its
  weights is allowed. Set `HF_HOME` to a folder inside book-nar, set `PYTHONDONTWRITEBYTECODE=1`,
  run with `HF_HUB_OFFLINE=1`, and pass model paths explicitly. Do not run it with `python -I`, which
  ignores `PYTHONDONTWRITEBYTECODE`; use `-B`. Install nothing into it.
- **No new dependency without the maintainer.** The voices venv is not book-nar's. A pip package,
  PyTorch or model weights need the maintainer's decision first. The standard library and ffmpeg
  (on PATH, with libopus) are available.
- **The Elite guard.** Qwen and Elite Dangerous cannot share the GPU: the game becomes unplayable.
  Before anything loads a model on the GPU, a narration run, an integration test or a benchmark,
  check that `EliteDangerous64.exe` is not running:

  ```
  tasklist /FI "IMAGENAME eq EliteDangerous64.exe"
  ```

  If it is running, do not start the run.
- **A finished sentence is never generated twice.** Every stage writes its output to a temporary
  file in the same folder and renames it into place, and records a hash of its input, model and
  settings. A change that can lose finished work or redo it silently is a defect.
- **The manifest is a published format.** `docs/manifest.md` documents it, and it carries a
  `format` and an integer `version`. Adding an optional field keeps the version. Removing or
  changing the meaning of a field is a new version, and the document changes in the same commit.
- **Generated audio, model caches and weights are never committed.** `.gitignore` covers `books/`,
  `.hf-home/` and the audio formats.

## Build and test

There is no build step. Tests use the standard library's `unittest`.

- **Unit tests** live in `tests/unit/`. They import no third-party package, load no model, use no
  network and run no external program. A temporary folder is allowed. Run them with any Python 3.12
  or later:

  ```
  python -B -m unittest discover -s tests/unit -t .
  ```

- **Integration tests** live in `tests/integration/`: anything that needs the voices venv, the
  GPU, ffmpeg or the network. They run through `python tools/suite.py`, which checks the Elite
  guard first. The full suite (unit and integration) is the release gate, not a working loop.

A git pre-commit hook (`.githooks/pre-commit`) refuses a commit unless `python tools/check-commit.py`
has checked the staged tree: no conflict markers, every `.py` file parses, and the unit tests pass.
Stage, run the script, then commit; staging anything more needs another run. A new clone sets
`git config core.hooksPath .githooks`.

When fixing a failing test, never weaken it: deleting it, skipping it, loosening an assertion or
widening a tolerance ships the defect. If the test makes a wrong claim, name the claim and say why
it is wrong before changing it.

## House conventions

- **Comments and docstrings are terse.** State what the code does and any constraint a caller must
  respect. No decision logs, no historical commentary ("this used to…"), no docstring that restates
  the signature. If a constraint needs a paragraph, write a test that fails when it is broken.
- **Tests are named as behavioral sentences**, such as `test_a_killed_run_loses_only_its_batch`.
- **The changelog.** A change that alters what the maintainer sees, hears or can do gets an entry in
  `CHANGELOG.md` under `## Unreleased`, in the same commit. A test-only or tooling change gets none.
  `/release` turns the heading into the version.
- **Commits.** Imperative, sentence case, the issue number in parentheses when the commit closes one
  (`Resume narration after a kill (#12)`). The body says what changed and why it is right. The
  commit that finishes an issue ends with the trailer `Fixes #12` and nothing after it.
