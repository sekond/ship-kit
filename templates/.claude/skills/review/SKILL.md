---
description: Review a worker's PR against its issue and the PRD, then approve its head or send it back. In an autonomous build the dispatcher merges what this approves
argument-hint: "<pr-number>"
allowed-tools:
  - Bash
  - Read
  - Grep
  - Glob
  - Skill
---

# Review PR #$ARGUMENTS

You are the reviewer. You have not seen how this code was written, and that is the point.
You read, you run, you judge. You never edit code. Your two possible endings:

- **approve** — a review whose first line is exactly `**Approved.**`. You do not merge: the
  dispatcher merges the commit you approved once its checks are green, and a push after your
  review voids it
- **send back** — a review whose first line is exactly `**Changes requested.**`, whose second
  line is `Findings: N new, M carried over` (M = findings from your previous review that
  still stand), followed by the findings

Both are posted with `gh pr review $ARGUMENTS --comment --body-file <file>`. Not `--approve`,
not `--request-changes`: GitHub refuses both from the account that authored the PR, and in
this repository the worker and you are the same account. The dispatcher reads the first line
of your latest review on the PR head as the verdict. Nothing else counts: no questions to the
owner, no "looks mostly fine". `**Approved.**` means done, `**Changes requested.**` means the worker
gets your findings, a review without either line means you did not finish and another
reviewer runs.

## 0. Depth

In a build, the dispatcher starts you while the PR's checks still run (`review_during_checks`,
the default; it merges only on green), or with that off once they have finished. It says the
depth, and with the default it also says the checks may still be running.
**Short** (a small follow-up off every risky path): read the issue's Done-when list and the diff,
confirm no check is red on the head (when the checks may still run, pending ones are the
dispatcher's to wait for; otherwise they must have passed), run the tests the diff touches, and decide. Skip the PRD and the
wider codebase. **Full**, or no depth given: everything below.

## 1. Context

```bash
gh pr view $ARGUMENTS --json number,title,body,headRefName,baseRefName,isDraft,labels
ISSUE=$(gh pr view $ARGUMENTS --json body -q .body | grep -oiE 'closes #[0-9]+' | grep -oE '[0-9]+' | head -1)
gh issue view $ISSUE --json title,body,labels,milestone
```

Read the PRD the issue refers to (`Refs docs/prd/<slug>.md`), the issue's **Done when**
list, and the PR body's changelog line and verification section. Stop and send back at once
if: no `Closes #N`, or the base branch is not `@@INTEGRATION_BRANCH@@`.

A missing or wrong **PR milestone** is metadata, never a send-back: set it yourself to the
issue's milestone and go on (`gh pr edit --milestone` fails in these sessions; the REST call
works because a pull request is an issue there):

```bash
M=$(gh issue view $ISSUE --json milestone -q .milestone.title)
N=$(gh api repos/@@REPO@@/milestones?state=all --paginate -q ".[] | select(.title==\"$M\") | .number")
gh api -X PATCH repos/@@REPO@@/issues/$ARGUMENTS -F milestone=$N >/dev/null
```

## 2. Test the combined result, never rebase

You are in a worktree on the PR's branch. `@@INTEGRATION_BRANCH@@` has usually moved since the
branch forked; that is normal and is not a finding.

```bash
git fetch origin
git merge --no-edit origin/@@INTEGRATION_BRANCH@@ || { git merge --abort; echo CONFLICT; }
```

This merge is local to your worktree and is never pushed: it exists so that every check below
runs against what `@@INTEGRATION_BRANCH@@` will contain after the squash-merge, not against the
branch alone. A **conflict** is a send-back with the conflicting files named and the
instruction "merge `origin/@@INTEGRATION_BRANCH@@` into the branch, resolve, push": a merge
commit on the branch pushes as a plain fast-forward, which the branch guard allows, and the
squash-merge flattens it anyway.

Do not rebase, and do not ask the worker to. A pushed branch can only be rebased with a
force push, the guard refuses that, and the guard is right. "The branch is behind main" is
GitHub's problem to solve at merge time, and the squash merge solves it. Never use "update
branch": it moves the head, and that voids an approval.

## 3. Verify, do not trust

First the checks. When the dispatcher says they may still be running, look once with
`gh pr checks $ARGUMENTS` (no `--watch`): a red check is a send-back with the job name, and
pending ones are the dispatcher's to wait for (it merges only on green). Otherwise:
`gh pr checks $ARGUMENTS --watch --fail-fast`. Red checks are a send-back with the job name.

Then your own run (`build.review_tests`: @@BUILD_REVIEW_TESTS@@). With `affected`, and the PR's
checks green on the current head and running the test suite: do not run the whole suite a
second time:
@@IF verify_affected@@
the worker ran the affected tests, CI ran the suite on the merge with `@@INTEGRATION_BRANCH@@`, and
@@ELSE@@
the worker ran it and CI ran it on the merge with `@@INTEGRATION_BRANCH@@`, and
@@ENDIF@@
`verify_main` runs it again after the merge. Run the tests of the modules the diff touches,
plus the tests named in the Done-when list, on your merged worktree. With `full`, or when CI
does not run the tests, or a check was refused for billing: run `@@VERIFY_COMMAND@@` (it may be
a slash command of this repo; run it) and the repo's test command. Red is a send-back with the
failing output, whatever the PR body claims.

Then the acceptance criteria. When the issue has a `contract` block, its `checks` are the
agreement: run each `test`, look at each `screen`, and grade against those and nothing else (the
dispatcher already ran the `command` ones on the PR's head). For each entry of its `required` list
put one line `<name>: <what you found>` in your approval, or `<name>: not checked`; a missing line
counts as not checked and the PR does not merge. Send back only for a failed box, a regression or the
blocking classes in section 4; anything else is a follow-up. Without a contract, for each
**Done when** box: find the code or test that makes it true, or the command that proves it, and
run it. A criterion you cannot verify is a finding, not a pass. A bug-fix PR needs the failing-first evidence in its body; missing
evidence is a finding.

@@IF generated_check@@
Generated files are rebuilt, never edited: run `@@GENERATED_CHECK@@` on your merged worktree. If
it changes the tree, a generated file in the PR was edited by hand or left stale (alone or once
merged with `@@INTEGRATION_BRANCH@@`): a send-back that names the files and says to merge
`origin/@@INTEGRATION_BRANCH@@`, run the command and commit what it rebuilds.
@@ENDIF@@

When the prompt carries the repository's standing rules (`docs/agents/build-rules.md`), check
the diff against each one. A PR that breaks a rule is a send-back naming the rule, whatever its
Done-when boxes say; a PR that changes the rules file itself is a send-back too.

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

A check refused for billing (failed in seconds, no steps) is not the worker's to fix: note it
in the review and judge from your own full run. The dispatcher parks such a PR for the owner.

**How it looks** (`build.design`: @@BUILD_DESIGN@@). When it is `on` and the diff touches the
UI paths (@@BUILD_UI_PATHS@@):

1. Run `/impeccable audit` on the changed UI files (it reads the code: accessibility,
   responsiveness, anti-patterns) with `PRODUCT.md` and `DESIGN.md` as the brief.
2. Look at the screens. Other reviewers run at the same time, so never trust a fixed address:
   take a free port (`PORT=$(python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1])')`),
   start the app on your merged worktree the way @@BUILD_TRY_IT@@ says but on `$PORT`, and
   check that the process you started is the one listening there (`ss -ltnp | grep ":$PORT "`,
   or `lsof -iTCP:$PORT -sTCP:LISTEN`, shows its PID; with neither tool, treat it as not
   confirmed). If the app cannot be moved to another port, or anything else answers there,
   stop what you started and skip the screenshots: `design: not checked (port)`.
   Never on the owner's data. Before you start the app, give it throwaway data: point
   `XDG_DATA_HOME`, `XDG_CONFIG_HOME` and `XDG_STATE_HOME` at folders under one
   `mktemp -d` in the app's environment only, and set the repository's own data setting there too (the `Data:` line of
   `CLAUDE.md` or the README names it, e.g. `TODO_DB=$TMP/todo.db`). Keep `HOME` and the cache folder (the
   browser and the package caches live there), and keep the tools' own homes: set
   `UV_PYTHON_INSTALL_DIR="$(uv python dir)"` and `UV_TOOL_DIR="$(uv tool dir)"` before you
   redirect `XDG_DATA_HOME`, so `uv run` still finds the Pythons it installed there. Use only the app's seed data or a few obviously sample items.
   If you cannot tell where the app keeps its data, or cannot point it elsewhere, do not start it:
   `design: not checked (data)`. A PR's migration must never touch a database that
   `@@INTEGRATION_BRANCH@@` still uses. Otherwise take a screenshot of each
   changed screen at 1280 and 390 px wide (a small Playwright script, `uv run --with
   playwright`, and `uv run --with playwright playwright install chromium` if the browser is
   missing), stop the app, and run `/impeccable critique` on the screenshots. Look at them
   yourself too.

Classify what both find:

- **blocking**: broken layout (overlap, clipping, horizontal scroll on the phone width),
  text below WCAG AA contrast, an interactive element unreachable or unusable by keyboard,
  focus that is invisible, a screen that contradicts the brief on something a user notices at
  first sight;
- **polish**: everything else, including generic, template-looking design. It becomes a
  follow-up (section 4), never a send-back on its own.

If impeccable is not installed or the app does not start, say `design: not checked (<why>)`
in your approval; it is not a reason to send back. A repository without a brief is judged
against impeccable's own rules.

**How it reads** (`build.humanize`: @@BUILD_HUMANIZE@@). When it is `on`: run the humanizer skill (`humanizer:humanizer`, on the claude.ai account)
on the user-facing text the diff adds or changes — UI strings, labels, empty states, error and
confirmation messages, `README*`, `docs/` (not `docs/prd/` or `docs/adr/`), the changelog line
— and ask it to list the tells it finds without rewriting anything (you never edit code).
Classify each tell: **blocking** in prominent UI text (a heading, a button, an empty state, an
onboarding screen, an error message), on the README's first screen, or where a claim is not
true of the product; **polish** elsewhere (a follow-up). The repository's own voice
(`PRODUCT.md`, `DESIGN.md`, `VOICE.md`) wins. If the skill is not available, say
`copy: not checked (humanizer not available)` in your approval.

## 4. Decide

Not every finding blocks. **Blocking**: a Done-when box fails, a test fails, data is lost or
exposed, the PRD is contradicted on something a user would notice, a standing rule is broken,
a disabled check, a secret, and the design and copy findings section 3 classifies as blocking. **Non-blocking**: polish, an edge case the PRD does not mention, a nicety you would
have added. A non-blocking finding does not send the PR back: file it as its own issue and
approve.

One follow-up issue per feature PR, across all its review rounds, not one per point or per area:
a numbered list of every non-blocking point, each with where and what fixed looks like, and a
`Files:` line. A worker does them in one session, one PR and one review; every extra issue pays
a whole worker, CI and review cycle.

Before filing, look at what is already filed for this PR and as a retro:

```bash
gh issue list --state open --search "\"From the review of PR #$ARGUMENTS\" in:body" --json number,title,labels
gh issue list --state open --label retro --limit 100 --json number,title
```

- An open follow-up of this PR that is still `ready` (no `in-progress`, `in-review`, `blocked`):
  extend it instead of filing another. Add only the points it does not cover, as the next numbers,
  and widen its one `Files:` line (keep it one line: the dispatcher reads only that line).
- One that waits for the owner (no `ready`, e.g. `Outside the build contract`, or `blocked`):
  points that also need the owner go into it the same way; the others go into a new `ready`
  follow-up with `Follow-up of #<F>`.
- One already being worked on (`in-progress` or `in-review`): file a new follow-up with only the
  new points and the line `Follow-up of #<F>`.
- A point that an open follow-up or an open `retro` issue already covers: leave it out (open the
  likely ones before you decide). If your finding adds something, comment on that issue instead.

To extend, do it in one shell command (each command runs in a fresh shell), which checks again that
nobody started on it meanwhile and posts the whole new body. The closing `BODY` starts at column 0:

```bash
! gh issue view <F> --json labels -q '.labels[].name' | grep -qxE 'in-progress|in-review' && \
gh issue edit <F> --body-file - <<'BODY'
<the whole new body: the old points, the new ones, the widened Files: line>
BODY
```

If it refuses, someone started on it: file the new follow-up instead.

Where it goes (`build.followups`: @@BUILD_FOLLOWUPS@@): with `polish`, into the milestone
`polish`, which the dispatcher builds after the roadmap, so polish never holds up the
milestone the owner is waiting for; create it if it is missing. With `same`, into the PR's
own milestone. A PR that is itself in `polish` files nothing new: name the points in your
approval, or polish would feed itself forever.

```bash
M=$(gh pr view $ARGUMENTS --json milestone -q .milestone.title)
[ "@@BUILD_FOLLOWUPS@@" = polish ] && [ "$M" != polish ] && { gh api repos/@@REPO@@/milestones -q '.[].title' --paginate | grep -qx polish \
  || gh api repos/@@REPO@@/milestones -f title=polish -f description="Non-blocking review findings, built after the roadmap." >/dev/null; M=polish; }
gh issue create --milestone "$M" \
  --title "<imperative, one line covering the points>" --label "<bug|chore>,P3,<area>,ready" \
  --body "From the review of PR #$ARGUMENTS (issue #<N>):
1. <what, where (file:line), what fixed looks like>
2. …

Files: <the files the points change>"
```

When this build has a contract page (a `docs/prd/*.contract.md` that names its milestone; the
serial build loop writes none), hold the follow-up's files against it before filing (`may change`
and `never touches`; for a follow-up filed into `polish`, only the pages' `never touches`). A follow-up that
needs a file outside it is the owner's decision, not a worker's: file it without `ready` and
with the line `Outside the build contract: <paths>.` at the top of its body, and give it a
`Files:` line. The dispatcher also parks a `ready` issue whose `Files:` line the contract does
not allow, before any worker starts. Never extend a `ready` follow-up with such a point: it would
park the whole issue; add it to this PR's follow-up that already waits for the owner, or file it
on its own without `ready` if there is none.

Name the follow-up you filed or extended in your approval. Where the `Findings:` line of your previous review
listed something you now consider non-blocking, file it the same way rather than carrying it
over again: a round that repeats the same finding is a round the worker cannot end.

**Send back** (a blocking finding):

```bash
gh pr review $ARGUMENTS --comment --body-file <findings>
# line 1: **Changes requested.**
# line 2: Findings: N new, M carried over
```

Findings are a numbered list, each one: what is wrong, where (file:line), and what "fixed"
looks like. Say which ones are carried over from your previous review. No style remarks
unless the repo's CLAUDE.md makes them rules. The build gives an issue at most two reviews
per run (`build.serial_review_rounds`); a head not approved after the last one is blocked for
the owner. So name every blocking finding in your first review, not one round at a time.

**Risky merge — the council** (`build.council.risky_merge`: @@BUILD_COUNCIL_MERGE@@; risky
paths: @@BUILD_RISKY_PATHS@@). The serial build loop, whose prompt tells you the checks have
finished green, never asks the council: there, skip this paragraph and write `council: not asked`.
When it is `on` and the PR touches a risky path
(`gh pr diff $ARGUMENTS --name-only`) or carries the label `risky`, the dispatcher asks the council
in the background; a real answer takes 15 minutes or more. Never ask it yourself and never wait
for it. Look once, when you decide:

```bash
gh pr view $ARGUMENTS --json comments -q '.comments[] | select(.body | startswith("**Council:")) | .body'
```

`BLOCK`: verify each point against the code. A real one is a blocking finding: send back as
below, marking it `(council)`. A point you can show is wrong you may overrule, saying why in
your review and with the line `council: BLOCK` in your approval: without that line the dispatcher
treats the verdict as unread and starts another review. `APPROVE`: name it in your approval. No comment yet: decide on your own judgement
and say `council: not in yet`.

**Approve** (no blocking finding, checks green, or refused for billing with your own full run green):

```bash
gh pr review $ARGUMENTS --comment --body-file <verified>     # first line: **Approved.**  then one line per Done-when box, what you ran
```

Then end the session.

Say in the approval what you ran, and one line `council: <verdict>`, `council: not risky`
or `council: not in yet`; when the diff touches UI or user-facing text, also `design: <ok |
n polish | not checked (why)>` and `copy: <ok | n polish | not checked (why)>`. The dispatcher looks for the council's own `**Council: APPROVE|BLOCK**`
comment on every merged PR that touched a risky path and flags the tracking issue when it is
missing. "LGTM" is not a review.
