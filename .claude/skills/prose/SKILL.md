---
name: prose
description: Review the prose in a book-nar change against the AGENTS.md writing style rule — comments, docstrings, the CHANGELOG entry, the commit message, issue text and any touched docs page. Flags metaphor and flourish standing in for direct statement, and offers a literal rewrite for each. Use when the user invokes /prose, or says "check the prose", "is this mannered", "review my comments for style", "did I write anything mannered".
---

# Prose review

AGENTS.md states the rule this skill enforces:

> Mannered prose substitutes metaphor and flourish for direct statement. [...] It is also imprecise.
> Metaphors drag in connotations the writer did not choose and cannot control. The fix is to say
> what you mean. When a literal phrase is available, use it.

`/code-review` does not check this. This pass is the check.

## What to read

Default target is the working diff: `git diff HEAD`. With an argument, take that instead: a path, a
commit, or a range such as `HEAD~3..HEAD`.

Within the target, read only prose **added or changed by this diff**:

- `#` comments and docstrings in `booknar/`, `tools/` and `tests/`
- the `CHANGELOG.md` entry
- the commit message, when reviewing commits
- `docs/**/*.md`, `README.md`, `AGENTS.md`, `.claude/skills/**/*.md`
- text the CLI prints or the web UI shows

Do not review lines the diff did not touch.

## What the rule does not cover

Code identifiers and established technical terms:

- Function, class, variable and test names, however figurative.
- Domain vocabulary is literal here: narrator, voice, reference clip, clip, batch, chapter,
  paragraph, sentence, manifest, stage, prompt, seed, real time.
- Terms of art: a process is *killed*, a lock is *held*, a cache is *warm*, a job is *queued*, audio
  is *encoded*.

## The test to apply

For each candidate phrase:

1. **Is there a literal word for this?** If yes, the figurative phrase is mannered. "The dial worth
   turning" has one: the parameter worth varying.
2. **Does the metaphor drag in connotations the author did not choose?** "Guardrail" implies a crash
   is expected.
3. **Does the flourish carry information?** Cut it and read the sentence again.
4. **Would a reader have to decode it?**

If a literal reading is plausible in context, do not flag it. Prefer silence to noise.

## While you are here

Report these under a separate heading (AGENTS.md, **House conventions**):

- **Decision logs**: why an alternative was rejected, what the code used to be.
- **Historical commentary**: "this used to…", "no longer…".
- **Docstrings that restate the signature.**

## Output

Group by file, most severe first. Per finding:

```
booknar/narrate.py:88
  "the dial worth turning"
  Metaphor for a parameter. There is a literal word.
  → "the parameter worth varying"
```

Then one line saying how many lines of added prose were read. If nothing was found, say so and stop.

Do not edit files unless asked. When asked, apply the rewrites you proposed and nothing else.
