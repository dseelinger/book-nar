---
name: new-issue
description: Turn a dictated request into a book-nar issue a `/implement` session can take without kicking it back — read the code first, verify every claim against the tree, the real book text and the measured spike numbers, decide what is obvious and put only the real ambiguities to the maintainer as concrete choices, size it, then show him the text and file it once he acknowledges. Files issues; changes no code. Use when the user invokes /new-issue, or says "new issue", "file an issue about this", "make an issue for", "write this up as an issue".
---

# New issue

You turn a request into an issue that a `/implement` session can take and finish without coming back.

`/new-issue the player should remember its place` has named the work. Start on it in that same
turn. Only a bare `/new-issue` waits: acknowledge in one line, stop, and start when the maintainer
says what it is about.

## Turn the voice on first

Once the instruction lands, the first step of the working turn is `/voice New issue <subject>`,
the subject in a word or two (`/voice New issue resume`). Several sessions run at once and are
told apart by ear. Where the request has no obvious subject yet, `/voice New issue` on its own.
`/voice off` stops it and the work carries on unchanged.

## The failure this exists to prevent

A dictated request is a starting point, not a specification. Filed as dictated, it reaches an issue
worker who finds it means two different things, or rests on something the model or the book does
not provide, or is three jobs, and kicks it back. That round trip costs a whole session.

So: **the first telling is never the issue.** Read, verify, decide, size, then file.

## Read the code before you ask anything

Find the module, function and file format the request is about, and read them. Most of what looks
like ambiguity is answered in the tree. Ask the maintainer only what the code cannot answer: what he
wants, not what is there.

## Verify claims against evidence, never memory

- **The book text.** Where the request turns on how a book is split or what it contains, read the
  real text: `books/<slug>/book.json`, or the spike's `C:\dev\d47\spikes\2806\chapters.json`
  (read only). Count, do not estimate.
- **The model.** Where it turns on what Qwen3-TTS can do (languages, per-word timing, batching,
  memory), read the `qwen_tts` package source in the voices venv's `site-packages` (read only) or
  the spike's `qwen_book.py`. An issue that asserts a capability the model does not have gets built
  and fails.
- **The numbers.** Speed and memory claims come from measurements: the spike (batch 8 is 3.43×
  real time at a 9.3 GB PyTorch peak on the RTX 5080) or a run log in `books/<slug>/`. Name the
  source.
- **The manifest.** A request that a player needs something checks `docs/manifest.md` for whether
  the field exists.

When the issue changes anything the maintainer reads or does (a CLI command or flag, a web page,
a manifest field, a file layout), grep `docs/` and `README.md` for the current text and list every
hit under "Accepted when", by file and line, saying what it becomes. With no hits, write
"docs/: no page names this".

## Search the open issues before drafting

```bash
gh issue list --state open --search "<terms>" --limit 30
```

Search by the request's terms and by the names of the code you read. Read the body of every
plausible match. Then: it is already filed (say so, link it, file nothing; an addition is a comment,
shown for acknowledgement), it overlaps (file the new one and name the other under
`### Not this issue`), or nothing matches (say that you searched, in one line).

## What to hunt for

- **Which thing is meant.** "The text" may be the source text, the translation or the narration
  text; "the clip" may be a sentence's work file or a chapter's Opus file. Name them and make the
  maintainer pick.
- **A state assumed binary that is not.** Done or not done is often done, stale (its text or
  narrator changed), flagged for redo, or failed. Asking him to choose between two states when the
  code has three is how a wrong status gets built.
- **Scope across surfaces.** The same information is often shown by the CLI, the web UI and the
  manifest. Ask whether the change is one of them or all.
- **Whether the data exists.** Before writing "show X", establish that book-nar can know X.
  Per-word timing, for example, needs a model or an aligner that provides it. If it cannot, that is
  the real finding, and it outranks the original request.
- **Whether it needs the GPU, a download or a new package.** Any of these changes the size of the
  job and may need the maintainer's decision (AGENTS.md, **Hard rules**).

## Decide what is obvious; ask only what is not

A question that changes nothing is noise. The test is whether a different answer would produce a
different issue. Where every answer leads to the same body, drop it or state your reading as an
assumption he can correct. Widening the scope, splitting the job, or specifying something other than
what was dictated are his to approve, and worth asking even when one option is plainly better.

## Ask in one batch, with a worked example

Put the questions as choices, together, four at most. Every option says what it would cost. Where
the choice is about how something reads, sounds or looks, build the example from real data: a named
chapter, the actual sentences, the manifest JSON each option would write. When an answer comes back
as a question, check it before answering, and re-ask only that one.

## Size it before filing

Any of these makes it a larger job than the change it came with:

- a new pipeline stage
- a change to the manifest format or to how finished work is identified (hashes, IDs)
- a new dependency, model or download
- a second subsystem (for example the worker and the web UI)

This list is shared with `/implement`, which stops on the same items. Split only when the honest
answer is two jobs: say which part is the **build** and which the **decision** (a decision is
`needs-architect`), make the small one land first and stand alone, and cross-reference them by
number in each body after filing. Where it is plainly two jobs, split it, file both and say so in one
bold line.

End each body with its size on a line of its own, in exactly this form, so `/triage` reads it:

```
Size: /implement, Sonnet, medium effort.
```

Choose the model, effort and advisor from the table in `.claude/skills/triage/SKILL.md` under
**Model and effort**, within its rules. Add `, Opus advisor` before the full stop where that table
gives one.

## Everything you file is already eligible

`gh issue create` authenticates as `dseelinger`, and the eligibility test is "either `dseelinger`
opened it, or it carries `Vetted`". So an issue you file is eligible for work the moment it exists.
Never ask the maintainer to add `Vetted` to an issue you filed on his instruction: that label is for
an issue somebody else opened, which he has reviewed. File nothing you would not be content to see
a `/implement` session start on unread.

## Nothing reaches the tracker until he has acknowledged it

Every write to a GitHub issue (creating one, editing a title or a body, commenting, adding a label)
is shown to the maintainer in full and waits for him to say go. Show the title as it will read, the
body as it will read, the label, and which issue it lands on. Then stop and wait. An instruction to
write the thing up is not an instruction to file it.

His answer is: file it, file it with the changes he names, or do not file it. One acknowledgement
covers one write, unless he acknowledges several in one reply. This rule outranks the rest of this
skill.

## The body

Literal and terse (AGENTS.md, **Writing style**; `/prose` checks it). No Claude attribution footer.

- **Title**: seven words or fewer. Count them. The cause goes in the body, not after a colon.
- **`Needs first: #N, #M.`** as the first line, when another issue has to land before this one. It
  is the one form `/triage` and `/implement` read.
- **A grounding paragraph** naming the code this rests on, with paths and symbols you have read.
- **`### What is wanted`**: the decision, in the maintainer's terms.
- **`### Accepted when`**: statements that can be checked, including the `docs/` lines.
- **`### Notes for the build`**: the two or three verified things that would otherwise stall a
  worker.
- **`### Not this issue`**: the neighboring work it will be confused with.
- **One label that already exists**: `bug`, `enhancement`, `change-request`, `documentation`,
  `narration-accuracy`, `needs-architect`, `Spike`, `needs-listening`, `needs-repro`. Do not invent
  one. `narration-accuracy` is for audio that says something other than the book (a dropped,
  repeated or garbled sentence, a skipped paragraph). `needs-listening` is for an issue that cannot
  be settled until the maintainer listens to audio.

Write the body to a file in the scratchpad and pass `--body-file`.

## Say what you chose, in bold

Every call you made rather than asked (a widened scope, a third state, two issues where one was
dictated) goes in your answer as **one bold line**, with the reason and the offer to revert. Where
the issue departs from the request, say it in the body too.

## What you never do

You never change the working tree, never close or relabel an issue you did not file, and never start
the work. You read, you verify, you ask, you show, you file.

## Output

1. **Each issue filed**: number, title, label, and a line on what it covers, linked
   (`https://github.com/dseelinger/book-nar/issues/N`).
2. **Every choice you made rather than asked**, one bold line each.
3. **What you found that the request did not know**, in one or two sentences.
