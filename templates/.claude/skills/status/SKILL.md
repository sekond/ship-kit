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
REPO=$(basename "$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")")
# the build loop, if any: the installed system unit claude-build-serial@<repo>, or the systemd-run user unit claude-build-serial-<repo>
systemctl is-active "claude-build-serial@$REPO"; systemctl --user is-active "claude-build-serial-$REPO"
journalctl -u "claude-build-serial@$REPO" -n 15 --no-pager -o cat; journalctl --user -u "claude-build-serial-$REPO" -n 15 --no-pager -o cat
gh issue list --state all --search 'in:title "Build: "' --limit 3 --json number,title,updatedAt   # its tracking issues
gh issue list --state open --limit 100 --json number,title,labels,updatedAt
gh pr list --state open --json number,title,isDraft,statusCheckRollup,updatedAt,autoMergeRequest
git fetch --tags origin
git log $(git describe --tags --abbrev=0)..origin/@@INTEGRATION_BRANCH@@ --oneline
gh release view --json tagName,publishedAt
```

## Report, in this order

0. **Build** — only when a unit is active or a `Build: <milestone>` tracking issue exists:
   one line, running (the journal's last `[build] #N: …` line says on which issue; session logs
   are in `.build/logs/`) or ended. For an ended run, the totals line of the latest
   `### Build summary` comment on the tracking issue (`gh issue view <n> --comments`) and its
   blocked issues with the first line of each reason. Blocked issues are the "needs you" of a
   build; name them here and not again below. When everything merged, point at `/ship`.
1. **Needs you** — P0 and P1 open issues, and any PR whose CI is red or that has been open
   more than 3 days. If this section is empty, say "nothing needs you" as the first line.
2. **In flight** — open PRs with the check state. Auto-merge is unavailable on this
   private repo without a paid plan, so outside a build a green PR is waiting for a hand merge —
   say so. In a build the build loop merges a PR once it is approved and green.
@@IF release_on_merge@@
3. **Merged but unreleased** — this repository releases every merge itself, so a commit on `main` after
   the newest tag is a release that is running or failed: name the Release run of that commit and its
   result (`gh run list --workflow release.yml --limit 5`).
@@ELSE@@
3. **Merged but unreleased** — commits on @@INTEGRATION_BRANCH@@ since the last tag, and the issues
   they closed. If the count is over 5, or the oldest is over 14 days old, say plainly that a
   release is overdue and name the version `/ship` would cut.
@@ENDIF@@
4. **Backlog shape** — counts by priority and area. One line, not a table per dimension.
@@IF release_on_merge@@
5. **Drift** — the newest tag is ahead of `VERSION` by the patches released on merge, and that is in
   order. A `VERSION` above the newest tag is a finding (a `/ship` release that did not finish), reported
   at the top of this section with both numbers.
@@ELSE@@
5. **Drift** — `VERSION` against the latest tag@@VERSION_FILE_DRIFT@@. A mismatch
   is a finding, reported at the top of this section with both numbers.
@@ENDIF@@

## Rules

- Numbers go in a table or on their own line, never inside a sentence.
- Silence is a valid report. "12 open, nothing over P2, last release 4 days ago" is the whole
  output on a quiet week — do not pad it.
- Do not offer to fix anything. This command reports; the user decides.
