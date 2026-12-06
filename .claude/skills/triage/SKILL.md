---
name: triage
description: Read the open book-nar GitHub issues that are ready to be implemented and report a build order — what to do next, which issues ship together as one release, the model and effort each is worth, and the few that are worth a code review. Writes the grid to .claude/triage-state.json for /issue-worker. Reports only; files, labels and starts nothing. Use when the user invokes /triage, or says "what should I work on", "triage the issues", "what's next", "plan the next release".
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

`/new-issue` and `/architect` end each body with `Size: /issue-worker, Sonnet, medium effort.`

```bash
gh issue list --state open --limit 300 --json number,body --jq '.[] | .number as $n | [.body | scan("(?mi)^.*(?:^[-* ]*Size:|/issue-worker).*$")] | map(select(test("(?i)opus|sonnet|haiku"))) | first // empty | . as $l | capture("(?i)(?<m>opus|sonnet|haiku).*?[^a-z](?<e>xhigh|low|medium|high|max)([^a-z]|$)") | "\($n): \(.m | ascii_downcase) \(.e | ascii_downcase)\(if ($l | test("(?i)opus advisor|advisor[^.]*opus")) then " opus" else "" end)"'
```

An issue that prints nothing is sized from **Model and effort**. An issue that prints a size uses it,
unless it breaks one of that section's rules, which win:

- `sonnet high` becomes `opus high`.
- `low` becomes `medium` on any issue whose fix changes `booknar/`. Where unclear, assume it does.
- `haiku` with an advisor loses the advisor.

List each correction under the table.

## Read only what you need

Title and labels rank most issues. Fetch bodies only for the issues going into the first release
group.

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

## Release groups

The current version is the newest tag: `git tag --list 'v*' --sort=-v:refname | head -1`. With no
tag, it is 0.0.0 and the first release is 0.1.0.

A corrected behavior is a patch; a capability added or removed is a minor. A group is what ships
under one version:

- **2 to 5 issues**, sharing a subject so they fold into one changelog section.
- **The same increment.** A group holding a fix and a new capability is split. A single issue that
  adds a capability can be its own minor.

Name each group with the version it would take and a working title of seven words or fewer
(`0.1.1 — Resume survives a killed worker`). Both are provisional.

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

## Review, and its budget

The default is no review; leave the cell blank.

Recommend `/code-review` only when the fix is likely to touch:

- resume: the hashes, IDs or temp-and-rename writes that keep finished work from being lost or made
  twice;
- the Elite guard or the supervisor and worker split;
- the manifest format a player reads;
- anything that could write to the read-only reference folders or the voices venv.

Recommend `/security-review` only for: a web server bound beyond `127.0.0.1`, a file-serving or
upload path (path traversal), an API key or a new cloud destination. Not for anything else.

**At most one review recommendation per release group.**

## Output

Markdown, short:

1. One line: how many eligible, and what the filter removed.
2. **Next up**, one table:

   | Release | # | Issue | Labels | Model | Effort | Advisor | Review |
   | --- | --- | --- | --- | --- | --- | --- | --- |
   | 0.1.1 — Resume survives a killed worker | [12](https://github.com/dseelinger/book-nar/issues/12) | Keep clips written before a kill | bug | `opus` | `high` | | `/code-review` |
   | | [14](https://github.com/dseelinger/book-nar/issues/14) | Show the batch in progress | enhancement | `sonnet` | `medium` | | |

   A group's issues are consecutive rows; the version and title go in the first row only. Every
   issue number is a link, in the table and in prose (`[#12](https://github.com/dseelinger/book-nar/issues/12)`).
   Shorten titles to the claim. Under the table, one `Resized:` line per corrected size, if any.
3. **Not now**: anything eligible left out of every group, and why, including waiting issues and
   the numbers they wait on. Omit when empty.

No preamble, no restating the rules.

## Save the grid

After the report, write the same rows to `.claude/triage-state.json` in the main checkout with the
Write tool (the path is `$(git rev-parse --show-toplevel)/.claude/triage-state.json`). `/issue-worker`
reads it for the size and the review. The file is not tracked.

```json
{
  "generated": "2026-12-06T15:04:00Z",
  "eligible": 9,
  "issues": {
    "12": {"title": "Keep clips written before a kill",
           "model": "opus", "effort": "high",
           "release": "0.1.1 - Resume survives a killed worker",
           "review": "/code-review"}
  }
}
```

- `generated` is UTC, from `date -u`, never from memory.
- Every issue in **Next up** gets a row. `advisor`, `release` and `review` are optional.
- Write the whole file each run.

Say it was written in one line at the end, with the issue count.

## What this does not do

It files nothing, labels nothing, closes nothing and starts no work.
