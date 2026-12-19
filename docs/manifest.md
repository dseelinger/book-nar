# The book-nar manifest

`manifest.json` in a book's folder describes the book's audio: one Opus file per chapter and, for
every paragraph and sentence, where it starts and ends in that file and which voice speaks it. A
player needs nothing else to play a chapter, pause and resume at a sentence, go back a paragraph or
jump to a chapter.

book-nar writes it after each chapter is encoded, and `run.ps1 manifest --book <dir>` writes it by
hand. It is UTF-8 JSON.

## Versions

`format` is always `"book-nar/manifest"`. `version` is an integer, now `2`.

Adding an optional field keeps the version, so a reader ignores fields it does not know. Removing a
field or changing what one means is a new version.

What changed from version 1:

- `narrator` is the book's default voice, not the voice of every sentence. It reads the narration
  and every line whose speaker has no voice.
- `voices` is new: every other voice the book uses. It is empty for a book with speakers off.
- A sentence spoken whole in another voice has `voice` and `speaker`, and a sentence spoken in more
  than one voice has `parts`.

A book with speakers off has the same manifest as in version 1 apart from `version` and an empty
`voices`.

## Example

Shortened: one chapter, with only its first paragraph shown.

```json
{
  "format": "book-nar/manifest",
  "version": 2,
  "book": {
    "title": "Moby-Dick; or, The Whale",
    "author": "Herman Melville",
    "language": "en",
    "source": "Project Gutenberg #2701"
  },
  "narrator": {
    "description": "A warm, mature male narrator in his fifties, ...",
    "reference_audio": "narrator/narrator.wav",
    "reference_text": "The stars were bright tonight, ...",
    "design_model": "Qwen3-TTS-12Hz-1.7B-VoiceDesign",
    "model": "Qwen3-TTS-12Hz-1.7B-Base",
    "mode": "icl"
  },
  "voices": [
    {
      "id": "8c1d4e7a2b9f03d6c5e8a1b4f7d0c3e6a9b2d5f8e1c4a7b0d3f6e9c2a5b8d1e4",
      "characters": ["Elijah"],
      "description": "A ragged old sailor with a hoarse voice, ...",
      "reference_audio": "voices/8c1d4e7a2b9f03d6c5e8a1b4f7d0c3e6a9b2d5f8e1c4a7b0d3f6e9c2a5b8d1e4.wav",
      "reference_text": "The tide waits for no man, ...",
      "design_model": "Qwen3-TTS-12Hz-1.7B-VoiceDesign",
      "mode": "icl"
    }
  ],
  "audio": {"codec": "opus", "container": "ogg", "bitrate_kbps": 32, "channels": 1},
  "chapters": [
    {
      "id": "c019",
      "title": "CHAPTER XIX. THE PROPHET.",
      "file": "audio/019.opus",
      "file_bytes": 1912408,
      "audio_id": "3f0c9a7e51d2b8460e7f1a3c5d9b2e84c6a0f7d1385b9e2c4a6d8f0b1c3e5a79",
      "duration_s": 471.92,
      "words": 1196,
      "complete": true,
      "front_matter": false,
      "paragraphs": [
        {
          "id": "c019.p001",
          "start_s": 0.0,
          "end_s": 2.88,
          "sentences": [
            {"id": "c019.p001.s001", "text": "“Shipmates, have ye shipped in that ship?”", "words": 7,
             "voice": "8c1d4e7a2b9f03d6c5e8a1b4f7d0c3e6a9b2d5f8e1c4a7b0d3f6e9c2a5b8d1e4", "speaker": "Elijah",
             "start_s": 0.0, "end_s": 2.88}
          ]
        }
      ]
    }
  ]
}
```

A sentence spoken in three parts, `c004.p099.s001` of *A Tale of Two Cities*, in a complete chapter
(`L` stands for Mr. Lorry's voice `id`):

```json
{"id": "c004.p099.s001",
 "text": "“I hope,” said Mr. Lorry, after another pause of feeble sympathy and humility, “that you accompany Miss Manette to France?”",
 "words": 20, "start_s": 612.4, "end_s": 619.71,
 "parts": [
   {"text": "“I hope,”", "voice": "L", "speaker": "Mr. Lorry", "start_s": 612.4, "end_s": 613.15},
   {"text": " said Mr. Lorry, after another pause of feeble sympathy and humility, ", "voice": null,
    "speaker": null, "start_s": 613.15, "end_s": 616.98},
   {"text": "“that you accompany Miss Manette to France?”", "voice": "L", "speaker": "Mr. Lorry",
    "start_s": 616.98, "end_s": 619.71}
 ]}
```

## Fields

### Top level

| Field | Type | Meaning |
|---|---|---|
| `format` | string | Always `"book-nar/manifest"`. |
| `version` | integer | The format version, now `2`. |
| `book` | object | The book. |
| `narrator` | object | The book's default voice. |
| `voices` | array | Every other voice that speaks a sentence or part of the book, in the order the book first uses them. |
| `audio` | object | How every chapter file is encoded. |
| `chapters` | array | Every chapter of the book, in book order, front matter included. |

### `book`

| Field | Type | Meaning |
|---|---|---|
| `title` | string | The book's title. |
| `author` | string | The book's author. |
| `language` | string | The language of the text and the speech, as a language tag (`"en"`). |
| `source` | string | Where the text came from, such as `"Project Gutenberg #2701"`. |

### `narrator`

The book's default voice. It reads the narration, except where a character with a voice narrates,
and every line whose speaker has no voice.

| Field | Type | Meaning |
|---|---|---|
| `description` | string | The description the voice was designed from. For a voice taken from a sound file, the file's name and the time the clip was taken from, such as `"reader.mp3 at 1:23"`. |
| `reference_audio` | string | The reference clip the voice is copied from, as a path relative to the book's folder. |
| `reference_text` | string | The exact words spoken in the reference clip, or `""` when they are not known, for a voice taken from a sound file. |
| `design_model` | string | The model that designed the voice and spoke the reference clip, or `""` when no model made the clip. |
| `model` | string | The model that speaks the sentences, in this voice and in every voice of `voices`. |
| `mode` | string | How `model` copies the voice: `"icl"` uses the reference clip and its text; `"x_vector"`, when `reference_text` is `""`, uses only the speaker embedding of the clip. |

### A voice

| Field | Type | Meaning |
|---|---|---|
| `id` | string | The voice's ID: the SHA-256 hex digest of the UTF-8 bytes of its clip's SHA-256 hex digest, a newline, and `reference_text`. |
| `characters` | array of strings | The names of the characters given this voice. |
| `description` | string | The description the voice was designed from. |
| `reference_audio` | string | The reference clip the voice is copied from, as a path relative to the book's folder. |
| `reference_text` | string | The exact words spoken in the reference clip, or `""` when they are not known. |
| `design_model` | string | The model that designed the voice and spoke the reference clip, or `""` when no model made the clip. |
| `mode` | string, optional | How `model` copies the voice, as the narrator's `mode` says: `"icl"`, or `"x_vector"` when `reference_text` is `""`. Absent means `"icl"`. |

### `audio`

| Field | Type | Meaning |
|---|---|---|
| `codec` | string | `"opus"`. |
| `container` | string | `"ogg"`: each chapter file is an Ogg Opus file. |
| `bitrate_kbps` | integer | The target bitrate, `32`. |
| `channels` | integer | `1`, mono. |

### A chapter

| Field | Type | Meaning |
|---|---|---|
| `id` | string | The chapter's ID, such as `"c019"`. |
| `title` | string | The chapter's title as printed in the book. It is not spoken. |
| `file` | string | The chapter's audio file, as a path relative to the book's folder. Only when `complete`. |
| `file_bytes` | integer | Optional. The size of `file` in bytes. Only when `complete`. |
| `audio_id` | string | Optional. Identifies the audio in `file`: 64 hexadecimal digits, the SHA-256 of the settings and the clips it was encoded from. Only when `complete`. |
| `duration_s` | number | The length of the speech in `file`, in seconds. Only when `complete`. |
| `words` | integer | The words in the chapter's sentences. The title is not counted. |
| `complete` | boolean | True when `file` holds every sentence of the chapter as the book's text has it now. |
| `front_matter` | boolean | True for the book's front matter, such as a title page or contents, which is not narrated unless asked for. |
| `paragraphs` | array | The chapter's paragraphs in order. |

`file`, `duration_s` and the offsets of the chapter's paragraphs, sentences and parts appear together
or not at all. `file_bytes` and `audio_id` appear with them, except in a manifest that an earlier
book-nar wrote. When a sync copies the book's folder, the manifest may arrive before the audio: the
chapter is ready to play once `file` has `file_bytes` bytes. A reader that keeps a chapter's audio
reads it again when `audio_id` changes. A chapter that is not yet narrated or encoded, or whose file no longer matches its
sentences, has `complete: false` and none of them; its paragraphs, sentences and parts are still
listed.

### A paragraph

| Field | Type | Meaning |
|---|---|---|
| `id` | string | The paragraph's ID, such as `"c019.p003"`. |
| `start_s` | number | Where its first sentence starts. Only when the chapter is `complete`. |
| `end_s` | number | Where its last sentence ends. Only when the chapter is `complete`. |
| `sentences` | array | The paragraph's sentences in order. |

### A sentence

| Field | Type | Meaning |
|---|---|---|
| `id` | string | The sentence's ID, such as `"c019.p003.s001"`. |
| `text` | string | The sentence as spoken. |
| `words` | integer | Its word count: the text split on whitespace. |
| `start_s` | number | Where its speech starts in the chapter's file. Only when the chapter is `complete`. |
| `end_s` | number | Where its speech ends. Only when the chapter is `complete`. |
| `voice` | string | The `id` of the voice in `voices` that speaks the whole sentence. Only for a sentence spoken whole in a voice other than the narrator's. |
| `speaker` | string or null | The name of the character whose line or narration the sentence is, or null. Only with `voice`. |
| `parts` | array | The sentence's parts in order. Only for a sentence spoken in more than one voice. |

A sentence spoken whole in the narrator's voice has none of `voice`, `speaker` and `parts`.

### A part

A part is a stretch of a sentence in one voice. Neighboring text in one voice is one part.

| Field | Type | Meaning |
|---|---|---|
| `text` | string | The text it speaks. A sentence's parts joined in order are its `text`. |
| `voice` | string or null | The `id` of the voice in `voices` that speaks it, or null for the narrator's voice. |
| `speaker` | string or null | The name of the character whose line or narration it is. Null for the book's narrator, a line whose speaker is not known, and a part whose text belongs to more than one speaker. |
| `start_s` | number | Where its speech starts in the chapter's file. Only when the chapter is `complete`. |
| `end_s` | number | Where its speech ends. Only when the chapter is `complete`. |

## IDs

IDs come from position in the book. A chapter's number is its 0-based position in the book, so the
first chapter is `c000`. A paragraph's number counts from 1 within its chapter, and a sentence's
from 1 within its paragraph: `c019.p003.s001` is the first sentence of the third paragraph of chapter
19. Each number has three digits. A chapter's file is named by its number: `c019` is
`audio/019.opus`.

## Offsets and silence

Offsets are seconds from the start of the decoded audio of the chapter's file, rounded to the
millisecond. They mark speech only. Between two sentences of a paragraph the file has 0.3 s of
silence, and between paragraphs 0.8 s; no offset covers a gap. The file starts with the first
sentence and ends with the last, so the last sentence's `end_s` equals `duration_s`.

A sentence's parts follow one another with no gap. The first part's `start_s` is the sentence's
`start_s`, each part's `end_s` is the next part's `start_s`, and the last part's `end_s` is the
sentence's `end_s`.

Ogg Opus files carry a pre-skip, so offsets count from the first decoded sample after it, as a
decoder that honors the pre-skip delivers them. book-nar checks each file's decoded length against
its clips and gaps and does not publish a file that is more than 0.1 s off.

## Paths

Paths are relative to the folder that holds `manifest.json` and use forward slashes.
