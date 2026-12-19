# Changelog

<!--
  Newest first. Entries for work not yet released go under the Unreleased heading; /release moves
  them under a new "<version> — <title>" heading. Each entry starts with Added:, Changed:, Fixed: or
  Removed:.
-->

## Unreleased

- Added: **Copy** on a book's card in the Library makes a second, independent book under a title you
  give, such as "Moby-Dick (copy)". The copy has the text, the voices, the speakers, the samples, the
  flags and the audio of the book as it is, and no finished sentence is narrated again. Changing,
  narrating or deleting one of the two leaves the other as it was. While a book is being copied it can
  be played, but not narrated, changed or deleted, and its jobs in the queue wait. A book that is being
  narrated can be copied after **Pause narration**. A book of another PC cannot be copied.

- Changed: PCs that share a books folder, for example through OneDrive, no longer narrate or change the
  same book. A book belongs to the first PC that queues a job for it. Every other PC plays it,
  downloads its MP3s and can use its voices in its own books; its pages say "This book is narrated on
  DESKTOP-1. Change it there." and hide the controls that change it, **Delete** included. Such a PC no
  longer shows every sentence as flagged, and shows a chapter as ready only once its whole audio file
  has arrived. When two PCs start a job for one book at once, one of the jobs stops and keeps its
  clips. A narrated book whose work files are not on this PC, such as one copied
  without its state folder, can be played or deleted, and is not narrated again from the start. Each
  complete chapter in the manifest has two new fields, `audio_id` and `file_bytes`.

- Changed: a book's work files, the clips, records and logs of its narration, are now kept in the
  state folder of the PC that narrates it instead of the book's folder, so a synced books folder no
  longer uploads them. A new file in the book's folder, `home.json`, says where they are, so the
  folder can be renamed or moved. After the server starts, it moves the work files of the books you
  have, and no finished sentence is narrated again. If PCs share a books folder, start the new
  version first on the PC that narrated the books. Until a book's files are moved, it can be played
  but not narrated or changed. Deleting a book deletes its work files too.

- Changed: the narration queue, the server's lock and `serve.log`, and the Project Gutenberg catalog
  are now kept in a state folder for each PC, `state` beside the settings file or the folder the new
  `state` setting names, so PCs that share a books folder each have their own queue. The first start
  moves the queue and the catalog there. A queued job whose book is not in the books folder is
  removed at startup. `run.ps1 serve` does not stop a server that a checkout started before this
  change; quit that one from its page once.

- Changed: a newly added book whose title has a dash between two words gets a hyphen there in its
  folder name, such as `first-recalled` where it was `firstrecalled`.

- Changed: on a card that can narrate but has less than the 12,600 MB of memory that Gemma needs,
  **Find speakers**, **Group names**, **Make voices** and samples from an empty description are
  hidden, and the page says why. `setup --llm` refuses such a card before it downloads anything.
  Narrating there queues no speakers job, and queued jobs that need Gemma are skipped, so the
  jobs behind them run. A chapter that waits for its speakers is narrated only after speakers are turned off.

- Changed: on a PC whose card cannot narrate, the page now says why at the top of the Library and
  hides the actions that need the card, instead of letting a job start and fail. Books are still
  added, played, downloaded as MP3 and deleted, and take a voice from a sound file, from Windows or
  from another book. A book's card in
  the Library there shows **Ready**, **3 of 10 ready** or **Not narrated yet**, and
  the narration queue file is left as it is.

- Fixed: a narration job could end as failed, after its audio was made, because a program had
  `manifest.json` open when book-nar replaced it. When Windows refuses to replace an open file,
  book-nar now tries again for up to 5 seconds before it reports a failure.
- Added: an EPUB from Project Gutenberg imports without its license header and footer, and its
  title page is front matter, as with a text file.
- Added: **Voice** records a sample from what Windows plays, for the narrator or a character, on
  the PC that runs book-nar. Press **Record** and play a reader in any program; book-nar records the
  default output device, waits for speech, and stops by itself at the first pause after 15 s of
  speech, as a sample from a sound file does. **Cancel** stops it, and after 2 minutes without
  enough speech it stops and says how much it heard. Other sounds the PC plays are recorded too; the
  volume setting does not matter.

- Added: **Voice** makes a sample from a sound file, for the narrator or a character. Choose a
  `.wav`, `.mp3`, `.flac`, `.m4a`, `.ogg` or `.opus` file of up to 200 MB and a time to start at;
  about 15 s of speech from there becomes a sample with no words, which the Base model copies from
  the sound alone. The manifest gives such a voice an empty `reference_text` and `design_model`, and
  `mode` `"x_vector"`; each entry of `voices` now has a `mode` too.

- Changed: **Voice** no longer has the mood, narrator, pitch, pace and accent buttons, on the narrator's
  page or a character's. With the text box empty, **Make three samples** has Gemma describe the voice
  from the book first: the narrator's from passages spread over the whole book, a character's from the
  passages that name it. The description then shows in the box, to edit for three more samples. Text
  typed in the box is used as it is, without Gemma. An empty box is refused while Gemma is not
  installed.
- Added: once every chapter has its speakers, the speakers run asks Gemma which names mean one person,
  such as "Mr. Lorry", "Mr. Jarvis Lorry" and "the elderly gentleman", and **Speakers** lists each
  group above **Cast** with **Yes**, **No** and **Yes to all**. **Yes** adds a name to the person, or
  for a label used in one chapter, such as "the daughter", gives the person its lines. A book whose
  speakers were found earlier gets **Group names**. **Make voices** now also makes a character of
  each name shown on **Cast**, except labels and names waiting for an answer.
- Added: **Cast** on **Speakers** has a box, "Hide speakers with fewer than 12 lines", that hides the
  rows below its number and says how many are hidden. A speaker that narrates is always shown, and
  **Make voices** covers only the characters shown.
- Added: `export --book <folder> --whole` writes the whole book as one MP3, `<folder>/mp3/<folder name>.mp3`,
  with 2 s of silence between chapters and a chapter marker with each chapter's title, so a player can go
  to a chapter by name. It is refused while a chapter that is not front matter is incomplete.
- Added: **Download MP3** on the Listen page saves the open chapter as an MP3 file, such as
  `moby-dick-001-loomings.mp3`, on the device the page is open on.
- Added: `export --book <folder>` writes each complete chapter as an MP3 file, `<folder>/mp3/019.mp3`, mono at
  64 kbps with title, album, artist and track tags, for players that do not read Opus. `--chapters` picks
  chapters. ffmpeg needs libmp3lame as well as libopus.
- Added: **Remove** on a row in **Cast** on **Speakers** takes a character with all its names, or a name no
  character has, out of the cast. The narrator then reads its lines. The page says how many parts are
  generated again and asks first. **Make a character** on a removed name brings it back.
- Added: **Show lines** on a name's row in **Cast** on **Speakers** lists the lines Gemma proposed under
  that name, each with its paragraph, so a wrong proposal can be fixed there: assign each line, or all of
  them to one speaker.
- Changed: **Make voices** stops the queue after it gives a character a voice, as **Pause** does, so
  the voices can be heard on **Speakers** and changed before the book is narrated. **Resume**
  narrates. The Library's card reads "Voices are made for" the book. A job that gives no voice leaves
  the queue running.

- Added: `import` and **Upload a file** read a Word `.docx`. Chapters start at Heading 1 and Heading 2
  paragraphs, else at the styles used for "Chapter 1" lines, else at those lines. A `.docx` needs an
  author: the account name saved in the file is not used.

- Added: **Make voices** on **Speakers** gives a voice to every character that has neither a voice nor
  samples. Gemma describes each voice from the book, three samples are made of each, and the first
  becomes the character's voice. When that would generate finished audio again, the sample is only
  checked on the character's **Voice** page, which asks first. The page opens with Gemma's
  description in the text box and the line the samples read.

- Changed: **Voice** lists only the samples made for its speaker, the narrator or one character, and
  shows **Making samples…** only on that speaker's page. A character's button reads **Use sample 4
  for Emma**. Samples made before this change are listed on the narrator's page only.

- Added: **Now playing**, **Speakers** and **Voice** have the same row under the header: the book's
  title and author, then **Listen**, **Speakers** and **Voice**. The browser's Back and Forward go to
  the previous and next screen instead of leaving book-nar, and **Now playing**'s address names its
  book, so a reload shows the book that was open.

- Changed: **Stop now** is on the now-playing card, beside **Pause narration**, and no longer under
  **Details**. It shows while a job is running, waiting or pausing, for narration, voice samples and speakers.

- Changed: on **Now playing**, a click on a sentence or a chapter no longer starts the player; only
  **Play** does. A clicked sentence is the one **Sounds wrong?** and **Wrong speaker** act on, and is
  where the book opens next time. A click during playback still plays from there.

- Fixed: a sentence the model does not end no longer generates for about 11 minutes. A clip is now
  limited by the words in its batch's longest text, and one that reaches the limit is named in the
  log and flagged, so the next narration makes it again.

- Fixed: importing a text with no blank lines, other than at its start or end, reads each line as a
  paragraph, and a chapter heading line starts a chapter. Before, the whole text became one paragraph.
  A book already imported is not changed.

- Added: **Listen** names who speaks each quotation of the current sentence, and **Wrong speaker**
  assigns it to another character or to the narrator and queues the chapter. **Listen** now marks
  every sentence that is waiting to be recorded or encoded again, including after a voice change, not
  only the ones flagged with **Sounds wrong?**.

- Added: a **Speakers** page for each book, opened from its card. It finds who speaks each line,
  downloading Gemma first when it is not set up; lists the characters and the other names Gemma
  proposed; gives a character a voice, designed or taken from another book; marks who narrates from a
  paragraph; and assigns the lines that have no speaker. Library cards show "Finding speakers" and "N
  lines to review". `speakers assign` assigns a line from a console.

- Added: a `speakers_setup` setting names a folder that `setup --llm` already filled. Speakers are
  then found with its Python and Gemma, nothing is downloaded, and narration is left as it is.

- Fixed: a story that stops and starts again keeps its teller when Gemma calls the teller by another
  name of the same character, such as "Signor Pastrini" for Pastrini.

- Changed: with speakers on, a story that stops and starts again, such as the one Signor Pastrini
  tells in chapter 33 of The Count of Monte Cristo, keeps its teller's voice. For a quotation that
  runs over several paragraphs and follows another such quotation in the same chapter, the name Gemma
  gives is used only if that character also speaks a quotation that stays within one paragraph, or
  the paragraph before names them, as a letter's heading does, or the quotation's first paragraph has
  narration of its own. Otherwise it is read in the voice of the earlier one. A line you assign
  yourself is not changed. Clips already made in another voice for these paragraphs are made again.

- Changed: Gemma is now asked about a quotation that runs over several paragraphs once, instead of
  once a paragraph. Books attributed before keep their files until you run `speakers --again`.

- Fixed: with speakers on, third-person narration is read by the book's narrator. Before, when
  Gemma named a character as the narrator of such a stretch, the narration was read in that
  character's voice, as from "Franz d’Épinay started with surprise." in chapter 33 of The Count of
  Monte Cristo. A name Gemma gives is now used only where the narration, outside the quotations,
  has "I", "me", "my", "mine" or "myself". Narrators you set yourself are not checked. Clips
  already made in a character's voice for third-person narration are made again.

- Changed: with speakers on, a quotation that runs over several paragraphs, such as the story Signor
  Pastrini tells in chapter 33 of The Count of Monte Cristo, is read in one voice, that of the
  speaker where it began, its narration and the lines it quotes included. Assigning a line in a later paragraph
  changes the voice from there to the end of the quotation. Clips already made in another voice for
  these paragraphs are made again.

- Changed: long chapters, such as chapter 33 of The Count of Monte Cristo, are now attributed in
  parts of whole paragraphs, each with some earlier paragraphs for context. Before, such a chapter ran
  the GPU out of memory and was left without speakers.

- Added: `python -m booknar speakers --book <folder>` runs Gemma 4 on each chapter of a book with
  speakers on and writes who speaks each quotation and who narrates each stretch to
  `speakers/<chapter>.json`, which narration then reads. A rerun skips chapters whose text has not
  changed; a chapter attributed with an older prompt or model runs again only with `--again`, and
  lines you assigned are never changed. Adding a narration job for such a book puts a speakers job
  ahead of it in the queue; a voice design job pauses it after its chapter. On chapter 4 of A Tale of
  Two Cities Gemma named the speaker of all 82 quotations.

- Added: `python -m booknar setup --data <folder> --llm` also sets up speaker attribution: it installs
  the language model packages into `runtime-llm` and downloads Gemma 4 12B (about 24 GB) into
  `models/`, and sets `speakers_model` in the folder's `settings.json`. Only books with speakers on
  need it. Setup without `--llm` is unchanged and never asks for it.

- Changed: `manifest.json` is now version 2, for every book. `narrator` is the book's default voice,
  and a new `voices` list names every other voice the book uses and the characters given it. A
  sentence spoken whole in another voice has `voice` and `speaker`; a sentence spoken in several
  voices has `parts`, each with its text, voice, speaker and offsets, joined with no gap. A book with
  speakers off writes the same manifest as before apart from `version` and an empty `voices`. The
  Listen page reads version 1 and version 2 manifests. `docs/manifest.md` describes the change.

- Added: with speakers on, `narrate` speaks a sentence with speech in it in parts: the narration in one
  voice and each quotation in its speaker's voice, such as `c004.p099.s001.part1.flac` to `.part3.flac`
  for Mr. Lorry's line in chapter 4 of A Tale of Two Cities. A batch can mix voices. The chapter's file
  joins a sentence's parts with no silence added, so it plays as one sentence. A rerun generates only
  the parts whose text or voice changed, so giving one character a new voice keeps every other part. A
  chapter that waits for its speakers is skipped, and the plan line says how many wait. Flagging a
  sentence flags each of its parts. A voice whose clip is missing or altered stops the run before the
  model loads. Changing the narrator counts only the sentences with a part in the narrator's voice.
  A book with speakers off narrates and encodes as before, and keeps every clip and chapter file.

- Added: **Find a book**, a third tab on **Add a book**, searches Project Gutenberg's catalog by title or
  author and sorts by title, author or release date. **Add** downloads the book's EPUB and imports it as an
  upload is, with the source `Project Gutenberg #<number>`. A book that Gutenberg does not list as public
  domain in the US is not downloaded.
- Fixed: `narrate`, `serve` and voice design no longer wait forever for Elite Dangerous after it has
  closed while Windows still lists `EliteDangerous64.exe` as a process with no threads. A guarded
  program counts as running only while one of its processes has at least one thread.
- Fixed: narration no longer slows to a quarter of its speed or less when the GPU's memory fills,
  as it did in chapter 7 of Moby-Dick after a 46-second sentence. The worker caps PyTorch at the
  card's free memory less 1,000 MB and prints the cap when the model loads; a batch that would need
  more is made one sentence at a time.
- Changed: the header of the `serve` page (Library, Now playing, Add a book, Quit) stays at the top of
  the window while the page scrolls, on every view, and so does any message under it. On Now playing
  the book's title and author stay with it, and the chapter list sits below them.
- Fixed: a sentence with no letter or digit, such as the row of dashes between the memorial tablets
  in chapter 7 of Moby-Dick, no longer stalls narration for about ten minutes and leaves a long clip
  of noise. It is not sent to the model; its clip is 0.4 s of silence, so the line reads as a pause
  between the paragraphs around it.
- Fixed: **Set up narration** no longer shows on the `serve` page when the settings file names both
  `base_model` and `design_model` as existing folders that setup did not install, as in a checkout
  set up by hand. Setup now refuses settings with no `pip_wheel`, or with one that is not a file,
  before it announces step 1, and says that it runs pip from that wheel. After a failed setup the
  page reads "Setup failed. The log says why; fix that, then press Set up narration."
- Added: **Delete** on each book's card in the Library of the `serve` page, except the book being
  narrated. After a confirmation it removes the book's folder, with its text, voice and everything
  narrated so far, and takes the book out of the queue.
- Removed: the British button in the Accent row of Voice on the `serve` page. The VoiceDesign model
  read every British description in an American accent. The row offers American and Any, and
  American is pressed when the page opens.
- Added: a Windows installer, `book-nar-setup-<version>.exe`, attached to each GitHub release. It
  needs no administrator rights, carries its own Python and an LGPL ffmpeg, asks where to keep books,
  and adds a Start menu shortcut and, if ticked, a desktop one. The page then offers **Set up
  narration**. Uninstalling stops a running server and keeps the books and the data folder. The
  installer is not code-signed, so Windows SmartScreen warns on first run.
- Added: **Set up narration** on the `serve` page, and `python -m booknar setup --data <folder>`,
  install PyTorch, the narration packages and the Qwen3-TTS Base and VoiceDesign models into the data
  folder and point its settings at them. Setup refuses a card, driver, drive or Python that cannot
  narrate, checks every package against a pinned SHA-256, and downloads pinned model revisions. A
  stopped run carries on from its last finished step. The new `pip_wheel` setting names the pip
  wheel it runs.
- Added: `.\run.ps1 install` puts a book-nar shortcut in the Start menu and on the desktop, and
  `.\run.ps1 uninstall` removes them. The shortcut starts the server with no console window, unless
  one is running, and opens the page in an Edge app window. Closing the window leaves narration
  running.
- Added: **Quit** on the `serve` page stops the server after the batch in progress. The queue waits
  for **Resume** at the next start.
- Changed: the `serve` page no longer asks for a batch size. Before each worker start, including
  each one after a pause, a job takes the largest batch that fits in the card's free memory, up to
  8, and Details shows it. Jobs already queued with a batch size keep it.
- Changed: Voice on the `serve` page asks for a mood and a voice's narrator, pitch, pace and accent
  with buttons, which write the description. The samples read a sentence taken from the book, three
  at a time and in English, and **Narrate with sample N** makes the kept one the narrator, queues the
  book unless it is queued and starts the queue. The book list, reference line, language and number of
  candidates are gone from the page.
- Added: Voice can reuse the narrator of another book.
- Changed: voice samples are made at once instead of waiting behind the queued narration. A running
  narration job pauses after its batch, which frees the GPU, and carries on from there when the
  samples are made. On a paused queue the samples are made and narration stays paused. Pause or Stop
  now while they are made keeps narration paused until Resume.
- Added: Add a book on the `serve` page takes a `.txt` file or pasted text of at most 16 MB, or an
  `.epub` file of at most 50 MB, and imports it into a new folder named for its title. It lists
  the chapters found, front matter unchecked, and opens Voice on the book. Narrate the rest queues
  the checked chapters the first time. The form that queues a book you already have is under it.
- Added: `import` reads a `.txt` or `.epub` book, taking the title and author from the file when it
  names them. An EPUB is refused when it has more than 128 MB of markup, 10,000 spine references or
  1,000 chapters, or is compressed by a method EPUB does not allow. Either kind of book is refused
  when a chapter has more than 999 paragraphs, a paragraph more than 999 sentences or the book more
  than 500,000, and an EPUB also when one of its XML files is over 2 MB, declares an entity or an
  attribute list, or has a namespace name over 256 characters. Control characters other than tab and
  line breaks become spaces, and a book is refused when it has more than 20,000,000 characters or a
  title, author or chapter title of more than 1,000. The time an import takes grows in proportion to
  the size of the text, including markup with tags that are never closed.
- Changed: `import` refuses a folder that already has a `book.json`. With `--replace` it imports over
  it and reports how many narrated sentences will be generated again. `--source` is now optional.
- Added: the Library shows the books folder, and Change sets another one for the next start. It is
  written to `settings.json` as `books`, and a missing folder is created. Books in the old folder are
  not moved.
- Changed: the Listen view opens on the book chosen in the Library, or with Now playing on the last
  book played, and has no book selector. A partly narrated book that is not queued now has Listen on
  its Library card. The view's chapter list shows every chapter except front matter,
  as a link when ready, else "Recording" or "Not yet", under "N of M ready". The player has icon
  buttons, back and forward one sentence in place of back one paragraph, and a speed button (0.75× to
  2×) that is remembered. The text is larger. The Flag sentence button is now labeled Sounds wrong?
  When the last book played is not in the books folder, Now playing says so and keeps your place.
- Added: when every chapter of a book has audio but not every sentence is in the current voice, its
  Library card reads "New voice not recorded" and has Narrate in the new voice. Change voice is now on
  the card of every book with a narrator, except the one being narrated.
- Changed: `run.ps1 serve` restarts a server that is already serving the books folder. It stops that
  server and its worker first, losing the batch in progress; a queue that was running carries on.
- Changed: the `serve` page opens on a Library, which replaces Progress and Queue. Each book has a card
  saying whether it needs a voice, is being narrated, waits in line, is partly narrated or is ready to
  listen to, with one action for that state. A card above the library shows the running narration and
  has Pause narration and Resume in place of the header's Start and Pause. The figures, the log and
  Stop now are under Details. Add a book opens the queue form, and Listen is now called Now playing.
  Voice has no header button: Choose a voice or Change voice on a book's card opens it.
- Added: book-nar reads the Python, the model folders, `HF_HOME`, the books folder, ffmpeg and the
  programs the guard watches from `settings.json` in the repository root (`--settings` names another
  file); `settings.example.json` lists the keys. A command that needs a key the file lacks exits with
  code 1, naming the file and the key, and `run.ps1` refuses in the same way without `python`.
- Changed: the guard waits for every program in `guarded_programs`, `EliteDangerous64.exe` by
  default, and `[]` watches nothing. The page names each one that is running and since when.
- Changed: `serve` finds a relative books folder beside `settings.json`, not in the current folder.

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
- Added: when every sentence of a chapter is narrated, `run.ps1 narrate` encodes the chapter to
  `audio/<number>.opus` (mono Opus, 32 kbps, 0.3 s between sentences and 0.8 s between paragraphs)
  and writes `manifest.json`, which gives every sentence's start and end in its chapter's file.
  A chapter is encoded again when any of its clips changes. `run.ps1 encode` and `run.ps1 manifest`
  do either by hand. `docs/manifest.md` documents the manifest.
- Added: `run.ps1 serve` serves a local page at `http://127.0.0.1:8470/` to watch and control narration.
  Progress shows the chapter and job counts, speed, finish time, Elite Dangerous's state, the card's
  free memory and the log. Queue adds books by folder with chapters and a batch size, reorders and
  removes jobs, and keeps them in `books/queue.json`. Start runs the jobs in order; Pause finishes the
  batch in progress and releases the GPU; Stop now kills the worker, losing at most that batch.
  `--host` listens on another address, such as a Tailscale one; the page has no login.
- Fixed: two narrations of one book could run at once and generate the same sentences twice. Now
  `run.ps1 narrate` refuses a book that another `narrate` or a `serve` job is narrating, naming that
  process and when it started, and exits with code 1; in `serve` the job fails with that message and
  the queue stops. The hold is released when its process exits or is killed, so a crashed run never
  blocks the book.
- Added: the `serve` page has a Listen view. It plays a book's encoded chapters with the chapter's text
  beside them, highlights the sentence being read, seeks when you click a sentence or move the
  position bar, and has buttons for play and pause, back a paragraph, and the previous and next
  chapter. The browser keeps the book and sentence, so reopening the page resumes there. Flag sentence
  marks the highlighted sentence to be made again with a new seed. The flag goes in
  `work/<chapter>/redo.jsonl` and queues that chapter as a job, which Start runs; the chapter is then
  encoded again and the manifest rewritten. Until the new clip is in the chapter file, the old one
  plays and the page shows the sentence as flagged. Chapter files are served with HTTP Range support,
  so the browser can seek in them.
- Added: the `serve` page has a Voice view for designing a book's narrator with the Qwen3-TTS
  VoiceDesign model. Give a description, a reference line, a language and a number of candidates
  (default 3); Design queues a job that makes one candidate per seed in `narrator/candidates/`, a WAV
  with a JSON beside it, under the same Elite guard and free-memory check as narration. The page plays
  the candidates, and Use this voice makes one the narrator as `voice import` does. When sentences
  are already narrated with the current voice, it says how many would be generated again and asks
  before switching.
- Fixed: a second `serve` on the same books folder, or on a port already in use, exits with
  code 1 instead of running a second server beside the first. On the same books folder, the message
  names the process that is serving and when it started.
