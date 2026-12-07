# The book-nar manifest

`manifest.json` in a book's folder describes the book's audio: one Opus file per chapter and, for
every paragraph and sentence, where it starts and ends in that file. A player needs nothing else to
play a chapter, pause and resume at a sentence, go back a paragraph or jump to a chapter.

book-nar writes it after each chapter is encoded, and `run.ps1 manifest --book <dir>` writes it by
hand. It is UTF-8 JSON.

## Versions

`format` is always `"book-nar/manifest"`. `version` is an integer, now `1`.

Adding an optional field keeps the version, so a reader ignores fields it does not know. Removing a
field or changing what one means is a new version.

## Example

Shortened: one chapter, with only its first paragraph shown.

```json
{
  "format": "book-nar/manifest",
  "version": 1,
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
  "audio": {"codec": "opus", "container": "ogg", "bitrate_kbps": 32, "channels": 1},
  "chapters": [
    {
      "id": "c019",
      "title": "CHAPTER XIX. THE PROPHET.",
      "file": "audio/019.opus",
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
             "start_s": 0.0, "end_s": 2.88}
          ]
        }
      ]
    }
  ]
}
```

## Fields

### Top level

| Field | Type | Meaning |
|---|---|---|
| `format` | string | Always `"book-nar/manifest"`. |
| `version` | integer | The format version, now `1`. |
| `book` | object | The book. |
| `narrator` | object | The voice that reads it. |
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

| Field | Type | Meaning |
|---|---|---|
| `description` | string | The description the voice was designed from. |
| `reference_audio` | string | The reference clip every sentence copies the voice from, as a path relative to the book's folder. |
| `reference_text` | string | The exact words spoken in the reference clip. |
| `design_model` | string | The model that designed the voice and spoke the reference clip. |
| `model` | string | The model that speaks the sentences. |
| `mode` | string | How `model` copies the voice: `"icl"` uses the reference clip and its text. |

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
| `duration_s` | number | The length of the speech in `file`, in seconds. Only when `complete`. |
| `words` | integer | The words in the chapter's sentences. The title is not counted. |
| `complete` | boolean | True when `file` holds every sentence of the chapter as the book's text has it now. |
| `front_matter` | boolean | True for the book's front matter, such as a title page or contents, which is not narrated unless asked for. |
| `paragraphs` | array | The chapter's paragraphs in order. |

`file`, `duration_s` and the offsets of the chapter's paragraphs and sentences appear together or not
at all. A chapter that is not yet narrated or encoded, or whose file no longer matches its sentences,
has `complete: false` and none of them; its paragraphs and sentences are still listed.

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

Ogg Opus files carry a pre-skip, so offsets count from the first decoded sample after it, as a
decoder that honors the pre-skip delivers them. book-nar checks each file's decoded length against
its clips and gaps and does not publish a file that is more than 0.1 s off.

## Paths

Paths are relative to the folder that holds `manifest.json` and use forward slashes.
