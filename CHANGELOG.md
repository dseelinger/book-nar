# Changelog

<!--
  Newest first. Entries for work not yet released go under the Unreleased heading; /release moves
  them under a new "<version> — <title>" heading. Each entry starts with Added:, Changed:, Fixed: or
  Removed:.
-->

## Unreleased

- Added: `run.ps1 import` reads a book from a `chapters.json` into `books/<slug>/book.json`, with an ID,
  word count and SHA-256 for every chapter, paragraph and sentence, and `run.ps1 voice import` records
  the narrator clip, its reference text and how it was designed.
- Added: `run.ps1 narrate` generates a book's pending sentences with Qwen3-TTS in batches, one FLAC per
  sentence under `work/`, and prints one progress line per batch with the speed and the estimated
  finish. A stopped run loses no finished sentence, and a rerun generates only the sentences that are
  not done.
- Added: `run.ps1 narrate` loads the model in a child process. While Elite Dangerous runs it waits,
  checking every 30 s; when the game starts mid-run the child stops before its next batch and exits,
  freeing its GPU memory, and narration resumes once the game has exited. `--on-elite stop` exits
  with code 3 instead. It refuses to start when the card has less free memory than the batch size
  needs, naming the free and required MB and the largest batch that fits; `--min-free-mb` overrides
  the figure. Each batch's GPU memory figures are recorded in the run log.
