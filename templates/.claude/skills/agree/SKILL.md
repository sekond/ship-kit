---
description: Agree the checks of an issue's contract before any code exists — one short pass by the dispatcher in an autonomous build; not for humans
argument-hint: "<issue-number>"
allowed-tools:
  - Bash
  - Read
  - Grep
  - Glob
---

# Agree the contract of issue #$ARGUMENTS

No code exists yet. You have five minutes and one round. Read the issue and its PRD:

```bash
gh issue view $ARGUMENTS --json title,body
```

For each `checks` entry of its `contract` block, ask one question: if this check passes, is its
**Done when** box true? A test that could pass with the box false, a command that proves
something else, a `screen` nobody could judge from a screenshot: those need amending. So does a
`command` that assumes installed dependencies: it runs in a clean checkout with nothing installed
and has to set up its own environment (`uv run …`, `npm ci && …`). Do not add scope, and do not
ask anyone anything.

Post exactly one comment, then end the session:

```bash
gh issue comment $ARGUMENTS --body-file <file>
```

Its first line is exactly `**Contract agreed.**`. If you amended anything, follow it with the
amended `contract` block and one line per change saying why. The dispatcher copies its `checks`
into the issue, and the worker and the reviewer read them there.
