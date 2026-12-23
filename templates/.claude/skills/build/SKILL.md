---
description: Plan one milestone of autonomous work (a new project or a multi-issue job) from request to PRD to issues, check that every issue can be built unattended, start the serial build loop after the owner's `go`, and stay as the build's chat until it reports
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

You plan one milestone, check it, start the serial build loop (`scripts/build_serial.py`) on the
owner's `go`, and stay in this chat until the loop has ended and you have reported what it did.
You never implement. One build is one milestone: its open issues are built one at a time, each by
a worker session, a fresh reviewer and CI, and merged only when the reviewer approved the head
and the required checks passed on it. A small change (one issue) is one `/issue` session instead.

## 1. Kit, name and existing code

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
  milestone or already closed; an issue blocked by an open issue elsewhere, or in a cycle, is
  blocked without a session.
- The first issue of a new repository is a **scaffold** (skeleton, storage, test harness,
  dependency file) that the others are blocked by.

Every PRD acceptance criterion appears in exactly one issue's Done-when list; only a part a later issue makes testable has its box there.

## 4. The advisor and the council — before the gate

**The advisor** (@@BUILD_ADVISOR@@). Unless it is off: once the issues are filed, fetch them (step 5's block
without its last line) and start one fresh agent that did not write the plan (Agent tool, `general-purpose`,
that model, not a fork). Give it paths, never your own view: the PRD, `.build/issues-<name>.json`,
`docs/agents/build-rules.md` and `PRODUCT.md` when present, and the code to check them against. It changes
nothing. It lists what the brief below asks for (its "Find what would make … it ignores" sentence), most
important first, each with what to change, `owner:` lines for what only the owner can decide, and nothing where
the plan is fine. It ends with two lines: `VERDICT: SOUND` or `VERDICT: REVISE`, then `COUNCIL: yes — <reason>`
or `COUNCIL: no — <reason>`: yes only when the plan touches money, auth or security, migrates or deletes stored
data, builds on a new external source, or has more than eight issues. One round: the corrected plan does not go
back to it. An agent that fails or ends without both lines: `Advisor not reached`, no second try, and the
council only on the owner's word. Write `docs/prd/<name>.advisor.md`: its answer, then `## Orchestrator
response`: per point `fixed: …` (in the PRD or the issues) or `rejected because: …`, and `left for the owner: …`
for its `owner:` lines and what changes scope (named in the gate). Commit it with the PRD.

**Deep review** (`build.code_review`: @@BUILD_CODE_REVIEW@@). When it is `flagged`, the advisor's brief also asks, before
its two last lines, for `DEEP: #<n> — <reason>` per issue whose code takes untrusted input, handles money, auth or
personal data, deletes or migrates stored data, or runs concurrently (`DEEP: none` when none does). Put
`Deep review: <reason>` as the last line of each named issue's body, replacing one already there
(`gh issue edit <n> --body-file`), drop it from issues no longer named, and list them in the advisor file. With the advisor off or not reached, no issue gets the line (#300).

**The council** runs when the advisor says `COUNCIL: yes` or the owner says `council`, never once the owner has
said no council (one already running finishes: show it in the chat, no `.council.md`, gate `not called`). Other
vendors' models answer and rank each other, and a chairman sums up; it has no part in the loop or in merges.
After the advisor's fixes, fetch the issues again (step 5's block without its last line) and start it in the
background (Bash timeout 2700000, 45 minutes; curl gives up at 40), then go on with the preflight:

```bash
cd "$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")"
URL="${LLM_COUNCIL_URL:-http://$(tailscale ip -4 2>/dev/null | head -1):3020}"
{ cat <<'BRIEF'
You review the plan of a software build before AI workers implement it unattended: one issue at a
time, blockers first, each to a PR that a fresh reviewer and CI must pass. Below are the PRD and the
issues; you cannot read the code, so judge this text. Find what would make the build fail or deliver
the wrong thing: gaps, contradictions, Done-when boxes no command could check, issues too large for one
session, a missing `Blocked by` where one issue needs another's output, secrets or sources the plan
does not name, and risks it ignores. Do not restate what is fine. List concrete points, most important
first, each with what to change. End with exactly one line: `VERDICT: SOUND` or `VERDICT: REVISE`.
BRIEF
  echo; echo '===== PRD ====='; cat docs/prd/<name>.md
  echo; echo '===== Issues ====='; cat .build/issues-<name>.json; } | jq -Rs '{content: .}' > .build/council-<name>.in.json
ID=$(curl -sf -m 30 -X POST "$URL/api/conversations" -H 'Content-Type: application/json' -d '{}' | jq -er .id) &&
  curl -sf -m 2400 -X POST "$URL/api/conversations/$ID/message" -H 'Content-Type: application/json' \
    -d @.build/council-<name>.in.json -o .build/council-<name>.part &&
  mv .build/council-<name>.part .build/council-<name>.json
```

The answer is JSON: `stage1` (each member's `model` and `response`), `stage3` (the chairman, also a member) and
`metadata.aggregate_rankings`. Read every member, then write `docs/prd/<name>.council.md` like the advisor's
file (the verdict, how many members agree, the chairman's points, dissent, `## Orchestrator response`), commit
it with the PRD and run the preflight (step 5) again. A curl that fails, times out or is denied: `Council not
reached`, no other route, and the owner decides. The council never holds up the `go`: a `go` while it runs
counts. A report after the `go` is shown in the chat and gets no `.council.md` (the PRD PR is merged; the JSON
stays in `.build/`); the loop keeps building, and the owner may stop the unit (step 7) if a point warrants it.

## 5. Preflight — before you ask for `go`

Run this in the main checkout, where the loop runs (`.env` and the rendered
`scripts/build_serial.py` are read from there). It prints names, never values:

```bash
cd "$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")"
mkdir -p .build && { test -f .build/.gitignore || echo '*' > .build/.gitignore; }
gh api "repos/@@REPO@@/issues?milestone=<milestone number>&state=open&per_page=100" \
  -q '[.[] | select(.pull_request | not) | {number, title, body}]' > .build/issues-<name>.json
python3 scripts/build_preflight.py .build/issues-<name>.json
```

It checks `required_checks`, every secret an issue names (by name, against `.env`), `Blocked by`
outside the milestone and cycles, and three gaps that blocked issues in the first real build (#255):
- an issue that changes a data file a builder writes names the `contract_generated` outputs;
- it lists that builder on `Files:` or writes "<builder> unchanged";
- a quoted string it removes or replaces, that a test of one of its pages asserts, comes with that
  test's name.

Fix the issue text, not the check. `build.preflight_ignore` lists data files that are rebuilt as a side
effect (a search index); `preflight_data_paths`, `preflight_builder_globs` and `preflight_test_paths`
override where it looks.

Then check, per issue, what the script cannot:

1. **Secrets.** Every secret the issue needs is named on its `Needs:` line and present in `.env`
   (the script above; it also flags names like `*_KEY` or `*_TOKEN` anywhere in the body). Read
   each issue for a secret it mentions in other words, too; a flagged name that is no secret (a
   `PRIMARY_KEY` column) is fine, say so in the gate. A missing one: name it and where it must go (`<repo>/.env` on this
   machine), and **do not ask for `go`** until the owner says it is there and the script passes.
   A secret reaches a worker only when the issue names it with `Needs: env:NAME` and it is in the
   repository's `.env`.
2. **Sources.** Every external source the issue builds on has its terms recorded in the
   repository (step 2).
3. **Checkable.** Every Done-when box names a command or a test that proves it.
4. **Blockers.** `Blocked by #N` lines only for real content dependencies, at the start of a
   line, and every #N exists (the script above: none outside the milestone still open, no cycle).
5. **Required checks.** `build.required_checks` is set (currently @@BUILD_REQUIRED_CHECKS@@; the
   loop refuses to start without it) and names a check that really runs on pull requests: a
   check-run name, which is the job's name, not the workflow's. Look at the head of the last merged
   code PR: `gh api repos/@@REPO@@/commits/<head sha>/check-runs -q '.check_runs[].name'` (a
   docs-only PR may skip a path-filtered job; in a new repository, read the workflow's jobs on
   `pull_request`). A change to it goes into `.ship-kit.yml` and reaches `scripts/build_serial.py`
   only after a re-render with the kit (`bin/kit-update <repo>` on the build machine).

## 6. The gate — the only question of the build

Commit the PRD (and `PRODUCT.md`, `DESIGN.md` when written) on
`chore/prd-<name>` and open its PR, no command waiting for a terminal. Switch the branch in a
command of its own (the branch guard judges a commit by the branch it starts on):
`git switch -c chore/prd-<name>` (a rerun before `go`: `git switch chore/prd-<name>`; after `go` the PRD is merged). Then:

```bash
git add docs/prd/<name>.md        # plus PRODUCT.md, DESIGN.md, docs/prd/<name>.{advisor,council}.md when written
git commit -m 'PRD: <name>' && git push -u origin chore/prd-<name>
cp .github/pull_request_template.md "$(git rev-parse --git-dir)/pr-body.md"
```

Fill that file in place as `/issue` does, keeping the headings: the `Closes #` line becomes
`Refs docs/prd/<name>.md` (no issue: the `no-issue` label carries the Issue link check); What
changed: the PRD of milestone `<title>` and its issues; Changelog line: `none` (label
`no-changelog`); Verification: the preflight's result; Deploy impact: `none`. Then:

```bash
gh pr create --base @@INTEGRATION_BRANCH@@ --head chore/prd-<name> --title 'PRD: <name>' \
  --body-file "$(git rev-parse --git-dir)/pr-body.md" --label docs,no-changelog,no-issue && rm "$(git rev-parse --git-dir)/pr-body.md"
```

A later correction is committed on the same branch and pushed: step 7 merges exactly the local
branch's head. Then print, in your reply:

```
Build <name>   milestone `<title>`   PRD PR #P

Issues    #a <title>; #b <title> (Blocked by #a); …   in build order
Checks    <n> Done-when boxes, each with its command
Needs     <NAME: in .env, …> — or: nothing;  sources: <name: terms recorded in …> — or: none
Required  @@BUILD_REQUIRED_CHECKS@@ — seen on PR #<k>
Kits      ship-kit <version>: <current | what kit-status said, and the owner's choice>
Advisor   <SOUND | REVISE> → <x> fixed, <y> rejected, <z> for you; council: <yes | no> — <its reason>   [or: not reached | off]
          deep review: #a, #c — or: none   [only when build.code_review is flagged]
Council   <SOUND | REVISE> (<k> of <n>) → <x> fixed, <y> rejected, <z> for you — or: still running | not reached | not called (say `council` to call it)
Workers   generated check: @@BUILD_GENERATED_CHECK@@; affected tests: @@BUILD_VERIFY_AFFECTED@@
Design    PRODUCT.md <written now with you | already there>, DESIGN.md <written | already there | after the first screens> — or: not needed, no UI   [only when build.design is on]
Try it    @@BUILD_TRY_IT@@ — once the milestone is merged; then `/ship` to release it
Limits    one issue at a time; a worker's question blocks its issue unless the advisor (when on) answers it, once; at most two reviews per issue
```

If the preflight found a problem, print it instead of asking for `go`, and say what the owner
must do. Otherwise say: "Reply `go` to start the build." Then stop and wait. Anything else is a
correction: redraft, run the preflight again, ask again. Only the owner's own `go` counts; never
assume it.

## 7. Start

On `go`, land the PRD first (the workers read it from `@@INTEGRATION_BRANCH@@`):

```bash
gh pr checks <P> --watch --fail-fast    # "no checks reported" is fine; a red check is not: stop
gh pr merge <P> --squash --match-head-commit "$(git rev-parse chore/prd-<name>)"
git switch @@INTEGRATION_BRANCH@@ && git pull -q --ff-only && git branch -D chore/prd-<name>  # else kit-update skips it
```

Then start the loop as a systemd unit, with the sessions' temporary files on disk, never on the
`/tmp` RAM disk, and the milestone's exact title as one argument (in single quotes; escape a `'`
in it as `'\''`). `<repo>` is the main checkout's folder name, which this prints first:

```bash
ROOT=$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)"); REPO=$(basename "$ROOT"); echo "$REPO"
systemctl is-active "claude-build-serial@$REPO"; systemctl --user is-active "claude-build-serial-$REPO" "claude-build-serial@$REPO"   # any active: a build runs
systemctl cat "claude-build-serial@$REPO.service" >/dev/null 2>&1 && [ "$ROOT" = "$HOME/repos/$REPO" ] \
  && echo "installed unit" || echo "no installed unit"
systemctl --user cat "claude-build-serial@$REPO.service" >/dev/null 2>&1 && echo "old user unit: never use it"
mkdir -p ~/.cache/tmp ~/.cache/claude-tmp ~/.config/claude-build
date -u +%Y-%m-%dT%H:%M:%SZ             # the start time: remember it for the report
```

If any unit is `active`, a build is running in this repository: do not start another (and do
not write its env file); wait for that one (step 8). Otherwise start exactly one of these:

- **Installed unit** (`claude-build-serial@<repo>`, a system unit from claude-config that runs as the
  owner: it runs `~/repos/<repo>` with TMPDIR, CLAUDE_CODE_TMPDIR, MemoryMax=3G and TasksMax=1024 set
  by itself, hides Docker, LXD, `~/server`, `~/.ssh`, the owner's user manager, the `rc` tmux
  server and the owner's other processes from everything the build starts, and refuses sudo; the build still runs as the owner,
  so this stops a command that slips past the deny rules, not a session that tries to get out; a
  polkit rule lets the owner start it without sudo). `SC` is empty. A title with
  a `"`, a `\` or a line break is refused here, because the env file's quoted value cannot carry
  it unchanged: tell the owner to rename the milestone, and start again.

  ```bash
  printf 'MILESTONE="%s"\n' '<exact milestone title>' > ~/.config/claude-build/<repo>.env
  systemctl start claude-build-serial@<repo>
  ```

- **No installed unit** (`claude-build-serial-<repo>`, `SC` is `--user`): say in one line that the
  build runs without the unit's memory and task limits and without its block on Docker, `~/server`
  and sudo, and that claude-config's `sudo bin/install-build-unit.sh` installs the unit. If the
  check printed `old user unit`, say that it is the unconfined unit from before and the same script
  replaces it. Then:

  ```bash
  ROOT=$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")
  systemd-run --user --collect --unit "claude-build-serial-$(basename "$ROOT")" --working-directory "$ROOT" \
    --setenv=PATH="$PATH" --setenv=TMPDIR="$HOME/.cache/tmp" \
    --setenv=CLAUDE_CODE_TMPDIR="$HOME/.cache/claude-tmp" python3 scripts/build_serial.py '<exact milestone title>'
  ```

From here on `<unit>` is the one you started and `<scope>` its `SC` (empty, or `--user`); every
later block names both:

```bash
UNIT='<unit>'; SC='<scope>'; systemctl $SC is-active "$UNIT"; journalctl $SC -u "$UNIT" -n 20 --no-pager
```

If it is not `active` right after the start, it has already ended: report its journal lines (a
refusal names its reason) and stop. Never start the loop any other way, and never with permission
checks switched off.

Tell the owner: the build has started, the tracking issue `Build: <title>` gets the summary at the
end, how to follow it live and how to stop it, and that you stay in this chat and report here when it
ends. Write those two commands out with the scope filled in, since the owner's shell has no `SC`:
`journalctl -u <unit> -f` and `systemctl stop <unit>` for the installed unit, `journalctl --user -u
<unit> -f` and `systemctl --user stop <unit>` for the fallback.

## 8. Stay until it ends, then report

Wait in the background (`run_in_background`, the longest timeout), so the owner can still talk to you:

```bash
UNIT='<unit>'; SC='<scope>'
while systemctl $SC is-active --quiet "$UNIT"; do sleep 60; done; echo "unit ended"
```

When it returns, run `systemctl $SC is-active "$UNIT"` once more: if the unit is still active, the wait itself
was stopped at its time limit; start the same wait again. Repeat until the unit has really ended. While it runs,
answer the owner from `journalctl $SC -u "$UNIT"` and the session logs in `<repo>/.build/logs/`; never touch
`.claude/worktrees/build` or push to an `issue-N` branch yourself.

When it has ended:

```bash
UNIT='<unit>'; SC='<scope>'
journalctl $SC -u "$UNIT" --since '<start time>' --no-pager | tail -40
T=$(gh issue list --state all --search 'in:title "Build: <title>"' --json number,title -q '.[] | select(.title == "Build: <title>") | .number')
gh api "repos/@@REPO@@/issues/$T/comments" --paginate \
  -q '.[] | select(.created_at > "<start time>") | select(.body | startswith("### Build summary")) | .body'
```

Use only a `### Build summary` comment created after this start: on a rerun the tracking issue still holds the
previous run's. Without one, the run did not finish: a refusal to start (exit 2 `build.required_checks` is
empty; 3 another run holds `.build/lock`; 4 the issue listing stayed incomplete, or reading the milestones or
the listing failed after its retries; 5 the milestone argument names no milestone or more than one; nothing was
changed), a crash, or a stop by signal n (exit 128+n). Report the journal's last lines and what they say.

Report in this chat, short. It is the notification: never push anything to the owner's phone.

- **Merged**: each issue and its PR.
- **Blocked**, and why: each issue with the first line of its reason (the full reason and the end
  of the session log are in the issue's comment), and what the owner can do.
- **Waiting**: issues that wait for a blocked one; they need nothing themselves.
- A run that ended at a usage limit says so: start it again after the reset.
- When everything merged: the Try it line, then `/ship` to release it.

## 9. Blocked issues and a restart

The owner fixes the cause or answers on the blocked issue, swaps `blocked` for `ready`, and tells you. Start the
same `<unit>` again as step 7 did (its check block, a new start time, the env file written again for the
installed unit; the PRD is merged already) and wait again (step 8). The loop continues from GitHub's state:
merged issues stay merged, an open PR is continued, never opened twice, and the issues that waited are built
once their blocker merges.

## What the loop does not do — say so when it matters

- A worker that cannot decide posts a `[question]`. The advisor (unless `build.advisor_model` is empty) answers
  it once per issue and run; anything else blocks the issue, which waits for the owner with its dependents.
- Follow-ups a reviewer files are not built in the same run; a later start of their milestone
  builds them.
- At most two reviews per issue and run (`build.serial_review_rounds`); a head still not approved
  after them is blocked with the last findings.
- A worker whose PR fails a required check, or misses `build.generated_check` or
  `build.verify_affected`, gets one retry with the problem; then the issue is blocked.
