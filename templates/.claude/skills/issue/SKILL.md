---
description: Take a GitHub issue to a merged PR — branch, plan gate, implement, verify, PR, merge on green. With --orchestrated (set by the build loop) there is no human gate and no merge — the PR is handed to the reviewer
argument-hint: "[issue-number] [--orchestrated]"
allowed-tools:
  - Bash
  - Read
  - Edit
  - Write
  - Grep
  - Glob
  - Skill
---

# Work issue $ARGUMENTS

Take the issue to a merged pull request. The repo's rules are in `CLAUDE.md`; this command
is the sequence so you do not re-derive it each time. The issue number is the first word of
`$ARGUMENTS`; below, `N` stands for it.

## Orchestrated mode

If `$ARGUMENTS` contains `--orchestrated`, you are a worker started by the build loop
(`scripts/build_serial.py`) inside an autonomous build. Nobody is reading this session. These things change:

- **Standing rules.** When the prompt carries the repository's standing rules (the owner's
  answers that apply beyond one issue, from `docs/agents/build-rules.md` on
  `@@INTEGRATION_BRANCH@@`), they bind this work like the PRD; a PR that breaks one is sent back.
  Never edit that file: a PR that changes it parks.
- **No human gate.** Write the plan as a comment on the issue (`gh issue comment N`) and
  continue at once. The PRD the issue refers to (`Refs docs/prd/<slug>.md`) is the spec;
  read it before planning.
@@IF verify_affected@@
- **Affected tests, not the whole suite.** In your loop, after each change, run only the tests
  that cover what you changed, in the foreground:
  `@@VERIFY_AFFECTED@@ $( (git diff --name-only --diff-filter=d $(git merge-base origin/@@INTEGRATION_BRANCH@@ HEAD); git ls-files --others --exclude-standard) | sort -u)`
  (committed, uncommitted and new files; with no paths it runs nothing). CI runs the
  full suite on every push, so do not run it
  here, and never in the background. A red CI run comes back to you with its output.
@@ENDIF@@
@@IF generated_check@@
- **Generated files.** Before you mark the PR ready, run `@@GENERATED_CHECK@@` (the check CI runs
  for stale generated files) and commit what it rebuilds, then run it again until it passes. A
  merge conflict in a generated file is resolved by running it again on the merged tree, never by
  editing the file by hand.
@@ENDIF@@
- **Stop only what you started.** Never kill processes by name or pattern (`pkill -f`,
  `killall`): other workers run tests on this machine. Stop a process by the PID you started.
@@IF verify_affected@@
- **No merge.** Open the PR as a draft, mark it ready when the affected tests pass@@GENERATED_READY@@,
  and stop. A reviewer session approves it or sends it back; its findings arrive as a new
  worker prompt, not here.
@@ELSE@@
- **No merge.** Open the PR as a draft, mark it ready when `@@VERIFY_COMMAND@@` is clean@@GENERATED_READY@@,
  and stop. A reviewer session approves it or sends it back; its findings arrive as a new
  worker prompt, not here.
@@ENDIF@@
- **No questions.** If the issue or the PRD leaves a decision you cannot make without
  guessing, do not guess and do not ask: post one comment starting with `[question]` that
  states the decision needed and your recommended answer, run
  `gh issue edit N --add-label blocked --remove-label in-progress`, commit what you have and
  push the branch (`git push -u origin issue-N`; an unpushed branch is discarded), and end
  the session. Do not count on an answer during the build: the build's advisor may answer once;
  otherwise the issue, and every issue blocked by it, waits until the owner answers on it and
  starts the build again. The same goes when
  you stop for something this session cannot do (a key it does not have, a check it cannot
  run): never set `blocked` without that `[question]` comment saying what is missing and what
  you recommend; the owner reads it when the issue parks. An `[answer]` comment on the issue is
  the build advisor's decision on your question when the owner, a member or a collaborator posted it (a later comment
  by the owner overrides it): follow it, name it in the PR body, and do not
  ask the same thing again.

- **Leave no scratch.** Before you end the session, on every path (the ready PR, a `[question]`), remove
  the scratch you made with `rm -r <dir>` or `rm -f <file>` in a command of its own, never `rm -rf`, which
  the owner's settings deny, so the scratch would stay.

- **Branch from and target `@@INTEGRATION_BRANCH@@`, always.** Never base the branch or the PR on
  another issue's branch, even when you need its content: a stacked PR cannot merge before the
  other, and nothing tells the loop about the order. Post a `[question]` instead, as above,
  naming that PR and recommending a `Blocked by:` line on this issue: the loop orders work
  only by that line, so the issue waits until someone adds it.

- **Behind `@@INTEGRATION_BRANCH@@`?** Normal, not a problem. If you need what is there, or
  the reviewer reports a conflict: `git fetch origin && git merge --no-edit
  origin/@@INTEGRATION_BRANCH@@`, resolve, push. Never rebase a pushed branch — it needs a
  force push, the branch guard refuses it, and a `[question]` asking for an exception is not
  the way out; the loop squash-merges a branch that is behind without any help.

Everything below applies unchanged except where it says "ask": in orchestrated mode, "ask"
means the `[question]` procedure above.
@@IF verify_affected@@
And the verify gate: in orchestrated mode it is the affected tests above (and the generated check,
where there is one), not `@@VERIFY_COMMAND@@`; CI runs that on every push.
@@ENDIF@@

## Preflight — stop if any fails

1. `gh issue view N --comments` — read it, comments included. Closed, or acceptance criteria you cannot check
   without guessing? Stop and ask.
2. Branch off the latest integration branch:
   `git fetch origin && git switch -c issue-N origin/@@INTEGRATION_BRANCH@@`
   (in orchestrated mode you are already in a worktree on `issue-N`; skip this)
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
the diff — a PR that quietly grew is a PR nobody can review. A fix a review's findings ask for is in scope.

- Commits: `[#N] Brief summary in imperative mood`
- **A bug fix needs failing-first proof**: the test red against current code, green against
  the fix. Capture both outputs — they go in the PR body.
- Never disable a check, a hook, or a test to get a commit through.
@@IF issue_rules@@
@@ISSUE_RULES@@
@@ENDIF@@

## Text a person will read (`build.humanize`: @@BUILD_HUMANIZE@@)

When it is `on`: before the verify gate, run the humanizer skill (`humanizer:humanizer`, on the claude.ai account) over the user-facing
text you added or changed, and only that: UI strings, labels,
empty states, error and confirmation messages, `README*`, `docs/` (not `docs/prd/` or
`docs/adr/`), and the PR's changelog line. Keep every fact, number, name and claim it
might touch; commit what it changes with your work. The repository's own voice (`PRODUCT.md`, `DESIGN.md`, `VOICE.md`, a voice section in
`CLAUDE.md` or the PRD) wins where they disagree. If the skill is not available in this
session, say `humanizer: not available` in the PR's verification section instead.

## How it looks (`build.design`: @@BUILD_DESIGN@@)

When it is `on` and your diff touches the UI paths (@@BUILD_UI_PATHS@@): read `PRODUCT.md` and
`DESIGN.md` before you build the screen, and follow them. The impeccable hooks run on your UI
edits; fix what they report rather than working around it. When your issue builds the first
screens and there is no `DESIGN.md` yet, run `/impeccable document` at the end and commit it.
Nobody is there to answer its questions in a build: take style, mood and reference answers
from `PRODUCT.md` and the PRD, and say in the PR which ones you inferred.

## Verify before the PR

@@IF generated_check@@
Run `@@GENERATED_CHECK@@` first and commit what it rebuilds: CI fails a PR whose generated files
are stale.
@@ENDIF@@
@@IF verify_affected@@
In orchestrated mode, run the affected tests (see above) instead of the line below.
@@ENDIF@@
Run `@@VERIFY_COMMAND@@` and get a clean result. Do not open a PR on a failing gate — report
what failed and stop. Re-read your own diff adversarially first: what would make CI reject
this?

## Open the PR and merge it on green

```
cp .github/pull_request_template.md "$(git rev-parse --git-dir)/pr-body.md" && echo "$(git rev-parse --git-dir)/pr-body.md"
```

Fill that file in place (it sits in git's own directory, so it is never committed): replace each
section's comment with its content and keep the headings. Then open the PR in one command, with
the labels and title computed in it:

```
LABELS=$(gh issue view N --json labels -q '
  [.labels[].name]
  | map(select(. as $l | ["bug","feature","chore","docs","security","breaking","no-changelog"] | index($l)))
  | join(",")')
TITLE=$(git log --reverse --format=%s origin/@@INTEGRATION_BRANCH@@..HEAD | head -1)
@@IF draft_prs@@
gh pr create --base @@INTEGRATION_BRANCH@@ --head issue-N --draft --title "$TITLE" --body-file "$(git rev-parse --git-dir)/pr-body.md" ${LABELS:+--label "$LABELS"} && rm "$(git rev-parse --git-dir)/pr-body.md"
gh pr ready issue-N
@@ELSE@@
gh pr create --base @@INTEGRATION_BRANCH@@ --head issue-N --title "$TITLE" --body-file "$(git rev-parse --git-dir)/pr-body.md" ${LABELS:+--label "$LABELS"} && rm "$(git rev-parse --git-dir)/pr-body.md"
@@ENDIF@@
gh pr checks --watch --fail-fast
gh pr merge --squash            # not in orchestrated mode: stop after the PR is ready
```

**Orchestrated mode ends here**: once the PR is ready (not draft) and the verify gate was
clean, write one closing comment on the PR with what you ran, and end the session. Do not
watch the checks and do not merge — the reviewer and the loop do that. Say that work is done, or a
review round addressed, only after `git push` succeeded, and name the pushed commit
(`git rev-parse --short HEAD`).
@@IF draft_prs@@

Open it as a draft, and mark it ready only once the verify gate is clean. A draft starts no
Tests or Issue link run, so a push while you are still iterating costs no Actions minutes
(Wattlas #532); `gh pr ready` is what starts the checks. Open the draft as early as
the first push if the work is worth seeing in progress — it changes nothing about when the
checks run.
@@ENDIF@@

The type label has to ride from the issue onto the PR. `gh pr create` copies no labels, so a PR
opened without `--label` carries none at all. `/ship` derives the version bump from the labels on merged PRs, so an unlabelled PR
makes feature work read as a patch and the release goes out under-bumped. `${LABELS:+...}`
omits the flag entirely when the issue has no type label, because `--label ""` is an error.

Auto-merge (`gh pr merge --auto`) is not available here: this is a private repo on a
personal account, and GitHub offers auto-merge on private repos only on a paid plan. The
merge is a deliberate act after the checks are green — `gh pr checks --watch` blocks until
they settle.

The PR body is the template, filled in place as above: `Closes #N`, `## Changelog line` (one
sentence; for work with no user-visible effect write `none` and add the label with
`gh issue edit N --add-label no-changelog` before opening, so it rides onto the PR), the
verification evidence, the deploy impact. `Closes #N` and the changelog line are checked by CI (`issue-link.yml`), not merely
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
