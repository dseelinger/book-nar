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
