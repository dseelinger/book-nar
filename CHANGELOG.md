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
  not done. It exits with code 3 without starting anything while Elite Dangerous is running.
