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
`books/moby-dick/runs/`, with PyTorch's peak allocated and reserved GPU memory for the batch and the
card's memory in use:

```powershell
.\run.ps1 narrate --book books/moby-dick --chapters 19
```

`narrate` loads the model in a child process and watches it. Qwen and Elite Dangerous cannot share
the GPU, so before starting that process it checks for `EliteDangerous64.exe`, and while the game
runs it waits, checking every 30 s. When the game starts mid-run, the child process stops before its
next batch and exits, which frees all of its GPU memory, and a new one starts once the game has
exited. With `--on-elite stop`, `narrate` exits with code 3 instead of waiting.

Before each start it also reads the card's free memory with `nvidia-smi` and refuses to start when
there is less than the batch size needs, naming the free and required MB and the largest batch that
would fit:

| `--batch` | Free MB needed |
|---|---|
| 1–2 | 6,500 |
| 3–4 | 7,800 |
| 5–6 | 9,200 |
| 7–8 | 10,500 |

`--min-free-mb` replaces the figure from the table, and a batch above 8 needs it.

When every sentence of a chapter is done, `narrate` joins its clips with 0.3 s of silence between
sentences and 0.8 s between paragraphs and encodes them with ffmpeg (on PATH, with libopus) as mono
Opus at 32 kbps: chapter 19 becomes `books/moby-dick/audio/019.opus`. It then writes
`books/moby-dick/manifest.json`, which lists every chapter, paragraph and sentence with where each
sentence starts and ends in its chapter's file. [docs/manifest.md](docs/manifest.md) documents the
format. A chapter is encoded again when any of its clips changes; the FLAC clips are kept.

`encode` encodes the finished chapters whose file is missing or out of date (all of them with
`--force`) and writes the manifest; `manifest` writes only the manifest:

```powershell
.\run.ps1 encode --book books/moby-dick --chapters 19
.\run.ps1 manifest --book books/moby-dick
```
