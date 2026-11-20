# The autonomous build

## How a build runs now

Since 1.56.0 one `/build` is one milestone, built by the serial loop (`scripts/build_serial.py`,
section "The serial loop" below) under the owner's own account. Builds are for new projects and
multi-issue jobs; a small change stays one `/issue` session.

1. **Plan, in the owner's `/build` session.** Map the existing code, write the PRD
   (`docs/prd/<name>.md`, with the terms of every external source recorded), create one
   milestone and its issues: Done-when boxes that each name a command, one area label, a
   `Needs: env:NAME` line per secret, `Blocked by #N` only for real content dependencies.
2. **Council, on request.** With `build.council.spec` on, or when the owner asks, the LLM council
   reviews the spec once (`scripts/council.py --purpose spec`, in the background). One that does
   not answer within its timeout is reported as not reached; it never holds up the `go`.
3. **Preflight.** Before it asks for `go`, `/build` checks per issue: every secret named and present
   in the repository's `.env` (names only; a missing one means no `go`); source terms recorded;
   every Done-when box checkable by a command; `Blocked by` numbers that exist, inside the milestone
   or closed, with no cycle; `build.required_checks` set and naming a check that runs on PRs.
   `scripts/build_preflight.py` also checks three gaps that blocked issues in the first real build
   (#255): an issue that changes a data file a builder writes names the `contract_generated`
   outputs, and lists that builder on `Files:` or says "<builder> unchanged"; a quoted string it
   removes or replaces, that a test of one of its pages asserts, comes with that test's name.
   `build.preflight_ignore` skips data files rebuilt as a side effect.
4. **`go`.** The owner's only input. `/build` merges the PRD PR (pushed and opened with a title
   and a filled PR template, no terminal needed) and starts the loop as a systemd unit, the exact
   milestone title as one argument. When the system unit `claude-build-serial@.service` from
   sekond/claude-config is installed (it runs as the owner; see "Deny rules" for what it hides) and
   the repository is `~/repos/<repo>`, it writes `MILESTONE="<title>"` to
   `~/.config/claude-build/<repo>.env` and runs `systemctl start claude-build-serial@<repo>`, no sudo
   (the unit sets TMPDIR and CLAUDE_CODE_TMPDIR on disk, MemoryMax=3G, MemorySwapMax=512M,
   TasksMax=1024, Restart=no); a
   title with `"`, `\` or a line break is refused, since the env file cannot carry it unchanged.
   Otherwise it uses the documented `systemd-run --user` command (section "The serial loop": unit
   `claude-build-serial-<repo>`, TMPDIR and CLAUDE_CODE_TMPDIR on disk, no memory or task limits,
   nothing hidden) and says so. A council report that arrives after the `go` is shown as information only.
5. **The loop.** One issue at a time, blockers first: worker, integration branch merged in, generated
   files and affected tests, CI (`required_checks`), up to two fresh reviews, squash-merge pinned to
   the approved head. Anything else labels the issue `blocked` with the reason; its dependents wait.
   At the end one `### Build summary` comment on the `Build: <milestone>` tracking issue.

   Secrets: before an issue's first session the loop reads each name on its `Needs: env:NAME` lines
   (several per line, separated by commas, semicolons or spaces)
   from its own environment, else from the main checkout's `.env` (the repository root, never the
   build worktree; `KEY=value` lines, `export`, quotes and `#` comments, parsed, never executed). A
   name found in neither blocks the issue with "needs NAME, which is not in .env on the build machine"
   before any session is spent; the run goes on. The issue's worker and reviewer sessions and the
   loop's `generated_check` and `verify_affected` for it get exactly the named variables added to their
   environment, nothing else from `.env`; the next issue does not get them. Every value handed over,
   whatever its length, is masked as `[redacted]` (as are `.env` values of 6 characters or more) in the
   comments, the summary, the loop's log lines, the retry prompts and each session's log once it ended;
   `.build/logs/command.log` and a running session's log are not. Masking is exact text: URL-encoded or base64 forms of a value are not masked, and the log of a session that is still running is unmasked on disk until the session ends. An issue that names nothing runs as
   before.
6. **The report.** `/build` stays as the build's chat: a background wait on
   `systemctl [--user] is-active <unit>` (`--user` only for the `systemd-run` one), re-armed when the wait itself times out; then it reads the
   summary and reports what merged, what is blocked and why, what waits, and tries one push
   notification. The report in the chat is the notification; a push may not arrive.
7. **Blocked issues.** The owner fixes or answers on the issue, swaps `blocked` for `ready`, and
   says so; `/build` starts the same unit again, and the loop continues from GitHub's state.

The loop's limits: a worker's `[question]` blocks its issue (nobody answers during the build);
follow-ups a reviewer files are not built in the same run; at most two review rounds; a red
required check gets one worker retry. There is no roadmap of chained milestones, no contract
page or `agree` step, no task manager, demo, automatic retro, merge council or autostart by a
second Unix user. Follow a running build with `journalctl -u claude-build-serial@<repo> -f`
(the installed system unit; the owner reads the system journal through the `adm` group) or
`journalctl --user -u claude-build-serial-<repo> -f` (the `systemd-run` one) and the session logs in `<repo>/.build/logs/`; `/status` reads both, and
`scripts/build.py status` where the old dispatcher still runs.

**Notices (#256).** The loop tells the owner when it blocks an issue (the issue, the reason's first
line, the link) and when a run ends (the summary's counts line, the link to the summary comment).
Each is one `ship-kit-monitor` line in the unit's journal: an `alert`, `critical`, with `waits_owner`
and no `key`, which the build monitor chat (`/sekond-code:build-monitor`, which reads the owner's
`claude-build*` units) relays and pushes to the owner's phone through the Claude app, at night too.
A machine may also run a command for each notice: one line in `~/.config/claude-build/notify_cmd`
(per machine; `/build` rewrites the unit's `<repo>.env` at every start, so it does not go there),
or `NOTIFY_CMD` in the loop's own environment, which wins. The loop runs it with the text and the
link on stdin, its output to `.build/logs/notify.log`, for at most 30 seconds; a failing or hanging
command is logged and its process group killed, and it never stops the run. The loop reads the
hook once at the start and takes `NOTIFY_CMD` out of its environment, so no worker or reviewer
session sees it. GitHub mentions do not work for this: the loop posts as
the owner, and GitHub does not notify anyone of their own comments.

**The sections below, up to "The serial loop", describe the old dispatcher (`scripts/build.py`).**
`/build` no longer starts it; it and its sections are removed with #233.

One `/build` handles any development request — a new app, a feature, an improvement, a fix — and sizes it itself (small: one milestone; feature: `name 1, name 2 …`; big: `vN`). For existing code it maps the touched modules first and writes a change PRD (current behaviour, change, must not break, data). From anywhere, `/dev <repo> <request>` (skill-kit) finds the repository, prepares it if needed and runs `/build` there. One `/build` is a roadmap: the orchestrator cuts the spec into milestones, each a usable
phase with a goal and a "done when", and the dispatcher builds them in order, closing each
milestone it finishes. The owner says two words, both off the critical path:
`go` on the spec, `go` on `/ship`. Everything between them runs without a human, and what
cannot be settled without one is parked with a reason instead of a question.

## Roles

*Old dispatcher (`scripts/build.py`): `/build` no longer starts it; this section goes with #233.*

Five roles, one of them a script, plus the LLM council as an outside advisor at two gates and a
demo session at the end of each milestone. Only the dispatcher merges, and only a commit the
reviewer approved; only the task manager judges; only the dispatcher runs all the time. The council's members are set in the council's own
`config.py`; keep them to models from other vendors than the workers and the reviewer, and to an
odd number, so a split vote cannot tie.

![The autonomous build: the owner, the orchestrator, the LLM council, the dispatcher, the task manager, workers, the reviewer, GitHub, demo and retro, ship-kit and /ship, with the arrows between them](diagrams/build.svg)

Border encodes the role: solid for a Claude session, dashed for the council, grey for a script
or store, green for the owner's two words. The drawing is generated: change
`docs/diagrams/render_build_diagram.py` and rerun it, never the SVG by hand.

| Role | Runs | Owns | Never |
|---|---|---|---|
| Owner | twice | `go` on the spec, `go` on `/ship`, unparking | approving plans, merging |
| Orchestrator | at the start, in the owner's session | PRD, decomposition into issues with `Blocked by:` and one area label each | code, polling |
| Dispatcher | always, as a user service | queue order, area exclusivity, spawning, timeouts, signals, pause, digest, the merge of an approved commit whose checks are green | judgement |
| Task manager | on events, resumed within a milestone; fresh per milestone with a carried summary | answers from the PRD, redirects, retries with guidance, merge-with-follow-ups, splits, parks | code, merging, asking the owner |
| Workers | per issue, in a worktree | one issue → ready PR; `[question]` instead of guessing | merging, other issues, rebasing |
| Reviewer | per ready PR, fresh | verify Done-when boxes and tests; `**Approved.**` or `**Changes requested.**` with findings; file non-blocking findings as follow-ups | editing code, merging |

## The flow of one issue

*Old dispatcher (`scripts/build.py`): `/build` no longer starts it; this section goes with #233.*

```mermaid
stateDiagram-v2
    [*] --> ready: orchestrator files it
    ready --> ready: branch held by a worktree the dispatcher does not own (no slot used)
    ready --> agreed: dispatcher starts /agree<br/>(blockers closed, files and Serialise-with partners free, slot free)
    ready --> in_progress: already agreed, exempt, or no contract
    agreed --> in_progress: checks agreed (the written contract on a timeout), worker spawned
    in_progress --> own_checks: ready PR
    in_progress --> question: worker posts [question], label blocked
    question --> ready: task manager ANSWER (from the PRD, the issue, earlier decisions)
    question --> parked: task manager PARK
    in_progress --> in_progress: fail → retry once with log tail
    in_progress --> escalated: second failure
    own_checks --> parked: a file outside its contract
    own_checks --> in_progress: PR metadata or an agreed command fails<br/>(the dispatcher's send-back, no reviewer)
    own_checks --> escalated: send-back rounds exhausted (the dispatcher's count too)
    own_checks --> checks_wait: passed
    checks_wait --> in_review: review_during_checks (default):<br/>at once, the merge waits for green
    checks_wait --> in_progress: a check is red, first failing line<br/>(up to 3 times, no review round)
    checks_wait --> in_progress: the PR conflicts with main<br/>(the worker merges main; parked after 3)
    checks_wait --> in_review: checks green → reviewer<br/>(short review for a small follow-up)
    checks_wait --> in_review: a 4th red run, a billing refusal, no checks after the grace,<br/>or pending past merge_wait_min
    in_review --> approved: reviewer approves the head
    approved --> merged: checks green, dispatcher merges that commit
    approved --> own_checks: head moved (own checks again, then the checks wait)
    approved --> in_progress: a check is red after the approval
    approved --> parked: a billing refusal, checks pending past merge_wait_min,<br/>a required check not run, or the head moved a 4th time
    in_review --> in_progress: Changes requested, rounds converging
    in_review --> escalated: rounds exhausted
    escalated --> in_progress: RETRY with guidance
    escalated --> in_review: MERGE with one follow-up filed
    escalated --> split: SPLIT (parts filed, original closed)
    escalated --> parked: PARK
    merged --> [*]
    parked --> ready: owner removes blocked, adds ready
```

Two lines order issues, and they mean different things. `Blocked by: #N — uses <what>` is a
content dependency: the issue starts only after #N is merged, and while #N is parked it waits.
`Serialise with: #N` (or overlapping `Files:` lines, with `area_exclusive: files`) only keeps two issues from running side by
side: either may go first, and a park of one frees the other. `build.py check-plan <milestones>`
flags a `Blocked by` between issues with disjoint `Files:` lines that names no output (`— uses
<what>`); both lines count only at the start of a line. With `build.contract` on it also flags every
issue whose ```contract block the dispatcher would park it for. `/build`
runs it before the gate. In a measured Wattlas build, shared files written as hard blockers left
nine issues across three milestones waiting on one park.

A ready PR goes to its reviewer while its checks still run (`review_during_checks`, the default):
a review reads the diff, and only the merge needs green, so CI time no longer runs in series with
a send-back. A check that turns red goes back to the worker after the approval, with its first
failing line; that costs a review round (`review_rounds`), where with the wait before review it
cost none. While GitHub still reports the PR's mergeability as `UNKNOWN`, the dispatcher keeps
waiting (up to `checks_grace_min`), so a conflict is found before any reviewer starts. With
`review_during_checks: false` the PR waits for its checks before a reviewer starts, and a red
check goes straight back to the worker with its first failing line, without spending a review
round (three times at most; then the reviewer decides). The retro shows the wait as its own row, and the wait from approval to merge as another
("Waiting for checks before merge").
A small follow-up (from a review, or in `polish`; under 150 changed lines outside the generated
paths; off every risky path) gets a short review: Done-when list, checks, diff, no PRD.
A PR that conflicts with the integration branch goes straight back to its worker, which merges
the branch and resolves it: GitHub runs no `pull_request` checks on a conflicting PR, so waiting
would only run out `merge_wait_min`. After three such rounds the issue parks with the cause and the conflicting files. It spends no review round.

After every merge the dispatcher runs `build.verify_main` on the integration branch. When two or
more approved PRs are ready to merge in the same pass, their files are pairwise disjoint (the
contract's `files`, else the `Files:` line, else the PR's changed files; a folder covers what is in
it, a glob what it can match) and none is `Blocked by` or `Serialise with` another, they are a
batch: each is still squash-merged on its own approved head, one after another, but `verify_main`
runs once, after the last. Green: every PR of the batch counts as verified (a `batch_verified`
event lists the issues and holds the one run's minutes; the per-PR `merged` events hold none, so
the retro never counts the run twice). Red: no P0 yet. The dispatcher checks out each intermediate
merge commit in the `build-main` worktree, runs `verify_main` on it, and the first merge that
turns it red takes the usual red-main path alone (the P0 names that PR and issue; a `batch_bisected`
event records it). If the first is red, it is the first; a merge commit that cannot be checked out
ends the bisect, and the last PR of the batch is named. Once a member of the batch has merged, the
other approved PRs wait for a later pass, after the batch's check; before that (the batch's checks
may still run) they merge as usual, and if one of them turns the branch red, the rest of the pass
merges one by one. No merge lands on top of a check still owed. A PR with no known files, a P0 fix, any pass while a red-main P0 is open (the branch is
already red, and the fix's own check decides), or a pass with a single mergeable PR keeps today's
one-run-per-merge behaviour, as does `build.batch_verify: false`. The check stays owed in the state
file (`verify_owed.batch`) across a crash or a full-disk pause.

Non-blocking findings become one follow-up issue per feature PR. A later review round of the
same PR extends it while it has not started (`ready`); once it is being worked on, the new
points go into a new follow-up that names it. Points an open follow-up or `retro` issue already
covers are left out.

"Converging" means the reviewer's `Findings: N new, M carried over` line shows M = 0 and N
smaller than last time; such rounds continue up to `review_rounds_max`. Stagnating rounds
stop at `review_rounds` and go to the task manager.

## Watching workers while they run

*Old dispatcher (`scripts/build.py`): `/build` no longer starts it; this section goes with #233.*

Workers and reviewers stream their tool calls (`--output-format stream-json`; a readable `.txt`
sits beside each raw log). The dispatcher reads them live, records their turns, tokens and cost,
and for workers computes signals; a signal wakes the task manager with the last 20 tool calls.
Thresholds live in `build.watch` of `.ship-kit.yml`; `0` disables a signal.

| Signal | Default | Reads as |
|---|---|---|
| `repeat_commands` | 3 identical shell commands in a row | loop |
| `failed_tests` | 5 consecutive failing test runs | thrashing |
| `silent_min` | 10 minutes without a tool call | hung |
| `turns_pct` | 70 % of `max_turns` | about to be cut off |
| overlap | edits a file another live worker edits | conflict ahead |
| `slow_factor` | 2 × median duration of finished issues in the area | slow |
| `no_commit_min` | 30 minutes editing without a commit | not saving work |
| `heartbeat_min` | every 20 minutes, workers with no tool call since the last look | coarse look |

Verdicts on a signal: `WAIT` (one more timeout budget), `REDIRECT <guidance>` (stop the
session, restart it on the same branch with the guidance; pushed commits survive), `SPLIT`,
`PARK`. Each issue has `task_manager_actions` such verdicts before only `PARK` remains.


`slow` compares against the median of sessions in the same area that made their PR ready (at
least five), and with `build.required_checks` never fires before that check's latest successful
duration on the integration branch. `slow` and `silent` stay quiet while the worker waits on its
own test command, and once the session has made its PR ready (not in a send-back round, where the
PR was ready from the start).
## The build contract

*Old dispatcher (`scripts/build.py`): `/build` no longer starts it; this section goes with #233.*

One page per build, `docs/prd/<name>.contract.md` (`build.build_contract`), is what the owner
signs off. Its prose says what the build delivers milestone by milestone, what it does not, how
every change is checked and when it stops to ask. One fenced block, `build-contract`, says what
the build enforces: the milestones it covers by exact title, the paths it `may change` and the
paths it `never touches`. GitHub shows that block character for character, and the dispatcher
accepts it only if printing what it read gives back the same lines, so the owner reads exactly
what is enforced; `scripts/build.py check-contract` prints it, and the gate shows it beside the
page. No line of the page may start with `<` and no `<!--` may appear in it. `/build` shows the page in full; only the owner's `go` confirms it, and
`scripts/build.py confirm-contract` writes that under the page with a SHA-256 fingerprint of the
exact text.

The dispatcher starts new work on a milestone only while the page whose block names it is on the
integration branch, usable and confirmed for exactly its current text (read at most every
`build.contract_read_seconds`, 300 by default, so a change takes up to that long to hold new work;
the page is read afresh right before every merge). Otherwise nothing new starts, work in flight finishes and is checked against the last confirmed page, health opens a
`contract-<milestone>` alert, a tracking comment goes up per reason, and `start` refuses. A PR or a planned issue outside
`may change` or under `never touches` parks, checked when the worker finishes, when the approval
is first handled and once more right before the merge; the page enforces only its block, so the
generated paths (`build.contract_generated`) count only because the template lists them under
`may change`. A kit-protected file is allowed only to a planned issue that
names that exact file in its contract's `protected` and that the block lists by name under `may
change`. No build PR may change a `*.contract.md` page, in any milestone, and a PR too large to
list in full parks. Polish needs no page but is held to the `never touches` of every page;
milestones already under way before the rule need none.

What this guarantees, and what it does not. It guarantees that no work starts on a milestone
without a confirmed, unchanged page, and that nothing merges outside the last confirmed page (work
already running when a page changes may still merge, within it); that build PRs cannot change
the page or go outside it; and that a page written in good faith never fails open (a page the
dispatcher cannot read exactly is refused, not read loosely). The page's paths count from the
repository root (`*.pem` at the root, `**/*.pem` anywhere). The kit's own path lists keep
their looser matching where they act alone (issue `files`, `contract_protected`, and
`contract_generated` for issues outside a build contract); under a page, generated paths count
only as listed under `may change`, matched the page's way. It does not defend against the session that writes
the page: that session could also run `confirm-contract --owner-said-go` or push to the
integration branch itself. `/build` forbids both; branch protection on the integration branch
closes the direct push.

## Who starts a build

*Old dispatcher (`scripts/build.py`): `/build` no longer starts it; this section goes with #233.*

A build's sessions run with permission prompts off, so the dispatcher should run as a user with
no more rights than a build needs: no `docker` (root on most machines), no `sudo`, no access to
the owner's other data, and a GitHub login without the `workflow` scope. `build.py start`
refuses from root, a user in one of `build.privileged_groups` (docker, sudo, adm, lxd, wheel),
or one that can write the Docker socket or has a remote `DOCKER_HOST` (a heuristic for the usual
ways to root, not a proof) unless
`--as-privileged-user` is passed, which `/build` passes only when the owner explicitly asks; a
dispatcher already running as such a user logs a warning and goes on.

The owner manages the build user from their own account by running commands as it (a shell as
the build user, or one `git pull` in its clone). Where `sudo` asks the owner for a password, a
script or a session that does this blocks on it. To allow it without a password, and for the build
user only, add a file under `/etc/sudoers.d/` (edit it with `visudo -f`) with one line, the owner's
user name in place of `<owner>`:

```sudoers
<owner> ALL=(claude-build) NOPASSWD: ALL
```

This lets the owner act as the build user, never the reverse: the build user still has no `sudo`
at all. It also lets any session running as the owner act as the build user without asking, so add
it only where that is wanted (#199).

With `build.start: autostart` (it needs `build.build_contract`), nobody runs `start`: the build
user's timer runs `scripts/build.py autostart` in each of its clones. It first fast-forwards the
integration branch (Python bytecode a test run rewrote, `*.pyc` or `__pycache__/`, is put back
first, so it never counts as a local change; not while a build runs there, whatever the start mode, also while the
dispatcher unit restarts), and runs again as the new version if that changed `scripts/build.py`
(a kit update, a changed build config). Then it starts, or queues behind a running build,
the open milestones of every confirmed, usable build contract page, in the order of its block.
While any open milestone of the clone is stopped (by the owner with `build.py stop`, or by the
build itself, say on a red integration branch), it starts nothing at all, so no milestone jumps
a stop. A finished milestone counts again once one of its issues could be started (unparked, a
new follow-up, `ready` added later, or its blocker closed), the same rule a dispatcher uses at
boot; an issue that only waits on a parked blocker does not count; closed ones are passed over.
A milestone with open issues `in-progress` or `in-review` and no dispatcher of this clone on
them is held, never taken over: another clone may be building it, or a dead build left its labels,
and autostart cannot tell which (closed issues do not count, whatever label they kept). While a
milestone is held, nothing else starts in the clone either. From its second held run (a
dispatcher in its restart window is not held) it tells the owner: once on the milestone's tracking
issue, and through health's `held-<milestone>` alert; once nothing else runs it, the
owner sets those issues back to `ready` and autostart starts it. Autostart refuses to run without the
dispatcher's template unit, `claude-build@.service`: with it, a crashed dispatcher of the clone
restarts by itself and a reboot resumes it, and a stopped one is held by its stop, so a hold means
two clones met or the clone lost its state. In a repository set to `session` it only keeps the
clone up to date (from 1.31.2 on), so the PR that turns autostart on reaches it by itself; a clone
it cannot update is reported quietly there. The update holds `.build/lock`, so a dispatcher unit
starting meanwhile exits 1 and is restarted 60 s later. A `start` during the update waits for it
(seconds) instead of queueing behind what looks like a running build. A dispatcher unit that is
`active` but holds no lock yet counts as starting, so one that crashes at every start is still reported.
After three runs in a row with no dispatcher staying up (starts that do not take, or a dispatcher
unit stuck restarting) it writes one critical monitor alert. `/build` then ends at the merge of the
confirmed page. The build user installs, once, the template unit (claude-config's
`systemd/claude-build@.service`, as `~/.config/systemd/user/claude-build@.service`) and:

```ini
# ~/.config/systemd/user/claude-build-autostart.service
[Unit]
Description=Start confirmed ship-kit builds

[Service]
Type=oneshot
Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin
TimeoutStartSec=30min
# $$ is systemd's literal $, so the shell variable never depends on systemd's own expansion
ExecStart=/bin/sh -c 'for d in %h/repos/*/; do [ -f "$$d/scripts/build.py" ] && (cd "$$d" && timeout 10m python3 scripts/build.py autostart); done; true'

# ~/.config/systemd/user/claude-build-autostart.timer
[Timer]
OnBootSec=2min
OnUnitActiveSec=5min

[Install]
WantedBy=timers.target
```

then `systemctl --user daemon-reload && systemctl --user enable --now claude-build-autostart.timer`
(with lingering on, so it runs without a login).

Switching a repository from `session` to `autostart`: the owner first runs
`python3 scripts/build.py stop` in their own clone and `systemctl --user disable claude-build@<repo>`
(every earlier `start` enabled it), or two dispatchers build the same milestones from two clones.
Issues the stopped build left `in-progress` or `in-review` hold the milestone in the build
user's clone (health says so with a `held-<milestone>` alert): set them back to `ready` and autostart starts it.

To stop a build that autostart started, as the build user (with its user bus):

```bash
sudo -iu claude-build
export XDG_RUNTIME_DIR=/run/user/$(id -u)
cd ~/repos/<repo> && python3 scripts/build.py stop
```

`stop` fails if the dispatcher is still running afterwards. The stop is recorded on the
milestones, so neither a reboot nor the timer resumes it; `scripts/build.py start <milestones>`
there does, and clears every stop the owner made in that clone.

## The contract

*Old dispatcher (`scripts/build.py`): `/build` no longer starts it; this section goes with #233.*

Every planned issue carries a fenced `contract` block (`build.contract`; `P3`, `polish`, a P0 and
the label `no-contract` are exempt). Before any code, one short session (`/agree`, five minutes, one
round, `build.agree_before_code`) checks that each check really proves its Done-when box; on a
timeout the worker starts on the written one and the retro counts it.

| Field | The dispatcher |
|---|---|
| `checks` | refuses an issue without one per box; runs the `command` ones before a reviewer starts |
| `files`, `protected` | parks a PR outside its allowlist or touching `build.contract_protected`; where a confirmed build contract page applies, a file the task manager allowed in its answer to the worker's `[question]`, on the answer's `Allowed files:` line (exact paths), counts as listed when the page allows it and it is not protected (a `contract_widened` event and a comment record it; an unpark forgets it) |
| `test_job` | requires that job green on the merged commit |
| `risk: council` | asks the council; a merge without a verdict is flagged, not blocked |
| `required` | parks an approval that says `<check>: not checked` |
| `prd` | hands it to the task manager |
| `budget_min` | hard limit of the worker, extensions included (default `build.worker_max_min`) |

PR metadata (`Closes #N`, the changelog line) is linted before a reviewer starts. A contract only
binds what the dispatcher controls: a session holding a write token can still step around it.

## The roadmap

*Old dispatcher (`scripts/build.py`): `/build` no longer starts it; this section goes with #233.*

`ROADMAP.md` is the plan; GitHub milestones are the live status.

| | Where | Written by |
|---|---|---|
| The plan: milestones in order, goal, done-when, ✓ for finished ones | `ROADMAP.md` at the repository root | orchestrator, at every `/build` |
| Live status: progress per milestone, closed ones | `github.com/<owner>/<repo>/milestones` | the build itself |
| What is happening now inside the running milestone | the board on its `Build: <milestone>` issue | dispatcher, edited in place |

A milestone ends when every issue is merged or parked. A parked issue does not hold up the
next milestone; only issues that depend on it wait. A milestone whose issues are all merged
is closed together with its tracking issue, so "Closed" on the milestones page is the list
of what has been accomplished. `scripts/build.py start <m1> <m2> …` runs them in order; a
restart skips finished milestones. A `start` while a dispatcher runs queues the new milestones
after the running ones instead of restarting (`--restart` forces a restart).

A milestone whose open issues all wait on open issues of other milestones (directly, or through
an issue of its own that waits) is not started: no tracking issue, digest, retro or task-manager
turn for an empty pass. The end notice of the milestone just before it in the roadmap names it,
with every held milestone up to the next one that can start ("Not started, every open issue
waits: `audit 2` on `audit 1`: #1049 (parked)"), and either way one routine monitor alert, when it
is first held.
`build.py status` shows it, and the dispatcher goes on with the next milestone that can start
(polish included), looking at the waiting one again after each. Autostart starts it once one of
its issues could start. One issue with no blocker, one in flight, or one blocked only from inside
its milestone is enough for the milestone to start as before, and a milestone already under way
(a merge, an attempt, a park, a board) is never held: it runs to its end.

## Parks that are not the issue's fault

*Old dispatcher (`scripts/build.py`): `/build` no longer starts it; this section goes with #233.*

- An issue whose planned files (its contract block, or else its `Files:` line; not a P0) fall
  outside the build contract parks before any worker starts, with no attempt used; in polish, only
  the pages' `never touches` counts, as at the merge. `/review` files a follow-up
  that needs such files without `ready`, marked `Outside the build contract: <paths>`.
- A data change ripples into generated outputs nobody can list in advance. Name them by family
  in `build.contract_generated` (`site/data/assistant_*.json`); `/build` writes them into the
  page's `may change`, where the page check looks for them. The issue-level check reads the list as
  rendered into `scripts/build.py`, so a change takes effect after `bin/kit-update` re-renders it.
- An issue whose branch is checked out in another session's worktree (anything but the
  dispatcher's own `issue-N` and `review-N`) stays queued without taking a worker slot, and starts
  once that worktree lets go of it; a reviewer waits the same way. The owner hears it once after
  30 minutes. It is never parked.

## Standing rules

*Old dispatcher (`scripts/build.py`): `/build` no longer starts it; this section goes with #233.*

An owner's answer to a park often applies beyond that issue ("stored answers are regenerated by
`assistant-answers.yml`, never edited by hand"). When the owner answers on a parked issue and
unparks it, the dispatcher asks the task manager which part applies to later issues and builds,
and opens a PR adding those rules to `docs/agents/build-rules.md` (labels `chore`,
`no-changelog`, `Refs #N`). Only comments by someone GitHub says may push to the repository
count, and none of the build's own comments (sessions post under the owner's account; they are
told apart by `[question]`, `[answer]` and the build's other markers). One rules PR is open at a
time; later rules go onto it. The dispatcher merges it only while its head is the commit it
pushed, it changes nothing but that file, and its checks passed (no checks yet waits the grace
period); otherwise it comments on the PR and writes a critical monitor alert, once per state. A closed rules
PR is never reused: the next one starts from the integration branch. The file on the integration branch
is pasted into every worker and reviewer prompt, the reviewer sends back a PR that breaks a rule,
`/build` lists the rules the planned issues touch, and no build PR may change the file. Edit it by
hand to change or drop a rule.

Secrets only GitHub Actions has: `build.secret_workflows` maps each to the workflow that uses it
on a branch. An issue with `Needs: secret:NAME` gets `gh workflow run <file> --ref issue-N` in its
worker prompt; a worker that stops for such a secret is answered with that command and started
again once, instead of a park; a second stop parks as `environment: missing secret`. The branch's
code runs with the secret, so map only workflows meant to run on a branch; the command is given
only while the workflow exists on the integration branch and the branch's copy is the same.

## What reaches the owner

*Old dispatcher (`scripts/build.py`): `/build` no longer starts it; this section goes with #233.*

- the gate at the start (`go`)
- the status board: one comment on the `Build: <slug>` tracking issue, edited in place while
  the build runs — every issue's state, live workers with elapsed time and last action, the
  task manager's decisions; no notification noise
- a closing comment when a milestone ends (🏁 complete, or ⏸ with what is parked or waiting) with how to try the result (`try_it`) and `/ship` to release it
- one-line comments on merges and parks (`progress_notify`) on the tracking issue, such as
  "✓ #9 merged (PR #20) — 7 of 11 done"
- monitor lines for the owner's monitor chat (see Health and the monitor chat): the only path
  from the build to the owner's phone
- the sessions themselves, on demand: the board lists `claude --resume <id>` for every
  worker (live or last) and for the task manager; run it in the repo on the homeserver to
  read a worker's full transcript or to ask the task manager why it decided something.
  Headless sessions do not appear in the app's session list, but they can be reopened.
- `/status` in the repo's own session prints the board
- a park: label `blocked` on the issue, a comment with the reason and the task manager's note,
  the PR's `Known gaps` and the first failing line of a red check. A park for a key or secret the
  build host lacks says `environment: missing secret <NAME>` (or `env`), not a question
- the digest on the `Build: <slug>` tracking issue, written by the task manager: merged,
  parked, open, and the decisions it took. The issues are read again when it is
  written; an issue in none of merged, parked or open is listed under **Unaccounted** with its
  state, so a merge that lands late cannot vanish from it. Open issues whose
  `Blocked by` names a parked issue or one closed as not planned are listed under **Blocked by a
  parked or closed issue** with the blocker's number. When `docs/prd/<name>.council.md` exists, the
  digest and the retro carry `Council: REVISE (3 of 3) → N fixed, M rejected, K for the owner`,
  counted from its `## Orchestrator response` section (`fixed:`, `rejected because:`,
  `left for the owner:` lines, or list items below them); a REVISE without that section reads
  `unanswered`
- `/ship`

The dispatcher exits 0 when a build finishes or is stopped, so a stopped build waits for
`scripts/build.py start`. `Restart=on-failure` restarts it after any non-zero exit: a crash, or a
refusal at start (a deploying workflow, another dispatcher holding the lock).

Nothing else. A usage limit pauses the build and resumes it; a reboot is survived through the
permanent service unit, `claude-build@<repo>`, which `start` enables (without it, by re-running
`scripts/build.py start <slug>`); a red
integration branch files a P0 that a worker takes, unless the task manager says stop.

## Health and the monitor chat

*Old dispatcher (`scripts/build.py`): `/build` no longer starts it; this section goes with #233.*

The build posts as the owner's own GitHub account, so GitHub notifies the owner of none of the
above. The owner follows builds in one place, a standing monitor chat, which reads lines the
build writes to the journal (the owner's account reads it through the `adm` group; it cannot
read the build user's home). Every line is `ship-kit-monitor ` followed by one JSON object with
`repo`, `kind`, `severity` (`critical` or `routine`), `t`, `text` and, where they apply,
`milestone`, `issue`, `pr`, `url`, `key`, `command`, `waits_owner` and, on a `retro` line, `refs`
(the issues its lessons name). The text is the build's own
sentence: no line carries text from a session's transcript or tool calls.

- **The dispatcher** writes `merged`, `parked`, `paused`, `finished` and `retro` lines as they
  happen. It also writes `.build/heartbeat.json` on every pass (and during long calls) and
  `.build/status.json` with each board edit: every issue's state and since when, the live
  sessions with minutes and cost so far, the PRs waiting for checks. For an event the owner
  must hear and health cannot see, it writes one `alert` line with no `key` (nothing to clear
  later): a council BLOCK after a merge, a risky PR merged without a council verdict, a council
  check that gave up, a rules PR left to the owner, and an issue waiting 30 minutes for a branch
  another worktree holds (all critical and waiting for the owner, so the night rule never holds
  a one-shot line), and a milestone not started because every open issue waits (routine).
  `autostart` writes one when its dispatcher does not come up three runs in a row, or the unit
  template is missing (critical, waiting for the owner).
  A milestone that ends with open issues that cannot start (blocked, or missing the `ready`
  label) gets one critical alert waiting for the owner beside its `finished` line.
- **`scripts/build.py health`** checks the clone from outside the dispatcher, so it works when
  the dispatcher is dead. The build user's timer runs it after `autostart` every 5 minutes. A
  clone in `build.start: session` has no timer, so health does not run for it. It
  writes one `alert` line when a finding opens, one `cleared` line when it ends, and one
  `status` line every run (the latest status record and the open alerts). Open alerts live in
  `.build/alerts.json`, show on the board under **Health**, and are recorded as `alert` and
  `alert_cleared` events for the retro.

| Finding | Severity | When |
|---|---|---|
| `dead` | critical | work in flight and no dispatcher for `health.dead_min` (4) minutes |
| `held-<milestone>` | critical, waits for the owner | autostart holds a milestone whose issues are in flight without a dispatcher, also one on no roadmap of this clone |
| `parked-<milestone>` | critical, waits for the owner | a milestone ended with open parked issues and no dispatcher runs |
| `contract-<milestone>` | critical, waits for the owner | the build contract is missing or changed since the owner's `go`, so no new work starts, also before the milestone's first event |
| `stopped-<milestone>` | critical, waits for the owner | the build stopped a milestone that is still open (a red or unverifiable integration branch, say), so nothing in the repository starts; not for a stop the owner made |
| `autostart-blocked` | critical, waits for the owner | autostart has not been able to update the clone for 15 minutes (not on the integration branch, a local change, no fetch), so nothing starts or resumes |
| `stuck` | critical | the dispatcher runs but has shown no life for `health.stuck_min` (10) minutes |
| `checks-<issue>` | critical | a PR has waited `health.checks_min` (10) minutes with a required check (or, with none configured, any check) not started, or a check queued with no runner taking it; says when the PR conflicts with its base |
| `disk`, `tmp` | critical | the build's disk is low (`min_free_mb`), or `/tmp` below `health.tmp_free_pct` (10) % free |
| `gh-login`, `claude-login` | critical, waits for the owner | the build user's `gh` or Claude login fails (checked against an unauthenticated request to GitHub, so an outage is not counted as one) |
| `claude-login-expiring` | routine | the Claude login ends within `health.login_days` (2) days |
| `gap-…` | routine | a setup gap: a skill the configuration needs, no session token |

When a check cannot run (GitHub or the network fails), its alert stays as it was: neither
cleared nor opened again. A park reaches the monitor line and the status record by its cause
only; the reason itself is on the issue.

The build side only states severity. When to push, the night rule and the hourly repeat belong
to the monitor chat.

## The LLM council

*The spec gate below still holds: `/build` asks the council once per milestone, on request. The risky-merge gate and everything about merges belong to the old dispatcher; the serial loop never asks the council.*

For a risky merge the council gets a context file beside the diff: the integration branch head
the PR lands on, its `Blocked by:` issues and whether they are merged already, the files it
changes outside the risky paths, and the test files it touches; the risky diff gets what is left
of a 150 000-character budget. The retro counts BLOCKs that were upheld (the PR was sent back
afterwards) and those the reviewer overruled and merged; a high share overruled points at
missing context, not at good code.

A self-hosted [karpathy/llm-council](https://github.com/karpathy/llm-council): several models
from different vendors answer the same question on their own, rank each other's answers
anonymously, and a chairman model writes the verdict. `scripts/council.py` sends one
question plus files to its HTTP API (`LLM_COUNCIL_URL`) and prints the verdict, the
synthesis, the ranking and every dissenting member.

It is a brake, not a motor: slow (minutes) and paid per call, so it runs at two gates only.

| Gate | Switch | Who asks | What happens with the verdict |
|---|---|---|---|
| The plan, before the owner's `go` | `council.spec` | orchestrator (`/build`) | fixes the right points, answers the rest in `docs/prd/<name>.council.md`, names what is left in the gate |
| A risky merge | `council.risky_merge` | dispatcher, in the background, when the PR is ready | the reviewer reads the verdict if it is there and verifies `BLOCK` points; a merge without one is flagged to the owner; a `BLOCK` that arrives before the merge starts another review, after the merge it files an issue and notifies the owner |

Risky means the PR touches `council.risky_paths` or carries the label `risky`. The council
never decides alone: the owner still says `go`, the reviewer still decides on the PR, and an
unreachable council does not hold a merge. The PRD and diffs leave the machine for
OpenRouter and the model vendors.

## How it looks and how it reads

*Old dispatcher (`scripts/build.py`): `/build` no longer starts it; this section goes with #233.*

Tests prove a feature works; they do not catch a generic, template-looking screen or text that
reads as generated. Two skills from outside the kit do that, each at three points.

| | Design (`build.design`, impeccable) | Copy (`build.humanize`, the account's `humanizer:humanizer`) |
|---|---|---|
| Before `go` | `/build` writes `PRODUCT.md` with the owner via `/impeccable teach` (and `DESIGN.md` via `/impeccable document` when screens exist) when the build touches UI | — |
| Worker | follows `PRODUCT.md` and `DESIGN.md`; the impeccable hooks run on its UI edits | rewrites the user-facing text it changed before the PR |
| Reviewer | `/impeccable audit` on the changed UI code; screenshots at 1280 and 390 px on its own port, `/impeccable critique` on them | review mode on the user-facing text in the diff |
| Milestone end | the demo adds a three-line look verdict under its screenshots | the demo comment and `/ship`'s release notes get a rewrite pass |

A broken layout, unreadable contrast, a keyboard trap, or a tell in prominent UI text (or an
untrue claim) blocks the merge; everything else, including generic design, goes to `polish`.
When a skill is missing on the build machine, the dispatcher says so once at start, and the
reviewer writes `design: not checked` or `copy: not checked` instead of guessing.

## The retro

*Old dispatcher (`scripts/build.py`): `/build` no longer starts it; this section goes with #233.*

`scripts/build.py stats [<milestone>] [--since <time>] [--json]` prints the build's numbers from
the event record: each issue's lead time by holder (worker, review, checks, parked, other),
minutes by number of live sessions, idle gaps, and a table per role with sessions, calls, active
minutes, turns and cost. Costs are per-call deltas of each session's running total. The retro
quotes these tables and GitHub's own count of the milestone.

When a milestone ends, the dispatcher posts `### Retro — <milestone>` on its tracking issue
(and saves it as `.build/retro-<milestone>.md`). The numbers come from its own event record
(`.build/events-<milestone>.jsonl`), no model involved: time per issue split into worker,
reviewer and waiting; the share merged on the first review; every send-back with its first
finding, the reviewer's apart from the dispatcher's own checks (PR metadata, agreed commands, red
checks after the approval, a refused merge), which cost no reviewer session; parks by cause; pauses; the health alerts with how long each was open; task-manager decisions; the slowest issues.
A table sets the headline numbers (wall clock, merged, parked, median lead, send-backs, first-pass
merges, cost, critical alerts) beside those of the previous milestone (the one before it on the roadmap; never `polish`).
`scripts/build.py retro [<milestone>]` prints them at any time.

The task manager, who saw every event, then writes at most five lessons: what happened, the
cause, one concrete proposal, and whether it belongs to this repository or to the build
system. Proposals are filed as issues labelled `retro`, never `ready` — here, or in
`retro.kit_repo` for the build system, where a lesson seen again is added as a comment to
the existing issue instead of a duplicate. The owner decides which ones are built.
For every critical health alert it makes a proposal that would have prevented it, or says why
none is needed.

A milestone that ends without finishing (the dispatcher died, autostart holds it, a stop) gets a
retro too, once its work has been quiet for `retro.bad_end_min` (60) minutes with no dispatcher and
none starting. `scripts/build.py health` starts it as its own user unit, `claude-build-retro-<repo>`,
which takes `.build/lock` marked `retro`: no dispatcher starts meanwhile, and a `start` still starts
its unit; `build.py run` waits for the lock (up to `retro.ended_timeout_min` + 5 minutes) instead of
exiting, so the owner's `start` always ends in a running dispatcher. The retro writes only its own fields
of the state, gives the task manager one budget of `retro.ended_timeout_min` (10) minutes (no second
try), and posts `### Retro — <milestone> (ended: <how>)`. It does not count as the finish retro: a
later finish with no new merge still gets its own. Only work counts as activity: its own task-manager
call and health's alerts do not. Once per ending; `stop` ends a running retro too.

A privileged user (`privileged_groups`) never starts or runs one. A failed start (no `systemd-run`, the
lock held) sends one routine monitor line per ending, and `health` tries again at most once an hour.
The unit gets `PATH`, `HOME` and, when set, `TMPDIR` and `CLAUDE_CODE_TMPDIR`. An ending whose last work is
older than `retro.bad_end_max_days` (7) gets no retro, so a rollout does not retro old milestones.

## The serial loop (build_serial.py)

`scripts/build_serial.py <milestone>` builds one milestone, one issue at a time, under the account
that runs it. It is rendered into every repository next to `build.py`, which it will replace once it
has built a real milestone; since 1.56.0 `/build` starts it ("How a build runs now" above). It has no task manager, signals,
council, contract, retro, roadmap, autostart or health. It is about 930 lines, formatted for reading
(lines of at most 110 characters, no packed one-liners); `tests/test_sync.py` keeps it under 950.

- **Start.** It refuses to start (exit 2, nothing changed) when `required_checks` is empty: a head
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
- **Order.** The milestone's open issues, blockers first (`Blocked by #N`), then by number. Each
  issue's state and labels are read again just before its turn, so an issue closed or labelled
  `blocked` by hand during the run gets no session. An issue whose PR is already merged (by an
  earlier run, late by GitHub, or by the owner by hand) is finished first: no flow label, closed,
  counted as merged, `blocked` label or not. Any other issue labelled `blocked` is skipped and
  reported as blocked. One whose blocker is blocked or waiting is skipped without a label or comment
  and listed as "waiting for #N"; after the owner fixes the root and starts the loop again, it builds
  with no relabelling. A blocker missing from the listing is looked up by number: one in this
  milestone means the listing lagged, so the loop lists again and builds the blocker first (or waits,
  unlabelled, while it is still not listed; a listing that fails counts as unchanged); one gh reports
  as not existing blocks the issue ("#N does not exist"); one whose state cannot be read for any other
  reason means "waiting for #N (state unknown)", never closed. An issue whose own state cannot be read waits the same way. One whose
  blocker is open outside the milestone (the reason names the blocker's milestone or "no milestone"),
  or in a cycle, is blocked without a session.
- **Worktree.** One, `.claude/worktrees/build`, put on `issue-N` exactly as on origin (a new branch
  starts at the integration branch). The main checkout is never checked out or pulled. A stale
  `index.lock` in the worktree (a git killed mid-operation) is removed before each issue unless a git
  process is working in the worktree.
- **Worker.** `/issue N --orchestrated`. A worker that sets `blocked` itself (its `[question]`)
  leaves the issue blocked. Otherwise the loop needs a ready PR against the integration branch, merges
  the integration branch into the branch, runs `generated_check` and commits what it rebuilds, runs
  `verify_affected` with the changed paths, pushes, and waits for `required_checks` (at most
  `serial_check_wait_min`, 30). A read of the checks that fails even after its retries counts as
  pending until that deadline; checks still unreadable then block the issue with gh's last error and
  no second session, which could not make GitHub answer (#250). Checks still pending at that deadline,
  usually queued behind another run on the one runner, get one more wait on the same head and no new
  session; still pending after it, the issue blocks (#253). When anything else fails, the worker gets one more session with the
  problem and the end of its log; for a red check also what CI reported: the failing job and step and
  the last 40 lines of `gh run view --job <id> --log-failed` (the job id from the check run's details
  URL, so it is readable while other jobs of the run still run), redacted before it is cut, bytes that
  are not UTF-8 replaced, introduced as CI's output to read, not instructions, in a `~~~` fence that no
  log line can close (a run of three or more `~` in the log is shortened); left out when it cannot be
  read within 60 s.
- **Review.** A fresh `/review PR` session after the checks are green. Only a verdict that this
  session posts on the PR's current head counts: an approval of an older head, or one posted before
  the session started (an earlier run's included), does not. A send-back starts the worker again with
  the findings, then the same preparation and checks. At most `serial_review_rounds` (2) reviews per
  issue and run; a review without a verdict counts too. Reviews are read across every page.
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
  of the last session's log, values from `.env` redacted.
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
  unconfirmed when there are any), then per issue its result, minutes, review rounds, CI runs, and the permission denials: the length of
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
  reports as the session's error. Limits `worker_timeout_min` and `reviewer_timeout_min`. Each session
  runs in its own process group, killed as a whole on a timeout, when the session ends (what it left
  running), and when the loop gets SIGTERM or SIGINT. One log per session in
  `.build/logs/<worker|reviewer>-<N>.<k>.log`; plain `[build] #N: …` lines on stdout.
- **State.** GitHub only. A rerun finds each issue's PR by its branch and continues: a sent-back PR
  goes to the worker with the last findings, a ready PR without a verdict from this run is prepared
  and reviewed without a worker session, a merged one is finished. No issue gets a second PR; one whose
  PR was closed unmerged stays blocked.

It reads `worker_model`, `reviewer_model`, `max_turns`, `max_budget_usd`, `worker_timeout_min`,
`reviewer_timeout_min`, `required_checks` (required), `serial_check_wait_min` (default 30),
`generated_check`, `verify_affected` and `serial_review_rounds` (default 2). It does not read the
dispatcher's `review_rounds`, `review_rounds_max` (6) or `check_timeout_min`, so a repository that
tunes the dispatcher does not change the loop.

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
runs as the owner (`User=`) and hides, with `InaccessiblePaths=` and `PrivateTmp=`:
`/run/docker.sock` and the LXD installer socket and data (the owner is in `docker` and `lxd`, each
root on the machine), `~/server`, `/run/user/<uid>` (the owner's user manager, through which
`systemd-run --user` would start an unconfined process), the `rc` tmux server's socket in `/tmp`, and
`~/.ssh` (ssh to the owner's own account); `NoNewPrivileges=yes` makes sudo refuse; the
claude-config checkout and `~/.config/systemd`, which a root install step trusts, are read-only.
Those paths stay hidden from every process the build starts, however the command is written: Docker
fails at the socket ("permission denied while trying to connect to the docker API"), `~/server` with
"Permission denied", and no deny rule is counted. Not covered: the build still runs as the owner and
can write the owner's other files (shell start-up files, Claude's settings), which take effect in the
owner's next session; it is not a sandbox. Untested: whether a hidden socket stays hidden when its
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
Docker, LXD, `~/server`, `~/.ssh`, the owner's user manager and the `rc` tmux server (see "Deny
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

*Mostly the old dispatcher's keys (`scripts/build.py`); the keys the serial loop reads are listed at the end of "The serial loop".*

```yaml
build:
  workers: 3
  verify_main: python -m pytest -q     # on the integration branch after each merge
  generated_check: ""         # rebuilds generated files, fails when the tree changed: workers run it before ready
  verify_affected: ""         # `<cmd> <changed paths>`: the tests that cover them; an orchestrated worker's gate instead of verify_command
  max_budget_usd: 25          # build_serial.py: --max-budget-usd of one worker or reviewer session
  serial_review_rounds: 2     # build_serial.py: fresh reviews per issue and run (not review_rounds_max)
  serial_check_wait_min: 30   # build_serial.py: how long it waits for required_checks on a head (not check_timeout_min)
  required_checks: []         # job names that must pass on the approved commit; [] = every check that ran,
                              # and then a skipped test job or a commit with no checks still merges: set this
                              # (build_serial.py refuses to start without it)
  batch_verify: true          # 2+ approved PRs with disjoint files merging in one pass share one verify_main run; false = one per merge
  merge_wait_min: 45          # how long an approved PR waits for its checks before it is parked
  review_during_checks: true  # the reviewer starts while checks run; false: it waits for them first
  secret_workflows: {}        # GEMINI_API_KEY: refresh-data.yml — a secret only Actions has -> the workflow that uses it on a branch
  checks_grace_min: 3         # with no checks on the commit yet: how long to wait for one to appear
  keep_logs_milestones: 5     # raw session logs in .build/logs/ kept for the last N milestones ...
  keep_logs_days: 14          # ... or the last N days, whichever keeps more (pruned when a milestone finishes)
  health: {enabled: true, dead_min: 4, stuck_min: 10, checks_min: 10, tmp_free_pct: 10, login_days: 2}   # see Health and the monitor chat
  worker_model: claude-sonnet-5-5
  reviewer_model: claude-opus-5-5
  task_manager: true
  task_manager_model: claude-opus-5-5
  task_manager_light_model: claude-haiku-5-5   # first look at signal/heartbeat events; "" = always the full session
  task_manager_actions: 2
  review_rounds: 2
  review_rounds_max: 6
  area_exclusive: files       # files: parallel unless Files: lines overlap (area as fallback) | true: one per area | false
  allow_main_deploy: false
  progress_notify: merges     # merges | parks | none
  council:                    # the LLM council: a brake at two gates, never per task
    spec: false               # review PRD + roadmap + issues before the owner's `go`
    risky_merge: false        # a verdict before merging a PR that touches risky_paths (or label `risky`)
    risky_paths: []           # globs
    url: ""                   # default $LLM_COUNCIL_URL
    timeout_min: 25
  review_tests: affected      # reviewer runs affected tests when CI ran the full suite green | full
  followups: polish           # reviewer follow-ups: own milestone `polish`, built after the roadmap | same
  host_sessions: 4            # sessions of all builds on this machine before new workers wait (one usage budget); 0 = off
                              # a verify run counts while it runs; CI jobs on the same machine do not
  max_reviewers: 2            # reviewers of this build at once; the rest wait for a slot; 0 = no cap
  reviewer_model_p3: claude-sonnet-5-5   # reviewer for P3 and polish issues; "" = the normal one
  demo: true                  # screenshots of the Done-when outcomes on the tracking issue when a milestone completes
  design: true                # impeccable: PRODUCT.md/DESIGN.md at the gate, audit and critique of UI PRs, a look verdict in the demo
  humanize: true              # the humanizer (claude.ai account plugin) on user-facing text: workers, reviewer, demo, /ship notes
  ui_paths: ["**/*.html", "**/*.css", "**/*.tsx", "…"]   # what counts as UI for `design`
  retro:                      # lessons learned when a milestone ends
    enabled: true
    kit_repo: sekond/ship-kit # where proposals for the build system are filed (label `retro`)
    file_issues: true
  min_free_mb: 500            # pause (not park) when the repo or temp folders have less free space
  disk_pause_minutes: 15
  try_it: ""                  # how to run the result; shown in ROADMAP.md and the end notice
  watch:
    repeat_commands: 3
    failed_tests: 5
    silent_min: 10
    turns_pct: 70
    slow_factor: 2.0
    no_commit_min: 30
    heartbeat_min: 20
```

## Who holds what

*Old dispatcher (`scripts/build.py`): `/build` no longer starts it; this section goes with #233.*

| Process | GitHub | Environment |
|---|---|---|
| Dispatcher | the token `gh` is logged in with | its own, and the repository's `.env` to check `Needs:` |
| Worker, reviewer | `~/.config/claude-build/session_token-<repo>` or `session_token`, as `GH_TOKEN`; without one, the dispatcher's | `build.session_env` plus what the issue names with `Needs: env:…` |
| `verify_main`, demo | as above | `build.session_env` plus every `Needs: env:…` of the milestone |
| Task manager | as above | `build.session_env` |

`build.session_env` in a repository adds to the defaults, and reads the dispatcher's environment only;
a value that lives in `.env` reaches a session through `Needs:`. With a session token, retro proposals
for the kit go through the dispatcher.

A session token is a fine-grained token for one repository without the Workflows permission, so
a session cannot change `.github/workflows` or reach another repository. As long as sessions run
as the same Unix user as the dispatcher they can read its `gh` login from disk: use a dedicated
user whose login is the narrow token. Sessions can still merge; only read-only sessions end that.

## Where things live

*Old dispatcher (`scripts/build.py`): `/build` no longer starts it; this section goes with #233.*

| | |
|---|---|
| `.ship-kit.yml` → `build:` | the configuration above |
| `scripts/build.py` | the dispatcher, rendered from the kit |
| `.claude/skills/{build,issue,review,task-manager,demo,agree}` | the instructions of the four model roles and the demo |
| `docs/prd/<slug>.md` | the spec, committed before the first worker starts |
| `.build/` | local scratch: `state-*.json`, `events-*.jsonl`, `retro-*.md`, `logs/` (one `.log` + `.txt` per session, `task-manager.*.log` per event, `dispatcher.log`). When a milestone finishes, session logs older than both `keep_logs_milestones` milestones and `keep_logs_days` days are removed; `dispatcher.log`, events, state and retro files stay |
| `.claude/worktrees/` | `issue-N`, `review-N`, `build-main` |

Follow a build: `journalctl --user -u claude-build-<repo> -f`, `scripts/build.py status`.
