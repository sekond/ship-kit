# The autonomous build

## How a build runs now

Since 1.56.0 one `/build` is one milestone, built by the serial loop (`scripts/build_serial.py`,
section "The serial loop" below) under the owner's own account. Builds are for new projects and
multi-issue jobs and sensitive or uncertain changes of any size. A clearly low-risk
change can take `/issue`, with a separate reviewer before merge.

0. **The kit first (#283, #307).** Run `~/repos/ship-kit/bin/kit-status <repo>` from the build machine.
   It checks the kit against origin, compares the rendered files and reports unreleased fragments.
   A path in a worktree means its main checkout. Exit 0 means current, 1 needs attention and 2 means
   verification failed. Offline (`--no-fetch`) only compares against the local kit.
   When `next:` starts with a backticked `bin/kit-update <repo>` command, run it once and check status
   again. Read the updated skill again only on exit 0. Otherwise show the result and let the owner
   decide whether to build on the old kit. Record that decision on the gate's `Kits` line.

   For the first upgrade from a version before #307, fast-forward the clean ship-kit checkout
   on the build machine separately before invoking the updater, `/dev` or `/build`. A running
   copy of the old updater keeps executing its old code even if it pulls the new version.

   The updater skips dirty, deploying or busy repositories and requires the integration branch
   to track its counterpart on origin at exactly the live remote commit. Reconcile local or remote
   changes by hand, including any behind checkout. The retired `--checkout` flag never switches branches.
   Use `--dry-run` with a current kit to preview. Execution repeats the checks, renders in a detached
   worktree and publishes only generated changes to `chore/ship-kit-<version>-<integration branch>`.
   Untracked `.claude/worktrees/` stays local. Review the sync PR and its checks before merging it.
   Fast-forward the clean integration checkout and rerun status. Pending review means the files
   are still stale. A retry leaves an existing branch alone, even if opening its PR failed. Inspect
   that branch and open or finish its PR manually, or remove it once confirmed obsolete. A failed
   push requires no reset or rebase. Release pending kit fragments before proposing routine updates.
1. **Plan, in the owner's `/build` session.** Map the existing code, write the PRD
   (`docs/prd/<name>.md`, with the terms of every external source recorded), create one
   milestone and its issues: Done-when boxes that each name a command, one area label, a
   `Needs: env:NAME` line per secret, `Blocked by #N` only for real content dependencies.
2. **Standing rules.** If `docs/agents/build-rules.md` exists (the owner's earlier answers that apply
   beyond one issue, edited by hand), `/build` reads it and builds what applies into the issues; a
   reviewer sends back a PR that breaks a rule or changes the file. The loop pastes it into no prompt.
3. **Preflight.** Before it asks for `go`, `/build` checks per issue: every secret named and present
   in the repository's `.env` (names only; a missing one means no `go`); source terms recorded;
   every Done-when box checkable by a command; `Blocked by` numbers that exist, inside the milestone
   or explicitly completed, with no cycle. `build.required_checks` names a check that runs on PRs.
   `scripts/build_preflight.py` also checks three gaps that blocked issues in the first real build
   (#255): an issue that changes a data file a builder writes names the `contract_generated`
   outputs, and lists that builder on `Files:` or says "<builder> unchanged"; a quoted string it
   removes or replaces, that a test of one of its pages asserts, comes with that test's name.
   `build.preflight_ignore` skips data files rebuilt as a side effect.

   **The advisor and the council (step 4 of `/build`).** Once the issues are filed, one fresh agent on
   `build.advisor_model` (default `claude-fable-5-2`; empty turns it off) that did not write the plan
   reads the PRD, the issues, the standing rules and the code. It returns its points, `owner:` lines for
   what only the owner can decide, `VERDICT: SOUND` or `REVISE`, and `COUNCIL: yes` or `no` with a
   reason. Record the assessment in `docs/prd/<name>.advisor.md`. Preflight also screens
   the approved scope itself, even if the advisor is unavailable. Money, auth, security,
   stored data, new sources, uncertainty and more than eight issues require the council.
   The owner may request it for any plan.

   Wait for three distinct assessments on that proposal and resolve all objections before
   accepting `go`. The owner may instead explicitly waive council review with a reason
   tied to the exact proposal and report. Record that decision in `docs/prd/<name>.council.md`.
   Confirm the statement with the owner in the approval session. The kit validates the
   recorded evidence and cannot independently authenticate the person who wrote it.
   A pending request blocks approval. Keep the local council JSON with the build clone.
   Missing or changed evidence requires restoration or a new decision.
4. **`go`.** `/build` merges the PRD PR (pushed and opened with a title
   and a filled PR template, no terminal needed), switches the main checkout back to the integration branch (a
   checkout left on `chore/prd-<name>` makes `bin/kit-update` skip the repository, #286) and starts the loop as a systemd unit, the exact
   milestone title as one argument. When the system unit `claude-build-serial@.service` from
   sekond/claude-config is installed (it runs as the owner; see "Deny rules" for what it hides) and
   the repository is `~/repos/<repo>`, it writes `MILESTONE="<title>"` to
   `~/.config/claude-build/<repo>.env` and runs `systemctl start claude-build-serial@<repo>`, no sudo
   (the unit sets TMPDIR and CLAUDE_CODE_TMPDIR on disk, MemoryMax=3G, MemorySwapMax=512M,
   TasksMax=1024, Restart=no); a
   title with `"`, `\` or a line break is refused, since the env file cannot carry it unchanged.
   Otherwise it uses the documented `systemd-run --user` command (section "The serial loop": unit
   `claude-build-serial-<repo>`, TMPDIR and CLAUDE_CODE_TMPDIR on disk, no memory or task limits,
   nothing hidden) and says so.
5. **The loop.** One issue at a time, blockers first: worker, integration branch merged in, generated
   files and affected tests, CI (`required_checks`), up to two fresh reviews, squash-merge pinned to
   the approved head. Failed work gets a `blocked` label. Scope changes and incomplete prerequisites wait.
   At the end one `### Build summary` comment on the `Build: <milestone>` tracking issue.

   Secrets: before an issue's first session the loop reads each name on its `Needs: env:NAME` lines
   (several per line, separated by commas, semicolons or spaces)
   from its own environment, else from the main checkout's `.env` (the repository root, never the
   build worktree; `KEY=value` lines, `export`, quotes and `#` comments, parsed, never executed). A
   name found in neither blocks the issue with "needs NAME, which is not in .env on the build machine"
   before any session is spent; the run goes on. The issue's worker and reviewer sessions (not the advisor's) and the
   loop's `generated_check` and `verify_affected` for it get exactly the named variables added to their
   environment, nothing else from `.env`; the next issue does not get them. Every value handed over,
   whatever its length, is masked as `[redacted]` (as are `.env` values of 6 characters or more) in the
   comments, the summary, the loop's log lines, the retry prompts and each session's log once it ended;
   `.build/logs/command.log` and a running session's log are not. Masking is exact text: URL-encoded or base64 forms of a value are not masked, and the log of a session that is still running is unmasked on disk until the session ends. An issue that names nothing runs as
   before.
6. **The report.** `/build` stays as the build's chat: a background wait on
   `systemctl [--user] is-active <unit>` (`--user` only for the `systemd-run` one), re-armed when the wait itself times out; then it reads the
   summary and reports what merged, what is blocked and why, what waits. The report in the chat is the
   notification: nothing is pushed to the owner's phone (the owner's decision of 2026-11-26, #292).
7. **Blocked issues.** The owner fixes or answers on the issue, swaps `blocked` for `ready`, and
   says so; `/build` starts the same unit again, and the loop continues from GitHub's state.

The loop's limits: a worker's `[question]` goes to the advisor once per issue and run, and what it does not
answer blocks the issue (section "The serial loop", Advisor);
follow-ups a reviewer files are not built in the same run; at most two review rounds; a red
required check gets one worker retry. Follow a running build with `journalctl -u claude-build-serial@<repo> -f`
(the installed system unit; the owner reads the system journal through the `adm` group) or
`journalctl --user -u claude-build-serial-<repo> -f` (the `systemd-run` one) and the session logs in
`<repo>/.build/logs/`; `/status` reads both.

**Notices (#256).** The loop tells the owner when it blocks an issue (the issue, the reason's first
line, the link) and when a run ends (the summary's counts line, the link to the summary comment).
Each is one `ship-kit-monitor` line in the unit's journal: an `alert`, `critical`, with `waits_owner`
and no `key`, which the build monitor chat (`/sekond-code:build-monitor`, which reads the owner's
`claude-build*` units) relays in that chat. Nothing is pushed to the owner's phone (#292, which replaces the phone channel of #159),
and a machine's `notify_cmd` must not push there either.
A machine may also run a command for each notice: one line in `~/.config/claude-build/notify_cmd`
(per machine; `/build` rewrites the unit's `<repo>.env` at every start, so it does not go there),
or `NOTIFY_CMD` in the loop's own environment, which wins. The loop runs it with the text and the
link on stdin, its output to `.build/logs/notify.log`, for at most 30 seconds; a failing or hanging
command is logged and its process group killed, and it never stops the run. The loop reads the
hook once at the start and takes `NOTIFY_CMD` out of its environment, so no worker or reviewer
session sees it. GitHub mentions do not work for this: the loop posts as
the owner, and GitHub does not notify anyone of their own comments.

From anywhere, `/dev <repo> <request>` (skill-kit) finds the repository, prepares it if needed and runs
`/build` there. For existing code `/build` maps the touched modules first and writes a change PRD
(current behaviour, change, must not break, data). The owner says two words, both off the critical
path: `go` on the spec, `go` on `/ship`. Everything between them runs without a human, and what
cannot be settled without one is blocked with a reason instead of a question.

## Roles

Five roles and one script. Only the loop merges, and only a commit the reviewer approved whose
required checks passed on it.

| Role | Runs | Owns | Never |
|---|---|---|---|
| Owner | twice | `go` on the spec, `go` on `/ship`, unblocking | approving plans, merging |
| Orchestrator | at the start, in the owner's `/build` session | PRD, decomposition into issues with `Blocked by` and one area label each, the preflight | code |
| Advisor | once before the gate (a fresh agent in `/build`), and once per issue that asks (a session the loop starts), on `advisor_model` | challenging the plan; whether the council is called; with `code_review: flagged`, which issues get a deep review; a worker's `[question]`, with the line its answer rests on | editing anything, scope, money, source terms, anything irreversible |
| Loop (`build_serial.py`) | from `go` until the milestone is done, as a user service | order, worktree, timeouts, the merge of an approved head whose checks are green, the summary | judgement |
| Worker | per issue, in the build worktree | one issue to a ready PR; `[question]` instead of guessing | merging, other issues, rebasing |
| Reviewer | per ready PR, fresh | verify the Done-when boxes and tests; `**Approved.**` or `**Changes requested.**` with findings; non-blocking findings as follow-ups | editing code, merging |

## How it looks and how it reads

Tests prove a feature works; they do not catch a generic, template-looking screen or text that
reads as generated. Two skills from outside the kit do that (`build.design` and `build.humanize`).

| | Design (impeccable) | Copy (the account's `humanizer:humanizer`) |
|---|---|---|
| Before `go` | `/build` writes `PRODUCT.md` with the owner via `/impeccable teach` (and `DESIGN.md` via `/impeccable document` when screens exist) when the build touches UI | none |
| Worker | follows `PRODUCT.md` and `DESIGN.md`; the impeccable hooks run on its UI edits | rewrites the user-facing text it changed before the PR |
| Reviewer | `/impeccable audit` on the changed UI code; screenshots at 1280 and 390 px on its own port, `/impeccable critique` on them | review mode on the user-facing text in the diff |

A broken layout, unreadable contrast, a keyboard trap, or a tell in prominent UI text (or an
untrue claim) blocks the merge; everything else, including generic design, becomes a follow-up. When a
skill is missing on the build machine, the reviewer writes `design: not checked` or `copy: not checked`
instead of guessing.

## The serial loop (build_serial.py)

### Approving a milestone and restarting it

The handoff stays in the build machine's main clone. Use the same milestone title with either
service. During planning, run `python3 scripts/build_preflight.py snapshot <N> <name>` with the
numeric milestone and PRD name. Two paginated GitHub REST reads must agree with the milestone
counter, including PRs. The snapshot in `.build/issues-<name>.json` excludes PRs and tracking
issues. Compare the numbers with the tasks filed. Repeat after consultation or any correction.

`python3 scripts/build_preflight.py freeze <N> <name>` compares the snapshot with GitHub again,
checks it and prints the ordered tasks for the owner's gate. Commit `docs/prd/milestone-<N>.scope.json`
with the PRD and any advisor and council responses. Version 2 binds risk and council decisions to the proposal and records the repository, milestone
number and title, PRD name, document SHA-256 digests, explicitly reopened tasks and a sorted task
list. Each entry binds its number, title, entire body digest (including acceptance text and deep
review decisions), dependencies and input names. Keep secret values out of the issues, PRD and
reviews. The manifest contains no input values. Flow labels stay live.

Show the owner the PR head SHA with that list. On `go`, after checks, run the same script with
`verify <N> <name> <SHA>`. It checks live issues, files and the reviewed commit. Stop on any
change and repeat preflight and approval. Squash only with `--match-head-commit <SHA>`. After
fast-forwarding the integration checkout, `pin <N> <name> <SHA> <PR>` checks the PR's merged
head, base and squash commit against the approved files and saves the squash SHA in
`refs/ship-kit/approved/<N>`. The original head need not be an ancestor of the squash.

Version 1 approvals require fresh preflight and approval. The service resolves that local Git ref on every start. A later integration edit cannot replace
the approval. Missing or invalid approval stops the start with exit 4. In a new clone, on a legacy
milestone, or after a deliberate scope change, use `/build` with the existing PRD and milestone.
Review the remaining open tasks and repeat steps 5–7, including a new owner `go`. If approval
files were merely lost, restore the reviewed files and pin from the original verified merge
before resuming. Never point the ref at the latest branch tip by default.

### Execution

`scripts/build_serial.py <milestone>` builds one milestone, one issue at a time, under the account
that runs it. It is rendered into every repository; `/build` starts it ("How a build runs now" above).
It is about 1000 lines, formatted for reading
(short lines, about 120 characters at most, no packed one-liners); `tests/test_sync.py` keeps it under 1050: the cap is a reminder to keep the loop small, raised from 1000 to
1050 at 998 lines with the advisor step (#280); a change that needs more removes something first.

- **Attempt identity.** After locking, the loop creates a fresh `.build/current-run.json`
  with a random ID and systemd invocation ID before the first GitHub read. The summary
  includes that run ID. A failed retry leaves no matching summary. Check the latest
  service invocation, tracking issue and ID before reporting completion.
- **Start.** It refuses to start (exit 2, no issues changed) when `required_checks` is empty: a head
  merges only when every named check passed on it, so a commit with no checks never merges. One run
  per repository: a second start while `.build/lock` is held exits 3 at once ("another build is
  running") and changes nothing. The milestone argument is resolved once to the milestone's number and
  title (REST): its exact title, else its number, else its title in other capitals (so with milestone
  #12 titled `7` and a milestone #7, `7` means #12 and `12` means #12); one that names no milestone or
  more than one refuses to start (exit 5, nothing changed). The loop lists and counts the milestone's
  issues by its number, because gh reads any integer given to `--milestone` as a number; the title names
  the tracking issue and appears in the logs and the summary. `gh issue list --milestone` is
  GitHub's search, which lags behind issues filed seconds before (3 of 11 at first, all 11 after about
  100 s): the loop lists again every 30 s until the listing shows as many open issues as the milestone's
  own `open_issues` counter (REST, read again with each listing), less the milestone's open PRs, which
  that counter includes, and logs how long it waited when it needed a second listing. After 3 minutes
  (`LISTING_WAIT`) it refuses to start (exit 4, nothing changed), as it does when a read of the
  milestones or the listing fails after its retries during the start.
- **Order.** Approved tasks only, blockers first (`Blocked by #N`), then by number. Each
  issue's state and labels are read again just before its turn, so an issue closed or labelled
  `blocked` by hand during the run gets no session. An issue whose PR is already merged (by an
  earlier run, late by GitHub, or by the owner by hand) is finished first: no flow label, closed,
  counted as merged, `blocked` label or not. Any other issue labelled `blocked` is skipped and
  reported as blocked. One whose blocker is blocked or waiting is skipped without a label or comment
  and listed as "waiting for #N"; after the owner fixes the root and starts the loop again, it builds
  with no relabelling. One re-list can recover a missing approved task. Additions are reported and
  deferred. The loop compares each issue and its milestone with the manifest before granting inputs,
  at each session (including retries), before local verification and before requesting a merge.
  It checks the approved files in the main checkout and build worktree. A moved, missing or edited
  task waits for restoration or reapproval. Independent tasks can still run.
- **Prerequisites.** Before dispatch the loop follows the approved dependency chain through completed
  tasks, checking each blocker once per pass, including external issues.
  Only `CLOSED` with `stateReason=COMPLETED` satisfies it. A merged PR left open by an interrupted
  run is reconciled first. Before closing an issue after a merge or recovery, the loop rechecks
  its scope and state. If that read fails, restart to finish it. Abandoned, reopened, unreadable
  and uncertain closures leave dependents
  waiting. Missing numbers, open external blockers and cycles (including self-dependencies)
  block the issue with the offending number. Complete the prerequisite and restart, changing a
  `blocked` label to `ready` if needed. If the dependency is obsolete, revise the blocker line and
  obtain new owner approval. For follow-up work after a merged PR use a new approved issue.
- **Worktree.** One, `.claude/worktrees/build`, put on `issue-N` as on origin (a new branch starts
  at the integration branch). Before a worker resumes a branch, the loop merges integration into
  that worktree so earlier drafts receive the approved files. A conflict blocks the task before
  the session starts. The main checkout is never checked out or pulled. A stale
  `index.lock` in the worktree (a git killed mid-operation) is removed before each issue unless a git
  process is working in the worktree.
- **Review and CI for both routes.** The serial loop and standalone helper require every
  named job plus the Issue link `ship-kit-issue-link` job on the current head. Reserve that
  name for the metadata workflow. If a repository requires the old `check` name for
  Issue link, migrate its branch rules and remove the old name from `build.required_checks`.
  Keep at least one real test job. The planning PR and release PRs also need the metadata job. Missing, skipped or neutral
  mandatory jobs cannot pass. All other reported checks must complete without failure,
  with skipped and neutral results allowed for optional jobs. Incomplete API listings
  stop the merge. The metadata workflow runs again on push. Behavior changes need test
  failure and success evidence. Reviewers verify it against the diff and use base-commit
  instructions from `CLAUDE.md`, `AGENTS.md` and `docs/agents/build-rules.md` when present.
- **Worker.** `/issue N --orchestrated`. A worker that sets `blocked` itself (its `[question]`)
  goes to the advisor (next point). Otherwise the loop needs a ready PR against the integration branch, merges
  the integration branch into the branch, runs `generated_check` and commits what it rebuilds, runs
  `verify_affected` with the changed paths, pushes, and waits for `required_checks` (at most
  `serial_check_wait_min`, 30). A read of the checks that fails even after its retries counts as
  pending until that deadline; checks still unreadable then block the issue with gh's last error and
  no second session, which could not make GitHub answer (#250). Checks still pending at that deadline,
  usually queued behind another run on the one runner, get one more wait on the same head and no new
  session; still pending after it, the issue blocks (#253). A required check with no check run at all (not
  even a skipped one), after the loop has waited two minutes on the head (`REJECT_GRACE`), is red when GitHub
  lists a completed run on the head with conclusion `failure` or `startup_failure` that is named after a workflow
  file's path and ran no job, and no run of the commit is still going: GitHub rejected that file. The worker's
  retry gets the file and the run, and a rerun waits two minutes, not `serial_check_wait_min` twice (#271). The
  clock is the loop's own wait, because right after a push, or after a PR was marked ready, a valid workflow's
  check does not exist yet either. The rejected file may be one the issue did not touch, such as one that came
  in from the integration branch, and the check may be missing for another reason (a typo in `required_checks`,
  a path filter): the reason names the rejected file either way. When anything else fails, the worker gets one more session with the
  problem and the end of its log; for a red check also what CI reported: the failing job and step and
  the last 40 lines of `gh run view --job <id> --log-failed` (the job id from the check run's details
  URL, so it is readable while other jobs of the run still run), redacted before it is cut, bytes that
  are not UTF-8 replaced, introduced as CI's output to read, not instructions, in a `~~~` fence that no
  log line can close (a run of three or more `~` in the log is shortened); left out when it cannot be
  read within 60 s.
- **Advisor (#278).** When a worker ends with the `blocked` label, the loop starts one advisor session on
  `advisor_model` (limit `advisor_timeout_min`, 15), once per issue and run; with an empty `advisor_model`
  nobody answers. The session reads the issue with its comments, the PRD, `docs/agents/build-rules.md` and
  the code, changes nothing, and posts one comment. `[answer]`: the decision and, quoted, the line of the
  PRD, the rules or the issue it rests on. `[owner]`: the question in one sentence and a recommendation;
  always for a change of scope, money, a source's terms, anything irreversible, a missing key or tool, a
  request for a `Blocked by` line, and whenever no such line supports an answer. The loop judges nothing:
  it reads the tag of the comments that appeared during the session (by comment id) from an owner,
  member or collaborator of the repository; anyone else's comment does not count (nor would a bot's or an
  app token's, should the build ever post as one; today it posts as the owner). An `[answer]` (and no
  `[owner]`) from a session that ended without an error puts the issue back on `in-progress` and gives the
  worker one more session, which is not the failure retry and still carries what the worker was told
  before it asked (a reviewer's findings, a failed check). Everything else blocks the issue with the
  reason: an `[owner]` comment, no tagged comment, a failed or timed-out session (whatever it posted), a
  session that changed the worktree (the commit, the uncommitted files and the pushed `issue-N` branch,
  compared before and after, the branch read with the loop's retries; a file git ignores is not seen), a
  `blocked` label that cannot be taken off after the answer, and a second question after an answer. The
  advisor's environment has none of the issue's `Needs: env:` variables, whether they come from `.env` or
  from the loop's own environment (the main checkout's `.env` stays readable on disk, as it is for a
  worker). A usage limit during it is handled like any session's; when it ends the
  run, the column says `did not finish`. The loop cannot see whether the owner later overrules an answer:
  the summary's `Advisor` column says what the advisor did, per issue that asked.
  Stopped by a signal during the advisor, the issue keeps the worker's `blocked` label and its
  `[question]`, without a comment from the loop; the next run reports it as labelled `blocked`. The column says
  `did not finish` when a usage limit or a failed read of the pushed branch ends the step; a block comment after
  the advisor shows the end of the worker's log, not the advisor's.
- **Review.** Before each `/review PR`, the loop records the ready PR number, base branch and
  commit, tested head, existing review IDs across every page and authenticated GitHub account ID.
  The checkout must be clean at that head and contain the base commit. The reviewer posts a
  COMMENT review with explicit `commit_id`, first line exactly `**Approved.**` or
  `**Changes requested.**`, and the session's unique marker on the last line. Its successful
  CLI result must return `Review ID: <id>` for the one new submitted review by that account.
  An error, timeout, missing or ambiguous verdict, or changed checkout consumes a round.
  A send-back returns the findings to the worker. Before another review the loop repeats
  preparation and checks, up to `serial_review_rounds` (default 2) reviews per issue and run.
  After waiting for required checks the loop verifies the same approval, PR, base and checkout
  again. A new run always requires fresh approval.
- **Merge.** An approved head whose required checks passed is squash-merged pinned to that commit
  (`PUT pulls/N/merge`, `sha=<head>`); checks still pending are not passed. A PR against another
  base than the integration branch is never merged: the issue is blocked with that reason. After the
  merge the issue loses its flow label and is closed by the loop (GitHub closes it only on the
  default branch); nothing after the merge can block it. When the merge call fails or times out, the loop re-reads the PR (again after 15 s if it
  is not merged yet): a merged PR is finished, a PR still open blocks the issue with "the merge call
  failed: <message>", a PR closed unmerged blocks it with "closed without a merge", and a PR it
  cannot read leaves the issue on its label as "unconfirmed" (its dependents wait) for the next run
  to finish. A rerun that finds the PR already merged does the same
  as a merge. Anything else labels the issue `blocked` with one comment: the reason and the end
  of the last worker or reviewer session's log, values from `.env` redacted.
- **Time limits.** Every git and gh call has one: 120 s, 600 s for a fetch, the worktree creation and
  a push. A timeout is that step's failure, with the command named. A gh read the loop depends on
  (issue, PR, checks, reviews, a blocker outside the milestone), and the build worktree's `git fetch`
  and `git ls-remote`, are tried again after 15, 30, 60 and 120 s while they fail (3 min 45 s of
  waiting, plus each try's own time limit): an outage of a few minutes blocks nothing (#250). Writes
  are never repeated, except the loop's own `git push` of the prepared branch: pushing the same commit
  again is safe, so it is retried the same way and stops at once on a rejection (#254).
  `generated_check` and `verify_affected` run in their own process group, killed as a whole when they
  end, time out (`worker_timeout_min`) or the loop is stopped. The signal handler writes nothing; it
  raises past the per-issue handler, and the message is written on the way out.
- **Usage limit.** When a session fails with a usage limit, the loop sleeps until the reset time the
  CLI names, a date included ("resets Nov 21, 3pm"); one hour if it cannot read one, at least five
  minutes. Then it runs the same step again. When the reset is more than 6 hours away, or the run has
  already slept 4 times for a limit, the run ends instead: the issue in progress goes back to the label
  it had, later issues are listed as not started, and nothing is labelled `blocked`.
- **End.** One summary comment on the `Build: <milestone>` tracking issue: totals that count every
  issue in the table (merged, blocked, waiting, and stopped, not started, closed by hand or
  unconfirmed when there are any), then per issue its result, minutes, review rounds, CI runs, what the advisor did with its question (`-` when it asked none), and the permission denials: the length of
  `permission_denials` in the sessions' result records. Deny-rule hits count there (seen with
  2.1.327: each entry is `{tool_name, tool_use_id, tool_input}`, with no field naming the rule or the
  classifier); whether auto mode's classifier blocks are counted too is not yet observed. Exit 0
  whenever the run completed, blocked issues or not (a unit with `Restart=on-failure` must not start
  it again); non-zero only for a crash, a refusal to start (2, 3, 4, 5) or a stop by signal.
- **Sessions.** `claude -p <prompt> --model <model> --permission-mode auto --max-turns <max_turns>
  --max-budget-usd <max_budget_usd> --output-format stream-json --verbose`, built in one function,
  `claude_cmd()`; never with `--dangerously-skip-permissions`. `claude --help` (2.1.327) does not
  list `--max-turns`, but the CLI accepts and enforces it: a session over it ends with the result
  subtype `error_max_turns` and `errors: ["Reached maximum number of turns (N)"]`, which the loop
  reports as the session's error. Limits `worker_timeout_min`, `reviewer_timeout_min` and `advisor_timeout_min`. Each session
  runs in its own process group, killed as a whole on a timeout, when the session ends (what it left
  running), and when the loop gets SIGTERM or SIGINT. One log per session in
  `.build/logs/<worker|reviewer|advisor>-<N>.<k>.log`; plain `[build] #N: …` lines on stdout.
- **State.** GitHub only. A rerun finds each issue's PR by its branch and continues: a sent-back PR
  goes to the worker with the last findings, a ready PR without a verdict from this run is prepared
  and reviewed without a worker session, a merged one is finished. No issue gets a second PR; one whose
  PR was closed unmerged stays blocked.

It reads `worker_model`, `reviewer_model`, `advisor_model`, `advisor_timeout_min`, `max_turns`, `max_budget_usd`, `worker_timeout_min`,
`reviewer_timeout_min`, `required_checks` (required), `serial_check_wait_min` (default 30),
`generated_check`, `verify_affected` and `serial_review_rounds` (default 2). Keys of the removed
dispatcher in a repository's `build:` block are ignored (see "Configuration").

### Deny rules

The rendered `.claude/settings.json` denies, in every permission mode (auto included):

- reads under the owner's service directory: `Read(~/server/**)` and `Read(//home/sebastian/server/**)`
  (`//` starts an absolute path; the second form names this machine's home and matches nothing
  elsewhere);
- with `deny_host_tools: true` (the default in `.ship-kit.yml`): `Bash(docker)`, `Bash(docker *)`,
  `Bash(docker-compose)`, `Bash(docker-compose *)`, `Bash(sudo)`, `Bash(sudo *)`, `Bash(su)`,
  `Bash(su *)`.

The file is committed, so the rules apply on every machine and to the owner's own interactive
sessions in the repository too. A repository whose owner deploys from its checkout with
`docker compose` (construction_dashboard) sets `deny_host_tools: false`; build sessions there may
then run Docker as well.

These rules are a guard against accidents, not isolation. They match the command a session asks
for, not what it does: a script, a Makefile target, `bash -c '…'`, `env docker …` or a test that
starts Docker is not stopped, and the `Read` rules bind only the file tools, so `cat ~/server/x` in
Bash still reads the file. Whether a compound command (`cd x && docker ps`) is matched has not been
tested here. In validation 2 (#243) a `for` loop ran `docker --version` past `Bash(docker *)`.

The installed unit adds a second layer (#243). `claude-build-serial@.service` is a system unit that
runs as the owner (`User=`) and hides, with `InaccessiblePaths=`, `PrivateTmp=` and `PrivatePIDs=`:
`/run/docker.sock` and the LXD installer socket and data (the owner is in `docker` and `lxd`, each
root on the machine), `~/server`, `/run/user/<uid>` (the owner's user manager, through which
`systemd-run --user` would start an unconfined process), the `rc` tmux server's socket in `/tmp`, and
`~/.ssh` (ssh to the owner's own account), `~/.orca` and `~/.orca-remote` (the owner's orca daemon,
which spawns terminals: its control sockets, token and code), and the owner's other processes, whose `/proc/<pid>/root`
would show those paths unhidden (the build gets its own process list; its process 1 is claude-config's
`claude-build-init`, which reaps orphans and exits with the loop's status); `NoNewPrivileges=yes` makes sudo refuse; the
claude-config checkout and `~/.config/systemd`, which a root install step trusts, are read-only.
Those paths stay hidden from every process the build starts, however the command is written (checked
on the homeserver on 2026-11-24: with the unit's settings a process saw 4 processes instead of 304, and
none of them reached `docker.sock` or `~/server`, against 29 without `PrivatePIDs=`): Docker
fails at the socket ("permission denied while trying to connect to the docker API"), `~/server` with
"Permission denied", and no deny rule is counted. So it stops a command that slips past the deny
rules (#243's case). It does **not** stop a session that tries to get out: the build runs as the owner
and can write the owner's files that unconfined processes run (the `~/claude-config` link the owner's
timers execute through every 5 minutes, `~/.local/bin`, shell start-up files, a repository's
`.claude/settings.json`), it shares the network with services the owner runs on loopback, it reaches
sockets in the owner's home that are not hidden, and system daemons where the owner holds rights (the
owner is Tailscale's operator). Such a
change runs outside the unit within minutes. It is not a sandbox; a separate build uid would close
that (#268). Untested: whether a hidden socket stays hidden when its
service restarts during a build. It has to be a system unit: Ubuntu restricts unprivileged user
namespaces through AppArmor, so a user unit skips `InaccessiblePaths=` silently. claude-config's
`sudo bin/install-build-unit.sh` installs it, with a polkit rule that lets the owner start, stop and
restart these units without sudo. The `systemd-run --user` fallback hides nothing. The deny rules
stay as the first layer.

Start it with the sessions' temporary files on disk, never on the `/tmp` RAM disk. Where the
system unit `claude-build-serial@.service` (sekond/claude-config, `sudo bin/install-build-unit.sh`)
is installed, `/build` starts that one: it runs as the owner, sets TMPDIR and CLAUDE_CODE_TMPDIR
itself, adds MemoryMax=3G, MemorySwapMax=512M and TasksMax=1024 (a repository that needs more has a
drop-in in `/etc/systemd/system/claude-build-serial@<repo>.service.d/`, as Wattlas does), hides
Docker, LXD, `~/server`, `~/.ssh`, the owner's user manager, the `rc` tmux server and the owner's other
processes (see "Deny
rules"), runs `~/repos/<repo>` and reads
the title from an env file (no `"`, `\` or line break in it):

```
mkdir -p ~/.config/claude-build
printf 'MILESTONE="%s"\n' '<milestone>' > ~/.config/claude-build/<repo>.env
systemctl start claude-build-serial@<repo>       # no sudo: claude-config's polkit rule
journalctl -u claude-build-serial@<repo> -f
```

Without it, `/build` falls back to an ad-hoc user unit with the same temporary paths, no limits
and nothing hidden:

```
mkdir -p ~/.cache/tmp ~/.cache/claude-tmp
systemd-run --user --collect --unit claude-build-serial-<repo> --working-directory ~/repos/<repo> \
  --setenv=PATH="$PATH" --setenv=TMPDIR="$HOME/.cache/tmp" \
  --setenv=CLAUDE_CODE_TMPDIR="$HOME/.cache/claude-tmp" python3 scripts/build_serial.py <milestone>
journalctl --user -u claude-build-serial-<repo> -f
```

## Configuration

```yaml
build:
  required_checks: []         # job names that must pass on the approved commit; build_serial.py refuses to start without it
  generated_check: ""         # rebuilds generated files, fails when the tree changed: workers run it before ready
  verify_affected: ""         # `<cmd> <changed paths>`: the tests that cover them; an orchestrated worker's gate instead of verify_command
  worker_model: claude-sonnet-5-5
  reviewer_model: claude-opus-5-5
  advisor_model: claude-fable-5-2   # challenges the spec before the gate, decides on the council, answers a worker's `[question]`; "" = off
  max_turns: 200
  max_budget_usd: 25          # --max-budget-usd of one worker, reviewer or advisor session
  worker_timeout_min: 90
  reviewer_timeout_min: 30
  advisor_timeout_min: 15     # the advisor's one session on a worker's `[question]`
  serial_review_rounds: 2     # fresh reviews per issue and run
  serial_check_wait_min: 30   # how long it waits for required_checks on a head
  verify_main: ""             # what the integration branch's own check is, named to /build and the reviewer
  review_tests: affected      # reviewer runs affected tests when CI ran the full suite green | full
  followups: polish           # reviewer follow-ups: own milestone `polish`, built by a later run | same
  design: true                # impeccable: PRODUCT.md/DESIGN.md at the gate, audit and critique of UI PRs
  humanize: true              # the humanizer (claude.ai account plugin) on user-facing text: workers, reviewer, /ship notes
  code_review: off            # off | flagged: the advisor marks risky issues `Deep review:`, their reviewer runs /code-review high (trial, #300); quote it or not, `off` works
  ui_paths: ["**/*.html", "**/*.css", "**/*.tsx", "…"]   # what counts as UI for `design`
  try_it: ""                  # how to run the result; named at the gate and in the report
  preflight_data_paths: ["site/data/", "data/"]            # /build preflight (#255): where data files live ...
  preflight_builder_globs: ["pipeline/builders/*.py"]      # ... the builders that may write them ...
  preflight_test_paths: ["tests", "pipeline/tests", "functions/test"]   # ... the tests it searches for removed text
  preflight_ignore: []        # data files rebuilt as a side effect (a search index): no builder or ripple check
  contract_generated: []      # globs by family that a generator owns: where the preflight lets a data change ripple into
  allow_main_deploy: false    # a push to the integration branch deploys: bin/kit-update commits nothing there unattended
```

**Retired keys.** Keys of the removed dispatcher in a repository's `build:` block are ignored: `sync.py`
prints one warning line naming them, and the repository should delete them at its next change. The list
is `RETIRED_BUILD_KEYS` in `sync.py`, and CHANGELOG 1.59.0 has it too. A key that never existed is still
refused. A sync also deletes the files the removed parts rendered (`RETIRED` in `sync.py`); `--check`
lists them as "retired, delete".

## Where things live

| | |
|---|---|
| `.ship-kit.yml` → `build:` | the configuration above |
| `scripts/build_serial.py`, `scripts/build_preflight.py`, `scripts/build_scope.py` | the loop, preflight and approval checks |
| `.claude/skills/{build,issue,review}` | the instructions of the three model roles |
| `docs/prd/<slug>.md` | the spec, committed before the first worker starts |
| `.build/` | local scratch: `lock` and `logs/` (one log per session) |
| `.claude/worktrees/build` | the loop's one worktree |

Follow a build: `journalctl --user -u claude-build-serial@<repo> -f` (or `-u claude-build-serial-<repo>`).
