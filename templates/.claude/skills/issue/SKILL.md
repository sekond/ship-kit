---
description: Take a GitHub issue to a merged PR — branch, plan gate, implement, verify, PR, merge on green
argument-hint: "[issue-number]"
allowed-tools:
  - Bash
  - Read
  - Edit
  - Write
  - Grep
  - Glob
  - Skill
---

# Work issue #$ARGUMENTS

Take issue #$ARGUMENTS to a merged pull request. The repo's rules are in `CLAUDE.md`; this
command is the sequence so you do not re-derive it each time.

## Preflight — stop if any fails

1. `gh issue view $ARGUMENTS` — read it. Closed, or acceptance criteria you cannot check
   without guessing? Stop and ask.
2. Branch off the latest integration branch:
   `git fetch origin && git switch -c issue-$ARGUMENTS origin/@@INTEGRATION_BRANCH@@`
3. Never commit or push to @@PROTECTED_CODE@@. A hook enforces this; do not work around it.
@@IF issue_preflight@@
@@ISSUE_PREFLIGHT@@
@@ENDIF@@

## Plan gate — the first of the two human gates

Before writing code: audit the relevant code and docs, produce a plan, surface it for
approval. **Do not implement before the plan is approved.** Describing the plan while
already editing does not satisfy this gate.

Skip the gate only when the issue carries the `ready` label AND the change is a single file
of obvious mechanics. When in doubt, gate.

Set `in-progress` on the issue when you start; drop `needs-plan` once the plan is approved.

## Implement

The smallest increment that satisfies the issue. One working vertical slice over broad
scaffolding. If it needs changes outside its stated scope, say so and ask before widening
the diff — a PR that quietly grew is a PR nobody can review.

- Commits: `[#$ARGUMENTS] Brief summary in imperative mood`
- **A bug fix needs failing-first proof**: the test red against current code, green against
  the fix. Capture both outputs — they go in the PR body.
- Never disable a check, a hook, or a test to get a commit through.
@@IF issue_rules@@
@@ISSUE_RULES@@
@@ENDIF@@

## Verify before the PR

Run `@@VERIFY_COMMAND@@` and get a clean result. Do not open a PR on a failing gate — report
what failed and stop. Re-read your own diff adversarially first: what would make CI reject
this?

## Open the PR and merge it on green

```
LABELS=$(gh issue view $ARGUMENTS --json labels -q '
  [.labels[].name]
  | map(select(. as $l | ["bug","feature","chore","docs","security","breaking"] | index($l)))
  | join(",")')
@@IF draft_prs@@
gh pr create --base @@INTEGRATION_BRANCH@@ --head issue-$ARGUMENTS --draft --fill-first ${LABELS:+--label "$LABELS"}
gh pr ready issue-$ARGUMENTS
@@ELSE@@
gh pr create --base @@INTEGRATION_BRANCH@@ --head issue-$ARGUMENTS --fill-first ${LABELS:+--label "$LABELS"}
@@ENDIF@@
gh pr checks --watch --fail-fast
gh pr merge --squash
```
@@IF draft_prs@@

Open it as a draft, and mark it ready only once `@@VERIFY_COMMAND@@` is clean. A draft starts no
Tests or Issue link run, so a push while you are still iterating costs no Actions minutes
(Wattlas #532); `gh pr ready` is what starts the checks. Open the draft as early as
the first push if the work is worth seeing in progress — it changes nothing about when the
checks run.
@@ENDIF@@

The type label has to ride from the issue onto the PR. `--fill-first` copies the title and
body of the first commit and nothing else, so a PR opened without `--label` carries none at
all. `/ship` derives the version bump from the labels on merged PRs, so an unlabelled PR
makes feature work read as a patch and the release goes out under-bumped. `${LABELS:+...}`
omits the flag entirely when the issue has no type label, because `--label ""` is an error.

Auto-merge (`gh pr merge --auto`) is not available here: this is a private repo on a
personal account, and GitHub offers auto-merge on private repos only on a paid plan. The
merge is a deliberate act after the checks are green — `gh pr checks --watch` blocks until
they settle.

The PR body follows the template: `Closes #$ARGUMENTS`, the changelog line, the verification
evidence, the deploy impact. `Closes #N` is checked by CI (`issue-link.yml`), not merely
expected — a PR without it does not go green. Nothing blocks a merge over a red check on
this plan (branch protection is also paid on private repos), so do not merge one. The
changelog line is not optional — `/ship` reads it, and a PR without one either gets a line
or the `no-changelog` label.

If CI fails, fix the cause and push; a red PR is work now, not a status report.

@@IF promotes@@
Promotion beyond `@@INTEGRATION_BRANCH@@` is not yours to do here: @@PROMOTION_PATH@@ is
sequential and belongs to `/ship`, and the `main` merge needs explicit approval.
@@ENDIF@@

## Halt and escalate

Authentication failures, security warnings, production deployment errors, unresolvable
conflicts. Everything else: retry up to three times with the error logged, then report.
