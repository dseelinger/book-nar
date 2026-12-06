---
name: not-ready
description: List every open book-nar issue that cannot be built yet — those labelled needs-architect, and every open spike (the Spike label) — leaving out tabled ones. Reports only; labels, files and starts nothing. Use when the user invokes /not-ready, or says "what needs the architect", "what is under-specified", "list the spikes", "what isn't ready to build".
---

# Not ready

`needs-architect` keeps an issue out of `/triage`. A `Spike` is an investigation that ends in a
finding, not a fix. This skill lists both, leaving out any issue labelled `tabled`. It reads and
reports; it does not label, comment, file or start a session.

## The query

```bash
gh issue list --state open --limit 500 --search 'label:needs-architect,Spike -label:tabled' --json number,title,labels,author --jq '.[] | "\(.number)\t\([.labels[].name] | map(select(. == "needs-architect" or . == "Spike" or . == "Vetted")) | join(","))\t\(.author.login)\t\(.title)"'
```

Do not fetch bodies. The title and labels are the report.

## The report

Two tables, newest first:

1. **Spikes**: issues labelled `Spike`, with or without `needs-architect`.
2. **Needs the Architect**: issues labelled `needs-architect` and not `Spike`.

Columns: issue, title, notes. Every number is a link,
`[N](https://github.com/dseelinger/book-nar/issues/N)`. The notes column is empty unless a spike
also carries `needs-architect`, or someone other than `dseelinger` opened it (name the author and
whether it carries `Vetted`).

Above the tables, one line with the count for each. Below them, nothing. Leave out an empty table; if
both are empty, say so in one line.
