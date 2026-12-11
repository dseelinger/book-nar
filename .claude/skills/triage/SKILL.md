---
name: triage
description: Read the open book-nar GitHub issues that are ready to be implemented and report a build order — what to do next, the model and effort each issue is worth, and the few that are worth a code review. Writes the grid to .claude/triage-state.json for /implement, then offers to start the next issue in its own /implement session, one at a time, until the queue is empty. Files and labels nothing, and starts a session only when the maintainer accepts the offer. Use when the user invokes /triage, or says "what should I work on", "triage the issues", "what's next".
---

# Triage

Run this in the desktop app. The report is a table, and a terminal does not render tables.

Lanes and overnight mode (d47's `/triage lanes` and `/triage overnight`) are not ported to book-nar
yet. Given either word, say so in one line and run a plain triage.

## Turn the voice on first

Before the first `gh` call, run `/voice Triage session`. Keep the second word: the voice reads
"Triage" on its own as "tree-uh". When this session already turned the voice on or off (as
`/coordinator` does), leave it as it is.

## The eligible set

```bash
gh issue list --state open --limit 300 --json number,title,labels,author,createdAt
```

Keep an issue only if all of these hold:

- It does not carry `needs-architect`: it needs a pass through `/architect` first.
- Either `dseelinger` opened it, or it carries `Vetted`.
- It does not carry `tabled`.

Say in one line how many survived and how many each rule removed. Counts only.

## Architect work comes first

If any open issue carries `needs-architect` and not `tabled`, say so before going further: one line
with the count and every number as a link. Then ask with `AskUserQuestion` whether to continue, the
first option continuing. On no, stop: no table, no grid written.

## What each issue needs first

```bash
gh issue list --state open --limit 300 --json number,body --jq '.[] | {n: .number, needs: ([.body | scan("(?:^|[^`])Needs(?: first:| #[0-9])[^.\n]*")] | map([scan("#[0-9]+") | ltrimstr("#")]) | add // [] | unique)} | select(.needs != []) | "\(.n): \(.needs | join(" "))"'
```

A needed issue is done when it is not in the open list, or when `git log main --format=%B` has the
line `Fixes #N`. An eligible issue with a needed issue that is not done is **waiting**.

## The size each issue names

`/new-issue` and `/architect` end each body with `Size: /implement, Sonnet, medium effort.`

```bash
gh issue list --state open --limit 300 --json number,body --jq '.[] | .number as $n | [.body | scan("(?mi)^.*(?:^[-* ]*Size:|/issue-worker|/implement).*$")] | map(select(test("(?i)opus|sonnet|haiku"))) | first // empty | . as $l | capture("(?i)(?<m>opus|sonnet|haiku).*?[^a-z](?<e>xhigh|low|medium|high|max)([^a-z]|$)") | "\($n): \(.m | ascii_downcase) \(.e | ascii_downcase)\(if ($l | test("(?i)opus advisor|advisor[^.]*opus")) then " opus" else "" end)"'
```

An issue that prints nothing is sized from **Model and effort**. An issue that prints a size uses it,
unless it breaks one of that section's rules, which win:

- `sonnet high` becomes `opus high`.
- `low` becomes `medium` on any issue whose fix changes `booknar/`. Where unclear, assume it does.
- `haiku` with an advisor loses the advisor.

List each correction under the table.

## Read only what you need

Title and labels rank most issues. Fetch bodies only for the first three issues in the queue.

## Order

Development is sequential: one checkout, one session at a time, so the order is a queue. Rank by,
in this order:

1. **Blocking.** A waiting issue ranks after every issue it needs. Where one of those is not in the
   queue, the waiting issue is left out too and named in **Not now**.
2. **Bugs.** A `bug` issue ranks ahead of every issue without it, and so does every issue it needs,
   followed through the needs chain.
3. **Truth and lost work.** Within each set, a `narration-accuracy` issue, an issue that loses or
   regenerates finished work, or one where the Elite guard fails, outranks a nicety. Audio that says
   something other than the book is the worst thing book-nar does; a GPU run during play is the
   second.
4. **Adjacency.** Issues touching the same module go consecutive.
5. **Certainty.** A cheap, well-diagnosed fix before an expensive, vague one.

`needs-repro`, `needs-listening` and `Spike` sink to the end of their set.

The report is about finishing issues, not about releases. Say nothing about versions, release
groups, what ships together or when to cut a release; the maintainer decides that.

## Model and effort

Emit the exact tokens: `opus` / `sonnet` / `haiku`, `low` / `medium` / `high` / `xhigh` / `max`, and
`opus` or nothing for the advisor.

| Model | Effort | Advisor | When |
| --- | --- | --- | --- |
| `haiku` | `medium` | | Docs or a string only. Almost never. |
| `sonnet` | `medium` | | The default. The issue names the cause and the fix follows from it. |
| `sonnet` | `medium` | `opus` | The cause is named but the fix is a judgment: placement, which of several sites changes, how a page reads. |
| `opus` | `high` | | The fix crosses the supervisor and worker processes, changes how finished work is identified (hashes, IDs, atomic writes), changes the manifest format or the Elite guard, or the issue names a symptom without a cause. |

The advisor is a stronger model the session consults before choosing the fix and before committing.
Do not give `haiku` an advisor, and do not pair `sonnet` with `high`. `low` only for a change whose
diff you could write from the title. `xhigh` or `max` where the issue is an architecture question
filed as a bug: flag it as a candidate for `needs-architect` instead.

Never go below `medium` on a change to `booknar/`.

## Review

The default is no review; leave the cell blank.

Recommend `/code-review` only when the fix is likely to touch:

- resume: the hashes, IDs or temp-and-rename writes that keep finished work from being lost or made
  twice;
- the Elite guard or the supervisor and worker split;
- the manifest format a player reads;
- anything that could write to the read-only reference folders or the voices venv.

Recommend `/security-review` only for: a web server bound beyond `127.0.0.1`, a file-serving or
upload path (path traversal), an API key or a new cloud destination. Not for anything else.

## Output

Markdown, short:

1. One line: how many eligible, and what the filter removed.
2. **Next up**, one table:

   | # | Issue | Labels | Model | Effort | Advisor | Review |
   | --- | --- | --- | --- | --- | --- | --- |
   | [12](https://github.com/dseelinger/book-nar/issues/12) | Keep clips written before a kill | bug | `opus` | `high` | | `/code-review` |
   | [14](https://github.com/dseelinger/book-nar/issues/14) | Show the batch in progress | enhancement | `sonnet` | `medium` | | |

   Rows are in queue order. Every issue number is a link, in the table and in prose
   (`[#12](https://github.com/dseelinger/book-nar/issues/12)`). Shorten titles to the claim. Under
   the table, one `Resized:` line per corrected size, if any.
3. **Not now**: anything eligible left out of the queue, and why, including waiting issues and the
   numbers they wait on. Omit when empty.

No preamble, no restating the rules.

## Save the grid

After the report, write the same rows to `.claude/triage-state.json` in the main checkout with the
Write tool (the path is `$(git rev-parse --show-toplevel)/.claude/triage-state.json`). `/implement`
reads it for the size and the review. The file is not tracked.

```json
{
  "generated": "2026-12-06T15:04:00Z",
  "eligible": 9,
  "issues": {
    "12": {"title": "Keep clips written before a kill",
           "model": "opus", "effort": "high",
           "review": "/code-review"}
  }
}
```

- `generated` is UTC, from `date -u`, never from memory.
- Every issue in **Next up** gets a row. `advisor` and `review` are optional.
- Write the whole file each run.

Say it was written in one line at the end, with the issue count.

## Offer the next issue

After the grid is written, offer to start the first row of **Next up** in its own session. When that
issue lands, offer the next one, until the queue is empty. Every session works in the main checkout on
`main`, so only one may be open at a time, and only one offer.

Skip this section when `/coordinator` ran the triage: it makes its own recommendation.

### Before each offer

All of these must hold. If one does not, offer nothing, say which one failed, and stop:

- `git status --porcelain` prints nothing.
- `mcp__ccd_session_mgmt__list_sessions` shows no other session working on an issue in this checkout,
  whether this session started it or not. One that waits for the maintainer's answer counts as
  working.
- No earlier offer is still open.

### The offer

Call `mcp__ccd_session__start_session` (load it with `ToolSearch` if needed). It shows a card, and
nothing runs until the maintainer accepts it. Make one call, for one issue:

| Parameter | Value |
| --- | --- |
| `initiation` | `own_initiative`, for every issue. Never `user_asked`: it starts without asking. |
| `title` | `Implement #<N>: <short title>`, under 60 characters |
| `name` | `implement-<N>` |
| `prompt` | `/implement <N>`, and nothing else |
| `background` | The issue's title and link, that `/triage` chose it, the review the grid names, and that the session works in the main checkout on `main` with no branch or worktree |
| `context` | `fresh` |
| `use_worktree` | `false`, always set |
| `model` | The full model id for the row's model |
| `effort` | The row's effort |

Above the card, name the issue as a link with its model and effort, in one line. Add a line for each of
these that applies:

- The row has an advisor. The call cannot set one, so the maintainer sets it in the new session.
- The row asks for a higher model or effort than this session has. The app ignores a higher value, so
  the new session would run at this session's level. The maintainer can raise this session first, or
  start `/implement <N>` by hand.

Then end the turn. Do not poll the session or schedule a check on it.

Where `start_session` is not available, give the `/implement <N>` line with its model and effort
instead.

### When the session reports back

The app continues this session when the started one ends a turn. The end of a turn does not mean the
issue landed, and neither does the session's own report. Check:

```bash
gh issue view <N> --json state -q .state
git status --porcelain
```

- **`CLOSED`, and the tree is clean:** it landed. Say so in one line, with the issue as a link. Then
  rank again: run the eligible set, the needs check and the sizes afresh, because the landed issue may
  unblock a waiting one and its session may have filed a new one. Write the grid again and offer the
  new first row. Show the full report again only when the order changed beyond the landed row leaving
  it. Do not repeat the `needs-architect` question; give new ones one line.
- **Anything else:** it did not land. Say what the session is waiting for or where it stopped, link the
  session, and offer nothing. Never go on to the next issue past one that did not land.

The app does not continue this session after a turn the maintainer drove in the other one, such as
answering its question. When the maintainer next writes here, "next" for example, run this check
first.

### When it stops

- **No rows are left in Next up.** Say that the queue is empty, and list what is in **Not now**.
- **The maintainer declines an offer, or says to stop.** Do not offer that issue again in this session.
  On "skip", withdraw the card with `mcp__ccd_session__dismiss_task` if it is still open, and offer the
  next row whose needed issues are all done.
- **The maintainer chooses "Do it here".** Run `/implement <N>` in this session, then make the same
  check and go on to the next offer.

## What this does not do

It files nothing, labels nothing and closes nothing. It changes no code unless the maintainer chooses
"Do it here", and it starts no session the maintainer has not accepted.
