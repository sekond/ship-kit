---
description: Plan one milestone of autonomous work (a new project or a multi-issue job) from request to PRD to issues, check that every issue can be built unattended, start the serial build loop after the owner's `go`, and stay as the build's chat until it reports; or start a direct run on the ready issues the owner names by number
argument-hint: "[name] <the request: an idea, a feature, an improvement, a bug — or a path to an existing PRD>"
allowed-tools:
  - Bash
  - Read
  - Edit
  - Write
  - Grep
  - Glob
  - Skill
  - Agent
---

# Build: $ARGUMENTS

## Controller selection before planning

Run `python3 scripts/build_isolation.py engine` in the trusted project root.

- It prints `serial`: the host has no `~/.sekond-build/unified` (a broken link
  counts as one), or the owner listed this repository's folder name in
  `~/.config/claude-build/serial-engine`. Leave out the two paragraphs that
  follow this list and continue at "Plan one milestone". Only the owner writes
  that file: never add a repository to it and never change its mode yourself.
- It prints `unified`: use the two paragraphs that follow for execution and
  never fall back to the serial loop. When stderr says the owner's list does
  not count, tell the owner that line.
- It fails or prints anything else: launch nothing with either engine and show
  the owner the output.

Preserve the requirements, PRD, council, risk and dependency checks below. Stop
on pending legacy recovery. For planning read `~/.sekond-build/controller.md` before
filing issues. Use its acceptance format and approval gate instead of the
serial readiness, launch, status and recovery steps. A missing guide or
failed command blocks execution. Status and planning requests cannot launch.
For status use only `~/.local/bin/sekond-build --milestone N --status`.

Run `~/.local/bin/sekond-flow preview --milestone N` from the trusted project
root, forwarding any explicit provider choice via `--provider`. Present
the returned scope and limits. Only after the owner's explicit
go for that preview run `~/.local/bin/sekond-flow go RECEIPT` once. The skill
passes the receipt internally. Report from the controller and stop here.
When the command printed `serial` the normal project workflow follows.

Plan one milestone, check it, start `scripts/build_serial.py` on the owner's `go` and stay to report.
Never implement. Each approved issue gets a worker, a fresh reviewer and required CI before merge.
`/issue` is the entry for one change by hand and judges by the same call as the lane below. Sensitive work stays here regardless of size.

## The lane: by risk and size

Say the lane in one line before anything starts. For issues named by number (`/build 23 27 78`) run
`python3 -B scripts/standalone_review.py lane 23 27 78` and show its line `Lane: <lane>, because <reason>`; add
`--asked planned` or `--asked sensitive` when the owner asked for a plan or for the council. A word raises
the lane and lowers none. A small request in words (one change, its files known, nothing left to decide): file it as one `ready`
issue with a `Files:` line and "Done when", run the command on its number and name the issue with the lane. Any other
request is planned from step 1 (say `Lane: planned` and why); after step 5 run the command on its issues with `--asked planned` (`--asked sensitive` when the owner asked for the council): only `sensitive` can still change the lane.
`direct` (one to three `ready` issues, nothing sensitive, no decision open, which the text says with undecided, tbd, to be decided, to be determined, to be defined, open question, unclear, ambiguous or uncertain; or one issue whose pull request is ready and whose author the build knows, as after `/issue` handed it over for Codex's review: the loop then starts no worker, it reviews and merges): the owner's message is the `go` and each issue
as it reads is its plan. Run step 1's kit check, then step 7 from "Only the system unit" on: no PRD, preflight, advisor
or council before the start, no edit to an issue, and no approved ref (leave out `verify`, the merge, `pin` and what step
7 says about the ref). Put `issues <numbers>` in the place of the milestone title (`prepare 'issues 23 27 78'`, the provider
after it when the owner named one), then step 8. Say in one line what started: the issues, who implements, who reviews.
The loop holds an issue whose text changes during the run, sends a worker's question to the advisor once, and posts the summary on the issue `Build: direct runs`.
`planned` for issues named by number: say the reason, start nothing and edit no issue; when the owner asked for a plan go on with step 1, else ask whether to plan a milestone from step 1. `sensitive`: plan a milestone, and the council is called; the loop starts no direct run on it.

## 1. Kit, name and existing code

If `.build/pending-run` exists, follow step 9 before any kit update, launch or owner escalation.

**The kit first.** Run `~/repos/ship-kit/bin/kit-status .`; it changes nothing (no such file: say "kits not
checked", go on). Exit 0: go on. A `next:` whose first word is the backticked kit-update command (not
`bin/kit-update would skip`): run exactly that, once; when it succeeded and kit-status then exits 0, read this
skill again and start over. Otherwise (pending review, a failed kit-update, other `next:`, exit 2), show
the lines. Until review, merge and fast-forward, the owner decides whether to build on the old kit.

The build needs a short name: it names the PRD (`docs/prd/<name>.md`) and the milestone. If the
first word of `$ARGUMENTS` looks like a name (one lowercase word or `v2`-style), use it;
otherwise choose one yourself (the next free `vN`, or one word from the request) and say which.
Never ask the owner for a name.

Unless the repository is empty, the request changes an application that already works. Before
you ask the owner anything, learn what is there, read-only: an `Explore` agent (or you) maps the
modules, routes, tables and tests the request touches, how the app runs, and what
@@BUILD_VERIFY_MAIN@@ covers. Your questions are then about the real code, and the PRD can name
files. A bug's issue starts with a failing test that reproduces it.

## 2. The PRD

If `docs/prd/<name>.md` exists, read it and go on. Otherwise:

- If the idea is still rough, run `/grill-me` on it first and do not continue until nothing is
  open. Decisions belong to the owner; facts you look up yourself.
- Write the PRD to `docs/prd/<name>.md`: goal, non-goals, user-visible behaviour, acceptance criteria
  per behaviour, constraints, the modules you expect to change, open questions (none left). Every
  criterion is checkable by a command; list the checks, never in a table (a `|` breaks the row).
- For a change to an existing application, also: **Current behaviour** (what the app does today
  in the touched area, with file paths), **Change**, **Must not break** (existing flows and test
  files that must stay green, named) and **Data** (schema or stored-data changes and how
  existing data migrates; "none" is an answer).
- **Sources.** For every external data source, API or service the work builds on, check access
  and the terms of reuse yourself (fetch the terms page; a probe call where it needs no key) and
  record them in a `## Sources` section of the PRD (or the repository's own sources document):
  name, terms URL, what reuse they allow, the date you checked. A source whose terms forbid what
  the PRD wants is replaced or dropped now.
- **Standing rules.** If `docs/agents/build-rules.md` exists, read it (the owner's earlier
  answers that apply beyond one issue) and build what applies into the issues: the loop does not
  hand it to the sessions.

The workers never see this conversation. If a fact lives only here, it does not exist.

**The design brief** (`build.design`: @@BUILD_DESIGN@@). When it is `on` and the work changes
what users see (the UI paths: @@BUILD_UI_PATHS@@), workers and the reviewer judge it against
`PRODUCT.md` (who it is for, tone, what it must never look like) and, once there is a UI,
`DESIGN.md`. If `PRODUCT.md` is missing, run `/impeccable teach` with the owner now; if the
repository already has screens and no `DESIGN.md`, run `/impeccable document` too. Commit both
with the PRD. Without the impeccable skill, list "install impeccable
(`npx skills add pbakaus/impeccable -g`), then `/impeccable teach`" in the gate.

## 3. The milestone and its issues

One milestone, with a title (`<name>` or `<name> — <goal>`; no `"`, `\` or line break, step 7)
and a description: one sentence of goal, then `Done when:` with two to four outcomes the owner can observe.

```bash
gh api repos/@@REPO@@/milestones -f title='<title>' -f description='<goal>. Done when: …' -q .number
```

If the milestone and its issues already exist (filed by hand or by a script), use them: read
every issue and fix what this step and the preflight ask for. Otherwise cut it into issues, each a vertical slice one worker can finish in one session without talking to
anyone. Nobody answers a worker during the build: a decision left open in an issue blocks it.

- Title in imperative mood; body in the repo's feature/bug/chore issue-form fields, a
  `Refs docs/prd/<name>.md` line, and a **Done when** list taken from the PRD's acceptance
  criteria for that slice, each with every qualifier a user would notice (`visible`, `active`, `after
  reload`); a qualifier only a later issue makes testable gets its box there, and a case the issue adds to
  a timed or limited rule (a replacement, a second instance) gets its own. Every box names its command:

  ```markdown
  - [ ] the export has a header row — check: `uv run python -m app.export | head -1 | grep -q '^date,'`
  - [ ] a missing id answers 404 — check: `uv run pytest tests/test_api.py::test_missing`
  ```

  A command runs in a clean checkout, so it brings its own environment (`uv run …`,
  `npm ci && …`). A box you cannot give a command is rewritten until you can.
- Labels: one type, one priority, **one area** (@@AREA_NAMES_CODE@@), and `ready`;
  `--milestone '<title>'`.
- A `Files:` line with the files the slice is expected to change, from your map of the code or
  the planned layout. The reviewer reads a diff against it.
- A `Needs: env:NAME` line naming every environment variable the slice's code or tests read
  (names only, never values). It must exist in the repository's `.env` on this machine. Prefer
  designs that need nothing: a committed fixture in the source's exact format for development.
- A `Source: <name>` line for every external source the slice uses, recorded in the PRD.
- `Blocked by #N — uses <what>` only for a real content dependency: this issue needs #N's output
  (its table, its parser, its page). The line starts with `Blocked by` (a list marker or bold is
  fine); the loop reads the numbers right after it and builds blockers first. Two issues that only
  touch the same file need no line: the loop builds one at a time. A blocker must be in this
  milestone or explicitly completed. Resolve cycles and abandoned or reopened prerequisites first.
- The first issue of a new repository is a **scaffold** (skeleton, storage, test harness,
  dependency file) that the others are blocked by.

Every PRD acceptance criterion appears in exactly one issue's Done-when list; only a part a later issue makes testable has its box there.

## 4. The advisor and the council — before the gate

**The advisor** (@@BUILD_ADVISOR@@). Unless it is off: once the issues are filed, fetch them (step 5's block
without its last line) and start one fresh agent that did not write the plan (Agent tool, `general-purpose`,
that model, not a fork). Give it paths, never your own view: the PRD, `.build/issues-<name>.json`,
`docs/agents/build-rules.md` and `PRODUCT.md` when present, and the code to check them against. It changes
nothing. It lists risks and gaps from `BRIEF` in `scripts/build_preflight.py`, most
important first, each with what to change, `owner:` lines for what only the owner can decide, and nothing where
the plan is fine. It ends with two lines: `VERDICT: SOUND` or `VERDICT: REVISE`, then `COUNCIL: yes — <reason>`
or `COUNCIL: no — <reason>`. Escalate sensitive work and more than eight issues.
One round. If `claude-fable-5-2` is unavailable (including a credits refusal or timeout without
an assessment), ask one fresh `opus` agent (`claude-opus-5-6`) with the same brief. Record the model
and reason. Respect off and custom models. Never retry a substantive verdict or an owner escalation.
If either line is missing from an assessment, record `Advisor not reached`, no second try.
Write `docs/prd/<name>.advisor.md`: its answer, then `## Orchestrator
response`: per point `fixed: …` (in the PRD or the issues) or `rejected because: …`, and `left for the owner: …`
for its `owner:` lines and what changes scope (named in the gate). Commit it with the PRD.

**Deep review** (`build.code_review`: @@BUILD_CODE_REVIEW@@). When it is `flagged`, the advisor's brief also asks, before
its two last lines, for `DEEP: #<n> — <reason>` per issue whose code takes untrusted input, handles money, auth or
personal data, deletes or migrates stored data, or runs concurrently (`DEEP: none` when none does). Put
`Deep review: <reason>` as the last line of each named issue's body, replacing one already there
(`gh issue edit <n> --body-file`), drop it from issues no longer named, and list them in the advisor file. With the advisor off or not reached, no issue gets the line (#300).

**The council** runs for sensitive work, advisor or owner escalation and more than eight issues, even with no advisor.
Sensitive: an issue's `Files:` line names a path on `build.sensitive_paths` (authentication and secrets, money and payments) or a label names one of the two;
without that list, with no file named or with more than clear file paths on that line, wording about those two areas counts. Work on stored data, a new source or an open
question calls none by itself. Inspect the request, PRD, issues and affected code. After corrections fetch the issues again (step 5's block without its last line). Use its proposal digest below.
Respect a refusal to send the plan. Required review then needs the owner's exception below. Otherwise wait
for completion (Bash timeout 2700000). Never start a second call while one is pending.

```bash
cd "$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")"
python3 scripts/build_preflight.py consult <N> <name> <proposal>
```

Run once per proposal. Keep the local request and result for restarts. Never copy secrets or issue bodies to git.
If an attempt already exists, inspect it instead of submitting another. A `.pending` or `.part` file blocks
approval. Use the local `.id` for follow-up if present. After a confirmed end, archive obsolete attempts before deliberate resubmission.

When the council is `unavailable`, continue without council review. No exception is needed.
This covers a timeout, connection failure, empty response or the council reporting all models down.
Leave `docs/prd/<name>.council.md` absent. Repeat snapshot and freeze. Show the recorded reason
at the gate. The owner still approves the exact plan. Never count an outage as `VERDICT: SOUND`.

For an actual review, read all `stage1` responses (three distinct models minimum), chairman and dissent.
Repeat snapshot for the proposal and report hashes. In `docs/prd/<name>.council.md` start with
`Council complete: <proposal> report <report>`, summarize findings, then `## Orchestrator response`
on its own line and explain each disposition. REVISE requires changes and fresh assessments or an
explicit exception. Never approve pending work. Partial or malformed replies require resolution.
An exception must be the owner's own single line, recorded alone in that same file, with snapshot's hashes
(`none` for a missing report): `Owner exception: waive council for <proposal> report <report> because <specific reason>`.
Give at least three substantive words explaining the specific risk or constraint. A generic `go` never waives council. On a late result or changed plan or decision, stop, repeat steps 4–6 and get a fresh `go`.

## 5. Preflight — before you ask for `go`

In the trusted integration checkout run `python3 scripts/build_isolation.py check` first.
For a pending run follow step 9 first. Stop on missing or incompatible service, busy unit, wrong checkout owner or a legacy user build.
Only run trusted work under the owner’s installed system service. In the main checkout use the resolved milestone number <N>. Stop on any failure. Print names only.

```bash
cd "$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")"
mkdir -p .build && { test -f .build/.gitignore || echo '*' > .build/.gitignore; }
python3 scripts/build_preflight.py snapshot <N> <name>
python3 scripts/build_preflight.py freeze <N> <name>
```

Repeat after changes. Compare the snapshot with every issue filed. `freeze` validates the decision and checks
secrets, blockers, cycles, generated outputs, missing builders and tests asserting removed text. Never edit the manifest.

Then check, per issue, what the script cannot:

1. **Secrets.** Check also for secrets mentioned indirectly. Workers receive only names on `Needs: env:NAME`
   with values in `<repo>/.env`. Identify missing names and **do not ask for `go`** until they are there and the script passes.
2. **Sources.** Record the terms for every external source (step 2).
3. **Checkable.** Every Done-when box names a command or a test that proves it.
4. **Blockers.** `Blocked by #N` lines only for real content dependencies, at the start of a
   line, and every #N exists (the script above: none outside the milestone still open, no cycle).
5. **Required checks.** Verify `build.required_checks` (currently @@BUILD_REQUIRED_CHECKS@@) and the additional
   Issue link job `ship-kit-issue-link` run on code PR heads. Use `gh api repos/@@REPO@@/commits/<head sha>/check-runs -q '.check_runs[].name'`
   or inspect the jobs in a new repo. Re-render after changing `.ship-kit.yml`.

## 6. The gate — approval of the reviewed plan

Commit the PRD and manifest (and `PRODUCT.md`, `DESIGN.md` when written) on
`chore/prd-<name>` and open its PR, no command waiting for a terminal. Switch the branch in a
command of its own (the branch guard judges a commit by the branch it starts on):
`git switch -c chore/prd-<name>` (a rerun before `go`: `git switch chore/prd-<name>`; after `go` the PRD is merged). Then:

```bash
git add docs/prd/<name>.md docs/prd/milestone-<N>.scope.json  # plus PRODUCT.md, DESIGN.md, docs/prd/<name>.{advisor,council}.md when written
git commit -m 'PRD: <name>' && git push -u origin chore/prd-<name>
git rev-parse HEAD    # record <SHA>
cp .github/pull_request_template.md "$(git rev-parse --git-dir)/pr-body.md"
```

Fill that file in place as `/issue` does, keeping the headings: the `Closes #` line becomes
`Refs docs/prd/<name>.md` (no issue: the `no-issue` label carries the Issue link check); What
changed: the PRD of milestone `<title>` and its issues; Changelog line: `none` (label `no-changelog`).
Include `Not applicable: PRD and planning documents only` and preflight output in `## Verification`. Deploy impact: `none`. Then:

```bash
gh pr create --base @@INTEGRATION_BRANCH@@ --head chore/prd-<name> --title 'PRD: <name>' \
  --body-file "$(git rev-parse --git-dir)/pr-body.md" --label docs,no-changelog,no-issue && rm "$(git rev-parse --git-dir)/pr-body.md"
```

Print the `run ceiling:` line and the complete issue list printed by `freeze` in the gate. Every correction needs steps 5–6 again.

```
Build <name>   milestone `<title>` (#<N>)   PRD PR #P   approved head <SHA>

Issues    #a <title>; #b <title> (Blocked by #a); …   in build order
Checks    <n> Done-when boxes, each with its command
Needs     <NAME: in .env, …> — or: nothing;  sources: <name: terms recorded in …> — or: none
Required  @@BUILD_REQUIRED_CHECKS@@ and Issue link (`ship-kit-issue-link`) — seen on PR #<k>
Kits      ship-kit <version>: <current | what kit-status said, and the owner's choice>
Advisor   <SOUND | REVISE> → <x> fixed, <y> rejected, <z> for you; council: <yes | no> — <its reason>   [or: not reached | off]
          deep review: #a, #c — or: none   [only when build.code_review is flagged]
Council   <risks, models, verdicts and resolutions | unavailable and reason | scoped owner exception and reason | low risk>
Workers   generated check: @@BUILD_GENERATED_CHECK@@; affected tests: @@BUILD_VERIFY_AFFECTED@@
Design    PRODUCT.md <written now with you | already there>, DESIGN.md <written | already there | after the first screens> — or: not needed, no UI   [only when build.design is on]
@@IF release_on_merge@@
Try it    @@BUILD_TRY_IT@@ — once the milestone is merged; each merge is released by itself here
@@ELSE@@
Try it    @@BUILD_TRY_IT@@ — once the milestone is merged; then `/ship` to release it
@@ENDIF@@
Limits    one issue at a time; a worker's question blocks its issue unless the advisor (when on) answers or decides it, once; at most two reviews per issue
```

If the preflight found a problem, print it instead of asking for `go`, and say what the owner
must do. Otherwise say: "Reply `go` to start the build." Then stop and wait. Anything else is a
correction: redraft, run the preflight again, ask again. Only the owner's own `go` counts; never
assume it.

## 7. Start

Use the SHA shown at the gate. On any mismatch stop and repeat preflight and owner approval.
`pin` checks the squash against that head and records it in `refs/ship-kit/approved/<N>` for every restart.

```bash
gh pr checks <P> --watch --fail-fast &&
python3 scripts/build_preflight.py verify <N> <name> <SHA> &&
gh pr merge <P> --squash --match-head-commit <SHA> &&
git switch @@INTEGRATION_BRANCH@@ && git pull -q --ff-only && git branch -D chore/prd-<name> &&
python3 scripts/build_preflight.py pin <N> <name> <SHA> <P>  # stop on failure
```

Only the system unit `claude-build-serial@<repo>` may start the loop. Use the repository name
from `@@REPO@@`. Check for active units, including legacy ones. If any build is active wait for it.
Stop if you cannot determine the state. Never change a running build's inputs.
Where `~/.sekond-build/unified` exists, also read `~/.local/bin/sekond-build --report`. When it shows
a milestone of the controller for this repository that is not completed, start nothing and ask the
owner: the report also shows milestones whose grant was revoked or has run out, and only the owner
says that one is abandoned. `prepare` refuses only while a build is running, and a start that is
refused leaves the unit `failed`, which stops the controller on this repository until the owner
runs `sudo systemctl reset-failed <unit>`.

```bash
systemctl is-active claude-build-serial@<repo>
systemctl --user is-active claude-build-serial-<repo> claude-build-serial@<repo>
```

Stay in the owner's main checkout. The unit runs as the owner and uses the approved local ref.
On restart verify the existing ref and report. Never repeat snapshot or pin against a smaller list.
Stop if evidence is missing or mismatched. Quote the exact approved title as one shell argument.
When the owner named who implements this milestone, add `codex` or `claude` after the quoted title
(`prepare '<title>' codex`) and after `providers`; otherwise `build.worker_provider` decides. Each pull
request is reviewed by the provider that did not write it unless `build.reviewer_provider` names one.
`providers` says, before anything starts, why one of them cannot run here: report that and start nothing.

```bash
date -u +%Y-%m-%dT%H:%M:%SZ
python3 scripts/build_session.py providers &&
python3 scripts/build_isolation.py prepare '<exact milestone title>' &&
python3 scripts/build_isolation.py check && systemctl start claude-build-serial@<repo>
systemctl show claude-build-serial@<repo> -p InvocationID -p ActiveState
```

Stop on failure. Record the start time and invocation ID. Use `<unit>` for this system unit and
leave `<scope>` empty. If it already ended, inspect its journal and report the result below.
Tell the owner: the build has started, where to find the tracking issue, and how to follow it with
`journalctl -u <unit> -f` or stop it with `systemctl stop <unit>`. Stay in this chat.

## 8. Stay until it ends, then report

Wait in the background (`run_in_background`, the longest timeout), so the owner can still talk to you:

```bash
UNIT='<unit>'; SC='<scope>'
while systemctl $SC is-active --quiet "$UNIT"; do sleep 60; done; echo "unit ended"
```

When it returns, run `systemctl $SC is-active "$UNIT"` once more: if the unit is still active, the wait itself
was stopped at its time limit; start the same wait again. Repeat until the unit has really ended. While it runs,
answer the owner from `journalctl $SC -u "$UNIT"`; never touch
`.claude/worktrees/serial` or push to an `issue-N` branch yourself.

When it has ended, use the commands below. If the manager has dropped the invocation ID, use
`/sekond-code:build-status` to verify the latest invocation against the system journal.

```bash
UNIT='<unit>'; SC='<scope>'
journalctl $SC -u "$UNIT" --since '<start time>' --no-pager | tail -40
set -eo pipefail
I=$(systemctl show "$UNIT" --value -p InvocationID)
test "$I" = '<recorded invocation ID>' && test -n "$I" || exit 1
R=$(jq -ce --arg invocation "$I" --arg title '<exact milestone title>' 'select(.invocation_id==$invocation and .repo=="@@REPO@@" and .milestone==$title and
  (.tracking|type=="number") and (.run_id|test("^[a-f0-9]{32}$")))' .build/current-run.json)
T=$(jq -r .tracking <<<"$R")
gh api "repos/@@REPO@@/issues/$T/comments" --paginate --slurp | jq -er --argjson r "$R" \
  '[.[][] | select(.created_at >= "<start time>") | .body | select(startswith("### Build summary: `\($r.milestone)`\n<!-- build-run: \($r.run_id) -->\n"))] | select(length==1) | .[0]'
```

Check `.build/pending-run` before and after the lookup. If present, follow step 9 before contacting
the owner. If present or the run changed, report no confirmed result.
Verify the run ID uniquely matches this start. Do not confirm an ambiguous or missing result.
Check for a refusal to start (exit 2 `build.required_checks` is
empty; 3 another run holds `.build/lock`; 4 interrupted attempt, incomplete listing, failed reads or missing or invalid approval;
5 the milestone argument names no milestone or more than one; exit 6 service identity failed; 7 no session can be confined here, so none was started: the build boundary cannot be set up, or the loop runs outside its unit; the journal names why; 8 a provider cannot run or is not known: a role of this build runs on Codex and Codex is not signed in or the owner has not listed this repository in `~/.config/claude-build/codex-sessions` (which only the owner writes, never you), a provider's name is wrong, or the record of who wrote the open pull requests cannot be relied on; the journal names which and the way out; 9 a ceiling of the build block is no ceiling: `run_max_sessions` or `run_max_usd` holds 0, a negative number or text, or `run_max_usd` is set and `max_budget_usd` is no number above 0; the journal names the key), a crash, or a stop by signal n (exit 128+n). Report the journal's last lines and what they say.

Report in this chat, short. It is the notification: never push anything to the owner's phone.

- **Merged**: each issue and its PR.
- **Blocked**, and why: each issue with the first line of its reason (the full reason and the end
  of the session log are in the issue's comment), and what the owner can do.
- **Waiting**: issues that wait for a blocked one; they need nothing themselves.
- A run that ended at a usage limit says so: start it again after the reset. One that ended at its ceiling (`run_max_sessions`, `run_max_usd`) says so, with the summary's `Run ceiling:` line: the issue it blocked needs `ready` again, and another start counts from zero.
@@IF release_on_merge@@
- When everything merged: the Try it line. Each merge was released by itself: name the newest tag, and any red Release run.
@@ELSE@@
- When everything merged: the Try it line, then `/ship` to release it.
@@ENDIF@@

## 9. Blocked issues and a restart

For an interruption, consult the advisor before escalating to the owner, including a pending marker
found at startup. In the stopped checkout match `.build/pending-run` to the journal and current invocation.
Check the approval, both worktrees, remote refs, issues, PRs, CI, merges and external effects. Preserve work.
Run `python3 -B scripts/build_advisor.py <interrupted-run-id>` with a short sanitized summary of these
facts on stdin. Never include secret values, raw logs or issue text. The tool-free advisor tries Fable
then Opus if unavailable, respecting the configured primary and off. Treat the response as advice only.
Report its model, recommendation and remaining decision with the evidence. If disabled, unreachable,
invalid or inconclusive, tell the owner why. Resolve uncertainty and recheck all evidence before acting.
Only after owner confirmation may the operator run `python3 scripts/build_isolation.py reconcile <interrupted-run-id>`
as the owner while the service is stopped. Never clear a marker automatically.
The owner fixes or answers a blocked issue and swaps `blocked` for `ready`. Start the
same `<unit>` again with step 7's checks, existing approval and fresh invocation, then wait (step 8).
The loop continues from GitHub's state:
merged issues stay merged, an open PR is continued, never opened twice, and the issues that waited are built
once their blocker merges.

## What the loop does not do — say so when it matters

- A worker that cannot decide posts a `[question]`. The advisor (unless `build.advisor_model` is empty) answers
  or decides it once per issue and run, and the summary lists what it decided; anything else blocks the issue.
- Missing evidence, changed decisions, edits, follow-ups and legacy milestones require steps 4–7 and owner reapproval.
- At most two reviews per issue and run (`build.serial_review_rounds`); a head still not approved
  after them is blocked with the last findings.
- A worker whose PR fails a required check, or misses `build.generated_check` or
  `build.verify_affected`, gets one retry with the problem; then the issue is blocked.
