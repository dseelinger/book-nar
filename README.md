# book-nar
Audio book narration tool.

## Install

Download `book-nar-setup-<version>.exe` from the newest
[release](https://github.com/dseelinger/book-nar/releases) and run it. The installer is not
code-signed, so Windows SmartScreen warns on first run: choose **More info**, then **Run anyway**. It
needs no administrator rights. It installs the program, with its own Python and ffmpeg, into
`%LOCALAPPDATA%\Programs\book-nar`, keeps the settings, the narration runtime, the models and the
books' work files in `%LOCALAPPDATA%\book-nar`, and adds a **book-nar** shortcut to the Start menu,
and to the desktop if you tick it.

The installer asks where to keep books; the default is `Documents\book-nar\books`. Each book's
folder there holds its text, its voices and its finished audio. The work files of its narration,
about 2 GB for a book the length of Moby-Dick, stay on this PC, in
`%LOCALAPPDATA%\book-nar\state\books`. So the books folder can be in OneDrive, and other PCs with
book-nar can then play the books: see **More than one PC**, below. To change the books folder later, use **Change** beside the list of books
in the Library, or set `books` in `%LOCALAPPDATA%\book-nar\settings.json`.

The first time the page opens, it shows **Set up narration**, which downloads PyTorch and the
Qwen3-TTS models, about 11 GB. Narration needs an NVIDIA card with compute capability 7.5 or later, a
driver of version 580 or later, and at least 6,500 MB of memory. On a PC without such a card
book-nar still installs and plays books: the page says why it cannot narrate, and hides the actions
that need the card.

Uninstalling stops a running book-nar server first, then removes the program and the shortcuts. It
keeps the books folder and `%LOCALAPPDATA%\book-nar`, which holds the books' work files, and says
where they are.

`python tools/build-installer.py <version>` builds the installer into `dist/`. It downloads the
pinned embeddable Python, pip wheel and LGPL ffmpeg build into `build/downloads/`, each checked
against a SHA-256, and needs Inno Setup 6. `tools/release.py` runs it and attaches the installer to
the GitHub release.

## Usage

This section runs book-nar from a checkout of the repository, which is how a developer runs it.
The machine's paths are in `settings.json` in the repository root, which git ignores. Copy
`settings.example.json` to `settings.json` and fill in:

| Key | What it is | Default |
|---|---|---|
| `python` | The Python that has PyTorch and `qwen_tts` | required to narrate or design |
| `base_model` | The Qwen3-TTS 1.7B Base model folder | required to narrate |
| `design_model` | The Qwen3-TTS 1.7B VoiceDesign model folder | required to design a voice |
| `speakers_model` | The Gemma 4 12B model folder | required to find speakers without `speakers_setup` |
| `speakers_setup` | A folder that `setup --llm` filled, to find speakers with | none |
| `hf_home` | `HF_HOME` for the worker | `.hf-home` |
| `books` | The books folder `serve` uses; the page can change it | `books` |
| `state` | This PC's folder for the books' work files, the queue, the server's lock and log, and the Gutenberg catalog | `state` |
| `ffmpeg` | ffmpeg, with libopus and libmp3lame | `ffmpeg`, on PATH |
| `guarded_programs` | Programs that must not share the GPU with Qwen | `["EliteDangerous64.exe"]` |
| `pip_wheel` | A pip wheel, which **Set up narration** runs pip from | required to set up narration |

A relative path is relative to the folder of `settings.json`; a program named without a folder is
looked up on PATH. A command that needs a key the file lacks exits with code 1, naming the file and
the key. `python -m booknar --settings <file>` reads another file.

`run.ps1` runs `python -m booknar` with the Python that `settings.json` names, offline, with
`HF_HOME` set to `.hf-home` in the repository. Run it from the repository root; paths given as
arguments are relative to the current folder.

Import a book from a plain-text, EPUB or Word (`.docx`) file, such as one downloaded from Project
Gutenberg. A text with no blank lines, other than at its start or end, is read one paragraph per
line. In a Word file, paragraphs with Heading 1 or Heading 2 start chapters; with neither, the styles
of its "Chapter 1" lines do, and failing that the lines themselves, as in a text. If chapters are not
found, give the chapter headings Word's Heading 1 style. Tracked changes are read as if accepted. A Project Gutenberg license header and footer are dropped from a text or an EPUB, and in an EPUB
the title page that holds the header is front matter.
This writes `books/moby-dick/book.json` with an ID, word count and SHA-256 for every chapter, paragraph and
sentence:

```powershell
.\run.ps1 import "$HOME\Downloads\pg15.txt" --book books/moby-dick
```

The title and author are read from the Gutenberg header or the EPUB's metadata, and a title from a
Word file's document properties; `--title` and `--author` set them, and are required when the file
names none. A `.docx` always needs `--author`. `--source` records where the text came
from and defaults to the file's name. A folder that already has a `book.json` is refused unless
`--replace` is given, which reports how many narrated sentences will be generated again. A
`chapters.json` in the d47 spike layout is imported the same way, with `--title` and `--author`.

Import the book's narrator: a reference clip, the exact words spoken in it, and the description,
seed and model it was designed with. This narrator is the book's default voice: it reads narration
and every speaker without a voice. The command copies the clip to
`books/moby-dick/narrator/narrator.wav` and writes `narrator.json` beside it:

```powershell
.\run.ps1 voice import --book books/moby-dick --wav C:\dev\d47\spikes\2806\out\narrator.wav --ref-text '<the words spoken in the clip>' --description '<the voice description>' --seed 7 --model Qwen3-TTS-12Hz-1.7B-VoiceDesign
```

Narrate a book's pending sentences with Qwen3-TTS on the GPU, in batches of 8 (`--batch`). Without
`--chapters`, every chapter but the front matter is narrated; `--chapters` takes numbers and ranges
such as `19`, `19,21` or `1-5`. Each sentence becomes `work/c019/c019.p003.s001.flac` in the book's
folder of work files, `state/books/<id>`, with a line in that chapter's `done.jsonl`. `<id>` is the
`id` in `books/moby-dick/home.json`. With speakers on, a sentence with speech in it can be
spoken in parts, the narration in one voice and each quotation in its speaker's: `c004.p099.s001`
becomes `c004.p099.s001.part1.flac`, `.part2.flac` and `.part3.flac`, and a batch can hold parts in
several voices. A chapter that waits for its speakers is skipped, and the first line printed says how
many wait. A rerun generates only the parts that are not done, or whose text or voice has changed;
changing one character's voice generates only that character's parts again. One progress line is
printed per batch and recorded in `runs/` beside `work/`, with PyTorch's peak allocated and reserved
GPU memory for the batch and the card's memory in use. Before the model loads, the worker checks the
clip of every voice the run will use, then caps PyTorch at the card's free memory less 1,000 MB and
prints the cap; a batch that would need more is made again one part at a time:

```powershell
.\run.ps1 narrate --book books/moby-dick --chapters 19
```

`speakers` finds who speaks each quotation of a book with speakers on, and who narrates each stretch
of a chapter, with Gemma 4 12B on the GPU. It needs a card with at least 12,600 MB of memory and the
speaker attribution setup (`setup --llm`, below, about 24 GB to download), and reads the language
model's packages from the folder that holds the settings file, or from the folder that
`speakers_setup` names. Each
chapter is sent to Gemma alone, with its paragraphs and quotations numbered, and the answer is written
to `books/moby-dick/speakers/c019.json`; a quotation Gemma cannot place has no speaker, and is read in
the narration voice. Without `--chapters`, every chapter but the front matter is attributed. A rerun
skips every chapter whose text has not changed. A chapter attributed with an older prompt or model is
kept, and the first line printed counts them; `--again` runs them too. Lines you assigned yourself are
never changed. A book with speakers off is left alone. A long chapter, such as chapter 33 of The
Count of Monte Cristo, is sent in parts of whole paragraphs, each with some earlier paragraphs for
context. It takes about an hour for A Tale of Two Cities; chapter 4 took 91 s. Like `narrate`, it
waits out the guarded programs, or exits with code 3 with `--on-elite stop`, and needs 12,600 MB free
on the card to start. It checks for them before each chapter, so when one starts mid-chapter, Gemma
keeps the GPU until that chapter is done. Since each chapter is read alone, one person can get several
names, such as "Mr. Lorry", "Mr. Jarvis Lorry" and "the elderly gentleman". A run that leaves no chapter
waiting, front matter left out, then asks Gemma once which names mean one person, with each name's
number of lines, its chapters and a passage around its first line, most lines first, as many as fit
in 9,000 tokens. The answer goes to `books/moby-dick/speakers/groups.json` and only proposes: the cast
changes only when you answer on **Speakers**. A rerun asks again only when the chapters' speakers
have changed; an answer Gemma gives that cannot be read is reported, and the run still succeeds.
Adding a narration job in **Library** for a book whose chapters wait for their speakers puts a
speakers job ahead of it:

```powershell
.\run.ps1 speakers --book books/moby-dick --chapters 19
```

`narrate` loads the model in a child process and watches it. Qwen cannot share the GPU with the
programs in `guarded_programs`, `EliteDangerous64.exe` by default, so before starting that process it
checks for them with one Windows process snapshot (`CreateToolhelp32Snapshot`), and while any of them
runs it waits, checking every 30 s. A program counts as running while one of its processes has at
least one thread; a process that Windows still lists after the program closed, with no threads, does
not.
When one starts mid-run, the child process stops before its next batch and exits, which frees all of
its GPU memory, and a new one starts once none is running. `guarded_programs: []` watches nothing.
With `--on-elite stop`, `narrate` exits with code 3 instead of waiting. `narrate` refuses a
book that another `narrate` or a `serve` job is narrating, naming that process and when it started,
and exits with code 1.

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
sentences and 0.8 s between paragraphs, and a sentence's parts with none added, and encodes them with ffmpeg (the `ffmpeg` setting, with libopus) as mono
Opus at 32 kbps: chapter 19 becomes `books/moby-dick/audio/019.opus`. It then writes
`books/moby-dick/manifest.json`, which lists every chapter, paragraph and sentence with where each
sentence starts and ends in its chapter's file. [docs/manifest.md](docs/manifest.md) documents the
format. A chapter is encoded again when any of its clips changes; the FLAC clips are kept. The clips of a batch are limited to 3 s
plus 1.5 s for each word of its longest text, so that a sentence the model does not end stops there. A
clip that reaches the limit is kept and flagged, as **Sounds wrong?** flags it, and the next run makes
it again with another seed.

`encode` encodes the finished chapters whose file is missing or out of date (all of them with
`--force`) and writes the manifest; `manifest` writes only the manifest:

```powershell
.\run.ps1 encode --book books/moby-dick --chapters 19
.\run.ps1 manifest --book books/moby-dick
```

`export` writes each complete chapter as a mono MP3 file at 64 kbps with ID3 tags (title, album,
artist and track), for players that do not read Opus. Chapter 19 becomes `books/moby-dick/mp3/019.mp3`.
`--chapters` takes what `encode` takes; naming a chapter that is not complete is an error, and without
`--chapters` the incomplete chapters are skipped. Every run writes the files again:

```powershell
.\run.ps1 export --book books/moby-dick --chapters 19
```

`--whole` writes the whole book as one MP3, `books/moby-dick/mp3/moby-dick.mp3`, instead of the chapter
files, with 2 s of silence between chapters and one chapter marker for each, titled with the chapter's
title, so a player can go to a chapter by name. It cannot be combined with `--chapters`. It is refused,
with nothing written, while a chapter that is not front matter is incomplete; the message gives the
number of incomplete chapters and names the first five. Complete front matter is included and
incomplete front matter is left out. The command prints the number of chapters and their length before
it starts, and a book of 14 hours takes a few minutes and about 400 MB:

```powershell
.\run.ps1 export --book books/now-that-the-fire-is-gone --whole
```

`serve` starts a local web page to watch and control narration, at `http://127.0.0.1:8470/`:

```powershell
.\run.ps1 serve
```

To start it without a console, `install` adds a **book-nar** shortcut to the Start menu and the
desktop, and `uninstall` removes both:

```powershell
.\run.ps1 install
```

```powershell
.\run.ps1 uninstall
```

The shortcut starts `serve` with no window, unless a book-nar server already answers on
`127.0.0.1:8470`, and opens the page on **Now playing** in an Edge app window (in the default browser
without Edge). The server's output is appended to `serve.log` in the state folder. Closing the window
leaves the server running, so narration carries on; nothing starts at logon. **Quit**, at the top of
the page, stops the server: it pauses the queue as **Pause narration** does, waits for the batch in
progress, and the next start waits for **Resume**. It asks first while a job is running. The shortcut
runs `pythonw.exe` beside the settings' `python`, with the settings file and repository it was
installed from; run `install` again after moving either. `.\run.ps1 serve` still runs the server in a
console with its log, and stops a server the shortcut started. The installer adds the same
shortcut, running its own Python with `%LOCALAPPDATA%\book-nar\settings.json`.

`serve` reads the card with `nvidia-smi` once, as it starts. When the card cannot narrate, one line
at the top of the Library says why, and the actions that need it are hidden; the requests behind them
answer 409. Books are still added, deleted, played and downloaded as MP3. The server then neither
reads nor writes `queue.json` and starts no job, and leaves the files an earlier version kept in the
books folder, and in each book's folder, where they are. A check that times out or cannot be read
counts as a card that can narrate. Restart book-nar to check again.

**Set up narration** is hidden on a PC that cannot narrate. Elsewhere it shows at the top of the Library while narration's packages or models are
missing or out of date in the folder that holds the settings file `serve` was started with. It does
not show when that file names both `base_model` and `design_model` as existing folders other than
the ones setup installs, `models/<name>` in that folder: narration is then set up by hand. It runs
`python -m booknar setup --data <folder>`, which also runs from a console. Setup first reads the card
with `nvidia-smi` and refuses, with the reason, when there is no NVIDIA card, when its compute
capability is below 7.5, when its driver is older than 580 (CUDA 13.0's minimum), or when it has less
than 6,500 MB of memory. It refuses a drive with less free space than the missing steps need, about
15 GB for all of them, and a Python other than 3.13. When the packages are to be installed, it also
refuses settings with no `pip_wheel`, or with one that is not a file. It then installs the packages
pinned in `installer/requirements.txt`, each wheel checked against its SHA-256, into `runtime/site-packages`
with pip run from the `pip_wheel` setting; downloads the Qwen3-TTS 1.7B Base and VoiceDesign models,
each at a pinned revision, into `models/`; and sets `python` (the Python that ran setup),
`base_model`, `design_model` and `hf_home` in that folder's `settings.json`, keeping its other keys.
About 11 GB is downloaded. Each step is recorded (`runtime/installed.json`,
`models/<name>/installed.json`) and skipped on the next run; after an upgrade, only a step whose
requirements or revision changed runs again. **Stop** kills setup and pip or the download with it;
pip's cache and the partial downloads stay in the folder, so the next run carries on. This setup is
refused while the queue is started, and the queue cannot start while it runs. Narration imports from
`runtime/site-packages`, so the Python that ran setup must have it on its path; the installed Python
has it through `python313._pth`.

Only books with speakers on need speaker attribution, which runs Gemma 4 12B. Gemma needs a card with
at least 12,600 MB of memory, and `setup --llm` refuses a smaller one before it downloads anything.
Set it up from a
console with `python -m booknar setup --data <folder> --llm`, which runs narration's steps too when
they are missing. It installs the packages pinned in `installer/requirements-llm.txt` into
`runtime-llm/site-packages` and downloads `google/gemma-4-12B-it-qat-q4_0-unquantized` at a pinned
revision into `models/gemma-4-12B-it-qat-q4_0-unquantized`, then sets `speakers_model` in
`settings.json`. About 24 GB is downloaded, almost all of it the model, which loads in 4-bit when it
is used. The disk refusal counts these steps, about 23 GB more on disk. Each step is recorded and
skipped on the next run as narration's are, and a changed `requirements-llm.txt` reinstalls only
`runtime-llm`. Setup without `--llm`, and **Set up narration**, neither install nor ask for them.

`speakers_setup` in `settings.json` names a folder that `setup --llm` has already filled, such as one
made for another checkout or for testing. Speaker attribution then runs with that folder's `python`,
packages and `speakers_model`, and narration keeps the Python and models this file names. **Find
speakers** downloads nothing while it is set.

**Find speakers** on the **Speakers** page, below, runs `setup --llm` too, unless `speakers_setup` is set. Once narration's own steps
are installed, it may run while the queue is started, and the queue may start while it runs: it writes
only `runtime-llm` and the Gemma folder, which narration does not read. While one of narration's steps
is pending, it is refused and refuses the queue as **Set up narration** does.

**Library**, the first view, has a card for each book in the books folder. Each card has one status
line, the actions for that status and **Speakers**:

| Status | Meaning | Actions |
|---|---|---|
| Finding speakers | the book's speakers job is running | **Listen** once a chapter is ready, and **Change voice** or **Choose a voice** |
| N lines to review, under the status | speakers are on and N quotations have no speaker | it opens **Speakers** |
| Being copied | a copy of the book is being made | **Listen** once a chapter is ready |
| Needs a voice | the book has no narrator | **Choose a voice** opens **Voice** on it |
| Narrating · 3 of 135 ready | its job is running; 3 chapters can be played | **Listen** |
| Up next, or In line, 3rd | it waits in the queue | **Listen** once a chapter is ready, and **Change voice** |
| New voice not recorded | it is not queued, every chapter has audio, and not every sentence is narrated with the current voice | **Listen** plays the existing audio, **Narrate in the new voice** queues the book and starts the queue, and **Change voice** |
| Ready · 8 h 40 min | it is not queued and every chapter is narrated and encoded | **Listen** and **Change voice** |
| 3 of 135 ready | it has a narrator, is not queued and not every chapter is ready | **Narrate the rest** queues its other chapters and starts the queue, and **Change voice** |

On a PC that cannot narrate, a book's card takes its status from the book's manifest alone: **Ready · 8 h 40
min**, **3 of 10 ready** or **Not narrated yet**. **Listen** shows whenever a chapter is ready. It
needs neither a narrator nor the work files, which are in the state folder of the PC that narrated
the book. The narration card, the queue buttons and the narrate actions are hidden.

On any PC, the card of a book that belongs to another PC has the same three statuses, the line "This
book is narrated on DESKTOP-1. Change it there.", and only **Listen** and **Speakers**. See **More than
one PC**, below.

Every card of a book with a narrator has **Change voice**, except the book being narrated. The
existing audio of a book given a new voice can be played until the new narration encodes its first
chapter; the other chapters then wait to be recorded.

Front matter is not counted. Books in the queue come first, in the order they run, with **Move up**,
**Move down** and, unless the book is being narrated, **Remove from queue**. The queue is kept in
`queue.json` in the state folder.

Every card has **Copy**, except that of the book being narrated and of a book that this PC may not
change, such as one of another PC. It asks for a title, filled in with the book's title and "(copy)", and
makes a second book under that title, in a folder of its own. The copy has everything the book has at
that moment: its text, its voices, samples and speakers, every sentence narrated so far with its flags,
and its audio. It is not in the queue, and the run logs and the files in `mp3/` are not copied. After
that the two are independent: changing, narrating or deleting one leaves the other as it was. Each
needs its own disk space.

A book with 308 MB of work files took 6 to 17 seconds to copy on one drive. Until the copy is finished,
the book's card says **Being copied**, and the book can be played but not narrated, changed or deleted.
When the queue reaches one of its jobs, the job waits for the copy. Copy is refused while one of the
book's jobs runs, another process narrates it or finds its speakers, or a voice is being recorded for
it; after **Pause narration** it can be copied. A copy that fails is removed, and one that was not
finished when book-nar stopped is removed at the next start.

Every card has **Delete**, except the book being narrated or copied and a book of another PC. After a confirmation it removes the
book's folder from the books folder, with its text, its voice, its samples and every chapter
narrated so far, removes the book's work files, and takes the book out of the queue. Nothing is kept, so a book added
again is narrated from its first sentence. Delete is refused while voice samples are being made for
the book or another process narrates it, and, on Windows, while a program has one of its files open.

The books folder is the `books` setting. The Library shows the folder in use, and **Change** sets
another for the next start: type its full path. The folder is created if needed and written to the
settings file `serve` was started with, keeping the other settings. It is refused while a job is
running or the queue is started, and for a folder that an older book-nar, one with no state folder, is
serving. With `--host` on a non-loopback address a network path (`\\server\share`) is refused too. Books are not moved: to keep
using them, move them while book-nar is stopped.

While the queue holds a job, a card above the library names the book, the chapter being recorded,
how many chapters are ready, the sentences narrated so far and the finish time. It reads "Being
narrated now", "Waiting for EliteDangerous64.exe to close" (the guarded program that is running),
"Pausing after this batch", "Narration is paused", "Making voice samples for" a book, "Making voices
for the characters of" a book, or the error of a job that failed. **Pause narration** lets the
worker finish the batch in progress, then it exits and the GPU is released. **Stop now**, beside
**Pause narration** while a job is running, waiting or pausing, kills the worker, losing at most the
batch in progress. After either one the job stays first in the queue, and **Resume** carries on from
where it stopped. **Resume** runs the jobs in order, each as `narrate` would, Elite guard and
encoding included, and removes each one when it finishes.

**Details**, collapsed under the library and hidden on a PC that cannot narrate, shows the job's book and chapter, sentences done in the chapter
and in the job, the speed, the finish time, the batch size the worker is using, which guarded
programs are running and since when (such as "EliteDangerous64.exe running since 21:04"), the card's
free memory and the last lines of the log. The figures are the worker's own, as in `narrate`'s
progress line. A job whose book is being narrated
by another process fails with a message naming that process, and the queue stops. A server stopped
while the queue was running starts it again when it next starts.

Books are added with **Add a book**. **Upload a file** takes a `.txt`, `.epub` or `.docx` file and
**Paste text** takes pasted text, imported as `import` does. A `.txt` file or pasted text may be at
most 16 MB, an `.epub` or `.docx` file at most 50 MB. **Title** and **Author** may be left blank when
the file names them; a `.docx` always needs **Author**. **Find a book** searches Project Gutenberg's catalog by
title or author, in English unless the language is changed, and sorts by title, author or release date.
**Add** downloads the book's EPUB, and only if Gutenberg lists it as public domain in the US; a book still
under US copyright is refused. The catalog is downloaded when a search first needs it and again once it
is a week old, and is kept in the state folder. The book goes into a new folder in the books folder,
named for its title (`the-night-watch`, then `the-night-watch-2`); an existing book is never
replaced. The page then lists the chapters it found, front matter unchecked, and **Next: give it a
voice** opens **Voice** on the book. The checked chapters are what **Narrate the rest** queues the
first time, in the same browser. Under **Queue chapters of a book you have**, a book is queued by its
folder and chapters (as `--chapters` takes them). The page asks for no batch size: before each worker
start it picks the largest batch that fits in the card's free memory.

On a PC that cannot narrate, the description box and **Make three samples** on **Voice** are hidden:
a voice comes from a sound file, from Windows or from another book, and the narrator's button keeps a
sample without narrating. **Sounds wrong?** on **Listen**, and the chapter choices and **Queue
chapters of a book you have** on **Add a book**, are hidden too.

**Voice**, opened by **Choose a voice** on the card of a book without a narrator, by **Change
voice** on the card of a book with one, after **Add a book**, or from the row at the top of the
book's other pages, designs the book's narrator with the Qwen3-TTS 1.7B VoiceDesign model. Opened
from the cast on **Speakers**, it gives a voice to a character instead. The text box holds the
description of the voice. It opens with what you last typed there, else Gemma's description, else
empty. Text typed there is used as it is. Leave it empty and **Make three samples** has Gemma write
the description from the book first, then makes the samples from it; the description then shows in
the box, to edit for three more. For the narrator, Gemma reads passages from about 12 chapters spread
over the whole book, front matter left out, and describes one voice that suits the book's tone from
beginning to end; for a character, the passages that name it or hold its lines. The page of a
character that **Make voices** described opens with Gemma's description and the line its samples
read. An empty box is refused while Gemma is not installed: type a description, or run `python -m
booknar setup --data <folder> --llm`. On a card with less than 12,600 MB of memory Gemma cannot run:
with the box empty, **Make three samples** is hidden and the page asks for a typed description.
Each sample reads a sentence of 10 to 20 words taken from the book, outside its front matter, and **Pick
another line** moves to the next one. A book with no such sentence asks you to type one. The samples
are in English.

**Make three samples** adds a job to the queue that makes one candidate per seed, each seed one higher
than any the book has used, as `books/moby-dick/narrator/candidates/<seed>.wav` with a JSON beside it
giving the description, line, language, seed, model and, for a character's sample, the character. The
samples are made at once: the job goes ahead of every narration job, behind any design job already queued. A narration job that is running
pauses after its batch, and carries on when the samples are made. While narration is paused the
samples are still made, and it stays paused. **Pause narration** or **Stop now** during a design job
stops it and leaves narration paused until **Resume**; the stopped job runs again on **Resume** or
with the next **Make three samples**. The job has the same Elite guard and free-memory check
(6,500 MB) as narration. A job with an empty description loads Gemma first, with its own free-memory
check (12,600 MB), then the VoiceDesign model, never both at once; Gemma is not loaded when the
description is current. A stopped job makes only the description and candidates it has not made yet,
and a failed one stops the queue. When Gemma's answer cannot be read, the job fails and says to type
a description. No sample becomes the narrator until **Narrate with sample N**.

A sample can also be taken from a recording of one reader. Under **Or take the voice from a sound
file**, choose a `.wav`, `.mp3`, `.flac`, `.m4a`, `.ogg` or `.opus` file of up to 200 MB, set **Start
at** (`0:00`, `1:23` or `1:02:03`), and **Make a sample**. book-nar decodes up to two minutes of the
file from that time with ffmpeg. The sample starts where speech resumes after the first pause of 0.3
s, or at the first speech when the time is 0:00, and ends at the first pause of 0.5 s after 15 s of
speech; it is never longer than 30 s. A file that ends sooner gives a sample if it has at least 10 s of
speech; with less, the page says how much it found. To try a later time, change **Start at** and make
another; the file stays chosen. The sample is made at once, with no model and no job, and the
uploaded file is not kept. Such a sample has no words: the Base model copies the voice from the clip's
sound alone, and its row shows the file's name and the time. Its JSON, beside its WAV:

```json
{"format": "booknar-candidate", "version": 1, "seed": 4, "description": "reader.mp3 at 1:23",
 "ref_text": "", "language": "", "model": "", "file": "reader.mp3", "start_s": 83.0,
 "wav": "4.wav", "wav_sha256": "…", "samples": 412800, "sample_rate": 24000,
 "made_at": "2026-12-17T20:00:00Z"}
```

On the PC that runs book-nar, under **Or record it from Windows**, a sample can be recorded from a
reader played in any program: a browser, a media player. Press **Record**, then start the reader.
book-nar records what Windows plays on the default output device, waits for speech, and stops by
itself at the first pause of 0.5 s after 15 s of speech, by the same rule as a sound file: the
sample starts where speech resumes after the first pause of 0.3 s, is never longer than 30 s, and
silence before and between speech is not counted. While it records, the page names the output
device, counts the seconds of speech heard so far, and **Record** becomes **Cancel**, which leaves
no sample. Any other sound the PC plays meanwhile, such as a notification, is recorded too. The
Windows volume setting does not change the recording's level. After 2 minutes without enough speech the recording stops,
makes no sample and says how much speech it heard. Pressing **Record** stops the sample the page is
playing, and no sample plays until the recording ends. One recording runs at a time; it needs no
model and runs while a book is being narrated. The sample is described as "Recorded from Windows"
with the date and time, and the recording is kept nowhere else. **Record** is not shown on another
device that has the page open, and the server refuses a recording asked for from one. A device that
gives samples other than 32-bit float, or one that goes away, ends the recording with a message.

The page lists the samples made for its speaker, newest first, below the current voice when the book
has one. Play them and check **Keep** on one. **Narrate with sample 2** makes it the book's narrator, exactly as `voice import`
does, queues the book unless a narration job for it is already queued (the chapters checked on **Add a
book**, else all but front matter), starts the queue and opens the Library. Under **Or reuse a voice
you already have**, **Moby-Dick's narrator** copies that book's narrator to this one; the button below
then reads **Narrate with the current voice** unless a sample is kept. When sentences are already
narrated with the current voice, the page says how many would be generated again and asks for
confirmation before switching. The narrator cannot be changed while the book is being narrated.

On a PC that cannot narrate, **Find speakers**, **Group names**, **Make voices** and **Run the
queue** are hidden on **Speakers**. For a book that belongs to no PC yet, speakers are still edited by
hand, another book's voice can still be reused, and assigning a line from **Listen** records the
speaker and queues nothing.

On a card that can narrate but has less than 12,600 MB of memory, which Gemma needs, **Find
speakers**, **Group names** and **Make voices** are hidden on **Speakers**, the page says why, and
the requests behind them answer 409. Speakers are still edited by hand. The memory counted is the
card's total, also when `speakers_setup` is set. Narrating queues no speakers job there, and a job
already in `queue.json` that needs Gemma stays in the file but is neither listed nor run. A chapter
that waits for its speakers is not narrated until you **Turn off speakers**.

**Speakers**, opened from a book's card or from the row at the top of the book's other pages, is where
its characters are cast. **Find speakers** turns speakers on and queues a speakers job ahead of the
book's narration job; **Run the queue** starts it when the queue is paused. When every chapter has its
speakers but the names are not grouped, as for a book whose speakers were found before grouping
existed, the button reads **Group names** and queues a job that only groups them. While `setup --llm` is
pending, the page first says what that downloads, and after a confirmation runs it and queues the job
when it finishes. A speakers job whose model is not installed fails with that reason. **Turn off
speakers** says how many sentences would then be generated again whole, and turns them off after a
confirmation.

- **Other names**, above **Cast**, lists each group Gemma proposed: its main name, which is the
  group's character, else its name with a capital letter that has the most lines, then each other
  name with its number of lines, **Show lines**, **Yes** and **No**. **Yes to all** answers a whole
  group. **Yes** on a name makes the main name a character if it is not one, and adds the name to
  it, for every chapter. A label, a name with no capital letter such as "the daughter", can mean
  someone else in another chapter, so it is proposed only when all its lines are in one chapter, and
  **Yes** gives the character those lines without adding the label as a name; a label with lines in
  more chapters stays on **Cast**, to assign with **Show lines**. **No** is kept, and that name is not
  proposed for that person again. Two characters are never proposed as one person, and a removed
  name is never proposed. The line minimum below counts a group's lines added together, so "the
  daughter" counts toward Miss Manette before you answer; a group under it is hidden. Each answer
  says how many parts would be recorded again.
- **Cast** lists every character, and every name Gemma proposed that no character has, each with its
  number of lines, most first. The box above it, "Hide speakers with fewer than 12 lines", hides the
  rows below its number and says how many are hidden; 0 shows every row. The number is kept in the
  browser, one for all books, and hiding removes nothing: the narrator goes on reading the lines of a
  speaker with no voice. A speaker that narrates is always shown: one that a stretch of a chapter
  names as its narrator, or that a narrator mark gives a paragraph to, since its line count covers
  quotations only. The pickers still list every character. A name can be made a character, or added to a character as another
  name. Every name of one character means that character, for the lines proposed under it and the
  narrator of a stretch alike. A name holds for every chapter, and the page cannot take one name off a character, but **Remove** takes a
  character with all its names, or a name no character has, out of the cast: the narrator then reads its
  lines, and **Make a character** on the name brings it back. For a
  label such as "the narrator", which can mean different people in different chapters, assign lines
  instead: a quotation that runs over several paragraphs follows what its first line is assigned.
  **Show lines** on a name's row lists the lines proposed under it, each with its paragraph, to assign one
  by one or all at once. A line that continues a listed one is counted but not listed.
- **Make voices** first makes a character of each name shown on **Cast** that has none, except a label
  and a name waiting for its answer under **Other names**; the note beside it says how many are
  waiting. It then gives a voice to every character shown on **Cast** that has neither a voice nor
  samples. It shows while there is one. Gemma reads the paragraphs that name the character or hold its lines, and
  describes the voice: sex, age, pitch, accent, pace and manner. Where the book says nothing, it
  picks something that fits. The VoiceDesign model then makes three samples of each, reading one of
  the character's own lines of 10 to 20 words, or the line **Voice** offers first when it has none.
  The first sample becomes the voice from the start of the book. When that would generate finished
  parts again, the character gets no voice: its **Voice** page has the sample checked, and asks before
  the change. A character that has a voice is never changed. When it gave at least one voice, the
  queue stops after the job until **Resume**, so the voices can be heard and changed first.
- **Choose a voice** on a character opens **Voice** for it. The page lists only the samples made for
  that character. Make samples, or take one from a sound file, and **Keep** one, or take another
  book's narrator or character voice.
  After **Make voices** a character with no voice has its first sample checked already. A character
  that has a voice can take a second one from a chosen paragraph on. The page says how many parts
  would be generated again before the voice changes, and a voice cannot change while the book is
  being narrated.
- **Narrators** shows who tells each stretch of a chapter. Open a chapter, choose a paragraph and a
  narrator, and **Mark from here**.
- **Review** lists only the quotations with no speaker, in book order, each with its paragraph and the
  one before. Assign one to a character or to the narrator, or all of a chapter's at once, such as the
  creature's story in chapters 16 to 19 of Frankenstein. Lines proposed under a name are on that name's row in **Cast**.

**Make voices** adds one job, which runs at once as **Make three samples** does, also while narration
is paused. A job that gives at least one character a voice stops the queue after it, as **Pause**
does; **Resume** carries on, with the narration job still queued. A job that gives no voice leaves the
queue as it was. It loads Gemma once, then the VoiceDesign model once, never both. Each step waits for the
guarded programs to close and for its own free memory: 12,600 MB for Gemma, 6,500 MB for the samples.
A description is kept as `books/moby-dick/descriptions/<character>.json`, and the narrator's as
`books/moby-dick/descriptions/narrator.json`, with the model and a hash of what it was asked. A job that is stopped carries on without making a finished description or sample
again, and a failed one stops the queue. When Gemma's answer for a character cannot be read, the log
names the character and the others carry on; give that one a voice with **Choose a voice**, since Gemma
would answer the same again.

A wrong speaker can also be fixed where it is heard: **Listen** names who speaks each quotation of the
current sentence, and **Wrong speaker** assigns that quotation to another character or to the
narrator. It also queues the chapter when something in it then has to be recorded or encoded again,
and the sentence is marked until the chapter's file holds the new recording. While the player is
paused, a click on a sentence selects it without playing.

**Download MP3** beside **Sounds wrong?** saves the open chapter as an MP3 on the device the page is
open on: mono at 64 kbps with title, album, artist and track tags, named after the book's folder, the
chapter number and the chapter title, such as `moby-dick-001-loomings.mp3`. The page says the MP3 is
being made until the file arrives, which takes a few seconds for a chapter. It works while the queue
narrates. The button is disabled while the open chapter has no audio.

A change generates again only the parts whose voice changes. The page says how many, and **Narrate**
queues the book and starts the queue. Names can be added and lines assigned while the book is being
narrated. A line can also be assigned from a console, by a character's name or any other name of
theirs, or `narrator`; casting is on the page only, where the voices can be heard:

```powershell
.\run.ps1 speakers assign --book books/moby-dick c036.p004.q1 Ahab
```

The server listens on `127.0.0.1` and answers only requests addressed to `localhost` or
`127.0.0.1`. `--host` listens on another address, such as the machine's Tailscale address, and
`--port` changes the port. The page has no login, so anyone who can reach it can add, copy and delete
books and control narration, and `serve` prints a warning when `--host` is not a loopback address.

The books' work files, the queue, the server's lock and log, the Gutenberg catalog and `pc.json`,
which names this PC, are in the state folder: `state` beside the settings file, or the folder the
`state` setting names. PCs that share a books folder each have their own. One server at a time uses a
state folder: a second `serve` with it, on any port, exits with code 1 and names the process that is serving and when it
started. The first start moves the queue and the catalog there from the books folder. `.\run.ps1 serve`
first stops the server already using the state folder, and its worker, so that the same command
restarts it: the batch in progress is lost, and a queue that was running carries on. `serve` on a port
already in use also exits with code 1.

A book's work files are in `books/<id>` in the state folder: `work/`, with the clips and the records
of what is done, and `runs/`, with the logs. `home.json` in the book's folder holds that ID and the
PC that has the work files, so the book's folder can be renamed or moved. A folder copied by hand has the
same ID as the original, and neither of the two is narrated or changed until one of them is deleted.
**Copy** on the Library page gives the copy its own ID and work files.

An earlier version kept `work/` and `runs/` in the book's folder. A server that can narrate moves
them to the state folder after it starts and before it takes a job, for the books in the books folder
and in the queue. Until a book's files are moved, it is played but not narrated or changed.

### More than one PC

Several PCs can use one books folder, for example one that OneDrive syncs. One PC changes a book: the
first that queues a narration, speakers or voice job for it, or that runs `narrate` or `speakers` on it.
`home.json` then names that PC, and the PC is written before the job. Until then every PC can change
the book.

Every other PC plays the book, downloads its MP3s and can use its voices in its own books. Listen and
the Library there take everything from the book's manifest and audio, and show no sentence as flagged.
A chapter is not ready while its audio file is missing or does not have the size in the manifest,
because a sync may bring the manifest first. The pages say "This book is narrated on DESKTOP-1. Change
it there." and hide the controls that change the book. The requests behind them, **Delete** included,
answer 409, and `import --replace`, `voice import`, `narrate`, `speakers`, `encode`, `manifest` and
`export`, which writes to the book's folder, exit with code 1.

When two PCs start a job for one book before the sync reaches either, the PC that the synced
`home.json` names keeps the book. The other PC's job stops before its next batch, and writes no audio
and no manifest. Its clips stay in its state folder. Its queue stops there, as for any job that fails:
take the job out with **Remove from queue**, then start the queue again.

To move to a new PC, stop book-nar, copy the state folder with the books folder, and name both in
the new PC's settings before book-nar starts there. A narrated book whose `<id>` folder is not in this
PC's state folder can only be played or deleted. The page names the missing folder; copy it there to
narrate or change the book.
