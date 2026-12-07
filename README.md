# book-nar
Audio book narration tool.

## Usage

`run.ps1` runs `python -m booknar` with the voices venv's Python, offline, with `HF_HOME` set to
`.hf-home` in the repository. Run it from the repository root; paths are relative to the current
folder.

Import a book from a `chapters.json` in the d47 spike layout. This writes `books/moby-dick/book.json`
with an ID, word count and SHA-256 for every chapter, paragraph and sentence:

```powershell
.\run.ps1 import C:\dev\d47\spikes\2806\chapters.json --book books/moby-dick --title 'Moby-Dick; or, The Whale' --author 'Herman Melville' --source 'Project Gutenberg #2701'
```

Import the book's narrator: a reference clip, the exact words spoken in it, and the description,
seed and model it was designed with. This copies the clip to `books/moby-dick/narrator/narrator.wav`
and writes `narrator.json` beside it:

```powershell
.\run.ps1 voice import --book books/moby-dick --wav C:\dev\d47\spikes\2806\out\narrator.wav --ref-text '<the words spoken in the clip>' --description '<the voice description>' --seed 7 --model Qwen3-TTS-12Hz-1.7B-VoiceDesign
```

Narrate a book's pending sentences with Qwen3-TTS on the GPU, in batches of 8 (`--batch`). Without
`--chapters`, every chapter but the front matter is narrated; `--chapters` takes numbers and ranges
such as `19`, `19,21` or `1-5`. Each sentence becomes `books/moby-dick/work/c019/c019.p003.s001.flac`
with a line in that chapter's `done.jsonl`. A rerun generates only sentences that are not done, or
whose text or narrator has changed. One progress line is printed per batch and recorded in
`books/moby-dick/runs/`. The command starts nothing while `EliteDangerous64.exe` is running and exits
with code 3:

```powershell
.\run.ps1 narrate --book books/moby-dick --chapters 19
```
