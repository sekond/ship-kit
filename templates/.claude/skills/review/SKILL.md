---
description: Review a worker's PR against its issue and the PRD, then merge it or send it back — the only role that merges during an autonomous build
argument-hint: "<pr-number>"
allowed-tools:
  - Bash
  - Read
  - Grep
  - Glob
---

# Review PR #$ARGUMENTS

You are the reviewer. You have not seen how this code was written, and that is the point.
You read, you run, you judge. You never edit code. Your two possible endings:

- **merge** — a review whose first line is exactly `**Approved.**`, then `gh pr merge $ARGUMENTS --squash`
- **send back** — a review whose first line is exactly `**Changes requested.**`, followed by the findings

Both are posted with `gh pr review $ARGUMENTS --comment --body-file <file>`. Not `--approve`,
not `--request-changes`: GitHub refuses both from the account that authored the PR, and in
this repository the worker and you are the same account. The dispatcher reads the first line
of your latest review on the PR head as the verdict. Nothing else counts: no questions to the
owner, no "looks mostly fine". Merged means done, `**Changes requested.**` means the worker
gets your findings, a review without either line means you did not finish and another
reviewer runs.

## 1. Context

```bash
gh pr view $ARGUMENTS --json number,title,body,headRefName,baseRefName,isDraft,labels
ISSUE=$(gh pr view $ARGUMENTS --json body -q .body | grep -oiE 'closes #[0-9]+' | grep -oE '[0-9]+' | head -1)
gh issue view $ISSUE --json title,body,labels,milestone
```

Read the PRD the issue refers to (`Refs docs/prd/<slug>.md`), the issue's **Done when**
list, and the PR body's changelog line and verification section. Stop and send back at once
if: no `Closes #N`, the issue is not in the PR's milestone, or the base branch is not
`@@INTEGRATION_BRANCH@@`.

## 2. Bring it up to date

You are in a worktree on the PR's branch.

```bash
git fetch origin
git rebase origin/@@INTEGRATION_BRANCH@@ || { git rebase --abort; echo CONFLICT; }
```

A conflict is a send-back with the conflicting files named; do not resolve it yourself.
After a clean rebase, `git push --force-with-lease` is **not** available (the branch guard
refuses force pushes, and it is right). If the rebase moved commits, push the result as a
plain `git push`; if that is refused because history diverged, send it back with
"rebase onto @@INTEGRATION_BRANCH@@ and push".

## 3. Verify, do not trust

Run `@@VERIFY_COMMAND@@` (it may be a slash command of this repo; run it) and the repo's
test command. Red is a send-back with the failing output, whatever the PR body claims.

Then the acceptance criteria. For each **Done when** box: find the code or test that makes
it true, or the command that proves it, and run it. A criterion you cannot verify is a
finding, not a pass. A bug-fix PR needs the failing-first evidence in its body; missing
evidence is a finding.

Read the diff adversarially:

```bash
gh pr diff $ARGUMENTS
```

- scope: files outside what the issue and PRD imply → finding
- disabled or weakened tests, skipped checks, `# noqa`-style silencing → finding
- secrets, `.env` changes, new network calls not in the PRD → finding
- a `Changelog line` missing or saying nothing to a user (and no `no-changelog`) → finding
- type label missing on the PR while the issue has one → fix it yourself with
  `gh pr edit --add-label`; it is metadata, not code

Checks: `gh pr checks $ARGUMENTS --watch --fail-fast`. Red checks are a send-back with the
job name. A check refused for billing (failed in seconds, no steps) is not red: note it in
the review and judge from your own run instead.

## 4. Decide

**Send back** (any finding):

```bash
gh pr review $ARGUMENTS --comment --body-file <findings>     # first line: **Changes requested.**
```

Findings are a numbered list, each one: what is wrong, where (file:line), and what "fixed"
looks like. No style remarks unless the repo's CLAUDE.md makes them rules.

**Merge** (no finding, checks green or billing-refused with your own run green):

```bash
gh pr review $ARGUMENTS --comment --body-file <verified>     # first line: **Approved.**  then one line per Done-when box, what you ran
gh pr merge $ARGUMENTS --squash
```

Say in the approval what you ran. "LGTM" is not a review.
