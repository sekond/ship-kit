---
description: One screen — open work by priority, PRs in flight, what is merged but unreleased
allowed-tools:
  - Bash
  - Read
  - Grep
---

# Status

One screen for @@PROJECT@@. Read-only. No fixing, no filing, no asking what to do next.

## Gather

```bash
test -f .build/milestone && python3 scripts/build.py status     # the autonomous build, if any
gh issue list --state open --limit 100 --json number,title,labels,updatedAt
gh pr list --state open --json number,title,isDraft,statusCheckRollup,updatedAt,autoMergeRequest
git fetch --tags origin
git log $(git describe --tags --abbrev=0)..origin/@@INTEGRATION_BRANCH@@ --oneline
gh release view --json tagName,publishedAt
```

## Report, in this order

0. **Build** — only when `.build/milestone` exists: the status board `scripts/build.py status`
   printed, as is (milestone, merged / running / parked / waiting, the table, the task
   manager's last decisions), then one line: running, paused until when, finished, or
   stopped and why. Parked issues are the "needs you" of a build; name them here and not
   again below. If the state says finished and the digest is on the tracking issue, say so
   and point at `/ship`.
1. **Needs you** — P0 and P1 open issues, and any PR whose CI is red or that has been open
   more than 3 days. If this section is empty, say "nothing needs you" as the first line.
2. **In flight** — open PRs with the check state. Auto-merge is unavailable on this
   private repo without a paid plan, so outside a build a green PR is waiting for a hand merge —
   say so. In a build the dispatcher merges a PR once it is approved and green.
3. **Merged but unreleased** — commits on @@INTEGRATION_BRANCH@@ since the last tag, and the issues
   they closed. If the count is over 5, or the oldest is over 14 days old, say plainly that a
   release is overdue and name the version `/ship` would cut.
4. **Backlog shape** — counts by priority and area. One line, not a table per dimension.
5. **Drift** — `VERSION` against the latest tag@@VERSION_FILE_DRIFT@@. A mismatch
   is a finding, reported at the top of this section with both numbers.

## Rules

- Numbers go in a table or on their own line, never inside a sentence.
- Silence is a valid report. "12 open, nothing over P2, last release 4 days ago" is the whole
  output on a quiet week — do not pad it.
- Do not offer to fix anything. This command reports; the user decides.
