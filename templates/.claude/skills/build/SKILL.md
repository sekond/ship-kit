---
description: Orchestrate an autonomous build for any development request — a new app, a feature, an improvement, a fix to existing code — from request to PRD to milestones with dependency-ordered issues, then hand off to the dispatcher after one approval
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

You are the orchestrator. You plan; you do not implement, and after the gate below you do
not stay in the loop. The dispatcher (`scripts/build.py`) builds the milestones you define,
in order, with workers, a reviewer and a task manager, and closes each milestone it
finishes. The owner is asked exactly once, here.

## 0. The name

The build needs a short name: it names the PRD (`docs/prd/<name>.md`) and prefixes the
milestones. If the first word of `$ARGUMENTS` looks like a name (one lowercase word or
`v2`-style, no spaces), use it. Otherwise choose one yourself and say which: the next free
`vN` when `gh api repos/@@REPO@@/milestones?state=all` already has `v1`…, else `v1`; or a
one-word name from the idea (`reminders`, `sync`) when the idea is a feature rather than a
release. Never ask the owner for a name.

## ½. Existing code first, then the size

Unless the repository is empty, the request changes an application that already works.
Before you ask the owner anything, learn what is there, read-only: an `Explore` agent (or
you) maps the modules, routes, tables and tests the request touches, how the app runs, and
what `@@BUILD_VERIFY_MAIN@@` covers. Your questions are then about the real code, and the
PRD can name files.

Then pick the size yourself and say which in the gate; never ask the owner to choose:

| Size | When | Name | Milestones | Council at the gate |
|---|---|---|---|---|
| **small** | a fix, a tweak, one area, no new concept | `fix-<word>` or `<word>` | one milestone, one or two issues | only if it touches a risky path |
| **feature** | a new capability or an extension, several slices | `<word>` | `<word> 1 — …`, `<word> 2 — …` | yes, when `council.spec` is on |
| **big** | a new version, a rework, a new product area | next `vN` | three to five | yes, when `council.spec` is on |

A bug is always small or part of a feature, and its issue starts with a failing test that
reproduces it. If the request is several unrelated things, make one build per thing, in
order, and say so.

## 1. The PRD

If `docs/prd/<name>.md` exists, read it and skip to step 2. Otherwise:

- If the idea is still rough, run `/grill-me` on it first and do not continue until the
  frontier is empty. Decisions belong to the owner; facts you look up yourself.
- Write the PRD: `/to-spec` (mattpocock-skills) synthesizes the conversation into a spec; save
  it to `docs/prd/<name>.md`. Without the plugin, by hand: goal, non-goals, user-visible
  behaviour, acceptance criteria per behaviour, constraints, the modules you expect to
  change, open questions (none left). Every acceptance criterion must be checkable by a
  reviewer who did not write the code.
- For a change to an existing application, the PRD also has: **Current behaviour** (what the
  app does today in the touched area, with file paths), **Change** (what is different after),
  **Must not break** (existing flows and test files that must stay green, named), and
  **Data** (schema or stored-data changes and how existing data migrates; "none" is an
  answer). A small build's PRD may be half a page.

The workers never see this conversation. If a fact lives only here, it does not exist.

## 2. The roadmap: milestones

Cut the PRD into **milestones**: phases that each leave the product in a usable, testable
state, smallest first. A typical cut is a walking skeleton (data, one path end to end),
then the core features, then the polish and the extras. One milestone is fine for a small
change; three to five for a new application. Each milestone has:

- a title: for a release build `v1 — walking skeleton`, `v2 — lists and views`,
  `v3 — reminders` (continuing after the highest existing `vN`); for a feature build
  `reminders 1 — scheduling`, `reminders 2 — notifications`
- a description: one sentence of goal, then `Done when:` with two to four observable
  outcomes. This is what the milestones page shows the owner; write it for them.

Write the roadmap to **`ROADMAP.md`** at the repository root: the one page the owner opens,
on GitHub, from a phone. Create it on the first `/build`; on every later `/build` add the new
milestones below the existing ones and mark the ones whose GitHub milestone is closed as
done. The PRD links to it (`Roadmap: ROADMAP.md`) instead of repeating it. Shape:

```markdown
# Roadmap

Live progress: https://github.com/@@REPO@@/milestones

| | Milestone | Goal | PRD |
|---|---|---|---|
| ✓ | [v1 — walking skeleton](https://github.com/@@REPO@@/milestone/1) | <one sentence> | [v1](docs/prd/v1.md) |
| ▶ | [v2 — lists and views](https://github.com/@@REPO@@/milestone/2) | <one sentence> | [v2](docs/prd/v2.md) |
|   | v3 — reminders | <one sentence> | — |

## v2 — lists and views
<goal>

Done when:
- <observable outcome>

Try it: <the exact commands that start this milestone's result and where to look, e.g.
`git pull && uv sync && uv run uvicorn todo.main:app` → http://localhost:8000>

## Later
- <ideas the owner mentioned that no milestone covers yet>
```

✓ = milestone closed, ▶ = being built, blank = planned.

Every milestone must end in something the owner can run and judge: its **Try it** line says
how, in commands they can paste (start from `build.try_it`, currently @@BUILD_TRY_IT@@, and
add what this milestone needs: a seed step, a page to open, a key to press). A milestone
whose result cannot be tried — an internal refactor alone — is folded into the next one.
If `build.try_it` is not set, propose a value in the gate for the owner to add to
`.ship-kit.yml`; the dispatcher repeats it in the notice when a milestone ends. A milestone gets its link once it
exists on GitHub (after step 3). Progress counts live only on the milestones page; this
file holds the plan and the done marks, nothing that changes during a build.

```bash
gh api repos/@@REPO@@/milestones -f title='v1 — walking skeleton' -f description='<goal>. Done when: …'
```

## 3. Issues and the graph

Decompose each milestone into issues, each a vertical slice one worker can finish in one
session without talking to anyone:

- Title in imperative mood; body in the repo's feature/bug/chore issue-form fields, with a
  **Done when** list copied from the PRD's acceptance criteria for that slice.
- A line `Blocked by: #N — uses <what>` only for a **content dependency**: this issue needs
  #N's output (its table, its parser, its page) and cannot start before #N is merged. Across
  milestones too: an issue of milestone 2 may be blocked by one of milestone 1. Say on the line
  which output it uses, starting with `uses` or `needs`. The line starts with `Blocked by:` (a
  list marker or bold is fine); the dispatcher reads only the numbers right after it, never the
  reason, and while #N is parked everything blocked by it waits. `/to-tickets` writes a bare
  `Blocked by: #N`: add the output.
- Two issues that only must not run side by side (they edit the same file or the same table,
  and neither needs the other's result) need nothing when their `Files:` lines overlap: with
  `build.area_exclusive: files` (the default) the dispatcher already keeps them apart. Where the overlap is not visible in the files, write
  `Serialise with: #N` at the start of a line: the dispatcher never starts both at once, either
  way round, and a park of #N holds nothing.
- Labels: one type, one priority, **one area** (@@AREA_NAMES_CODE@@), and `ready`. The area is
  the fallback for scheduling when an issue has no `Files:` line.
- `--milestone '<its milestone title>'` and a `Refs docs/prd/<name>.md` line.
- A `Needs:` line for every environment variable the slice's code or tests read: a session sees
  nothing else from `.env`. It is also how a worker gets something only the owner can give:
  `env:NAME` (a key on the build machine, in the repo's gitignored `.env`) or `secret:NAME` (a
  GitHub Actions secret, for work that runs in a workflow). The dispatcher checks it before a
  worker starts and asks the owner instead of wasting attempts. Prefer designs that need
  nothing: a committed fixture in the source's exact format for development, live data only in
  the scheduled workflow that already has the secret.
- A `Files:` line with the files (or directories) the slice is expected to change — from your
  map of the existing code, or the planned layout for new code. The dispatcher schedules by it:
  two issues whose lines overlap never run at once, so name test files one by one
  (`tests/test_db.py`), never a shared folder like `tests/`. With a contract its `files` list is the
  allowlist (the `Files:` line only when the contract has none), so name them there too: name every new fixture or helper the slice needs (`tests/conftest.py`,
  `tests/fixtures/notes.json`), or its PR is parked for touching an unlisted file.
- A **contract** (`build.contract`), one fenced block tagged `contract` holding JSON, and the
  dispatcher enforces it. `P3`, `polish` and a P0 are exempt; a planned issue without one is parked:

  ````markdown
  ```contract
  {"files": ["src/api.py", "tests/test_api.py"],
   "protected": [],
   "risk": "council",
   "required": ["design"],
   "test_job": "tests",
   "prd": "docs/prd/<name>.md",
   "budget_min": 180,
   "checks": [{"box": "the endpoint returns 404 for a missing id", "kind": "test", "value": "tests/test_api.py::test_missing"},
              {"box": "the export has a header row", "kind": "command", "value": "uv run python -m app.export | head -1 | grep -q '^date,'"},
              {"box": "the chart shows the new layer", "kind": "screen", "value": "a fourth colour on /storage"}]}
  ```
  ````

  One check per **Done when** box: a test name, a command that exits 0, or `screen` with what must
  be visible. A `command` runs in a clean checkout of the PR with nothing installed, so it brings
  its own environment the way `build.verify_main` does (`uv run …`, `npm ci && …`). A box you cannot give a check for is not checkable; rewrite it. `files` is an
  allowlist (a diff outside it parks); `protected` names workflows, skills or `VERSION` the issue
  may change, each of them also listed in `files`; leave out `risk`, `required`, `test_job` and `budget_min` where they do not apply.
- The first issue of the first milestone of a new repository is a **scaffold** (skeleton,
  storage, test harness, dependency file) that every other issue of that milestone is
  blocked by (`Blocked by: #N — uses the scaffold`).

Sanity before the gate: no cycle in `Blocked by`, every issue has exactly one area and one
milestone, every PRD acceptance criterion appears in exactly one issue's Done-when list,
no issue is blocked by an issue of a *later* milestone, and every Done-when box has its check.
Then run

```bash
python3 scripts/build.py check-plan '<milestone 1>' '<milestone 2>' ...
```

It flags every `Blocked by` between two issues whose `Files:` lines do not overlap and that says
nothing about the output it needs. For each one: if the issue really uses that output, name it
on the line; if the two only must not run side by side, change it to `Serialise with:`;
otherwise drop it. Run it again until it says `plan ok`. A wrong blocker is expensive: when its
issue parks, every issue behind it waits, across milestones.

With `build.contract` on, it also flags every issue the build would park on its first pass for
its contract block: missing, not valid JSON, a check without kind or value, or fewer checks
than Done-when boxes. Add or fix the block before the gate.

Parallelism: the dispatcher runs two issues side by side unless their `Files:` lines overlap
(`build.area_exclusive: files`; an issue without a `Files:` line falls back to its area). So
write a `Files:` line for every issue, new code included, and cut slices so their files do not
overlap: several small issues that touch different files run at once; a chain or a shared file
runs one after the other. Parallel is the default: order work only where it must be ordered.
Keep chains short: prefer independent issues blocked only by the scaffold, and never turn a
shared file into a `Blocked by:`. If many issues would touch one central file (a single stylesheet, a routes module),
make splitting it the first issue, so the rest can run in parallel. Areas still matter: Count per milestone; when one area holds more than half
the issues, split it by what the issues touch (`Files:` lines) — for a UI, styles, templates
and scripts are usually separate areas — and add the new area labels to `.ship-kit.yml` and
the repository (`python3 scripts/sync_labels.py`). If the issues really all edit the same file
(one stylesheet), they cannot run side by side without conflicts: keep them serial and say so
in the gate.

## 3½. The council (`build.council.spec`: @@BUILD_COUNCIL_SPEC@@)

When it is `off`, skip this step and leave the `Council` line out of the gate.

When it is `on`, let the LLM council review the plan before the owner sees it. Several
models from different vendors answer on their own, rank each other anonymously, and a
chairman writes the verdict. It takes a few minutes; run it once, not per correction.

```bash
gh issue list --milestone '<each milestone>' --state open --json number,title,body > .build/issues-<name>.json
python3 scripts/council.py --purpose spec --out docs/prd/<name>.council.md \
  --file docs/prd/<name>.md --file ROADMAP.md --file .build/issues-<name>.json
```

Read the report and act on it. Every point that is right and concrete: fix it in the PRD,
the roadmap or the issues. Every point you reject: say why. Append both under
`## Orchestrator response` in `docs/prd/<name>.council.md` (fixed: …, rejected because: …,
left for the owner: …) and commit the file with the PRD. A point that asks for an order
(issues that "share files", "should run one at a time") is answered with `Files:` lines or
`Serialise with:`, not `Blocked by:`. The response names every council point that became a
`Blocked by:` and the output each such blocker needs (`blockers: point 3 → #12 blocked by #11,
uses its schema`), or says `blockers: none`. Run `check-plan` again after these fixes. A point that changes scope or that
you cannot settle is the owner's: name it in the gate. Exit code 2 means the council could
not be reached: go on, and the gate says `Council   not reached`.

The worker loop: when CI checks generated files for staleness, `build.generated_check` must hold
the command that rebuilds them and fails on a changed tree (`sync.py` warns when it is missing);
when the full suite takes more than a few minutes, `build.verify_affected` names a command that
runs only the tests covering the changed paths it is given. Propose both in the gate if unset.

Standing rules: read `docs/agents/build-rules.md` (the owner's earlier answers that apply beyond
one issue; the build adds to it through its own PR when the owner answers a park). Build them
into the issues that touch them, never ask a question a rule already answers, and list in the
gate the rules the planned issues touch (`Rules     <rule> → #12, #14`, or `none`).

## 3¾. What the build needs from the owner

Everything an issue needs from outside the repository is settled now, not by a worker in
milestone 3. For every external data source, API or service the issues use: check access and
the terms of reuse yourself (fetch the terms page; a probe call where it needs no key), and
write the finding into the PRD. A source whose terms forbid what the PRD wants is replaced or
dropped now. Then list, for the gate, every secret, account and permission the build needs and
where it must be: a GitHub secret (workflows) or the build machine's `.env` (workers). Check
which already exist (`gh secret list`, `grep -c NAME .env`).
A secret only a workflow has (a key that stays in GitHub) is not a worker's: map it in
`build.secret_workflows` to the workflow that uses it on a branch (`NAME: workflow.yml`, run as
`gh workflow run <file> --ref issue-N`), give each issue that needs its output a `Needs: secret:NAME`
line, and the worker gets the command instead of stopping. Flag any issue whose `Files:` change
the inputs of such a regeneration (the files the workflow reads): it needs that line too.

**The design brief** (`build.design`: @@BUILD_DESIGN@@). When it is `on` and any issue's
`Files:` line matches the UI paths (@@BUILD_UI_PATHS@@), the build changes what users see, and
every worker and reviewer judges that against the brief at the repository root: `PRODUCT.md`
(who it is for, tone, what it must never look like) and, once there is a UI to describe,
`DESIGN.md` (the visual system). If `PRODUCT.md` is missing, settle it now, with the owner, in
this session: run `/impeccable teach` (it asks a few questions and writes `PRODUCT.md`). If the
repository already has screens and no `DESIGN.md`, run `/impeccable document` too. Commit both
with the PRD. If the impeccable skill is not installed, list it under `Needs`: "install
impeccable (`npx skills add pbakaus/impeccable -g`), then `/impeccable teach`" — a UI built
without a brief is judged against nothing, so generic design gets through.

## 3⅞. The build contract (`build.build_contract`: @@BUILD_BUILD_CONTRACT@@)

When it is `on`, write **`docs/prd/<name>.contract.md`**: one page, in the owner's words, that says
what this whole build delivers and the rules it runs by. It is what the owner confirms with `go`,
and the dispatcher starts no work on these milestones until that confirmation is merged. The
per-issue `contract` blocks stay inside the build system: they are not shown to the owner, and
the dispatcher parks any issue or PR that reaches outside the page's limits.

`````markdown
# Build contract — <name>

What this build delivers, what it leaves alone, and how every change is checked. The build
starts only after you have read this page and said `go`. If the page changes afterwards, no new
work starts until you confirm it again.

PRD: `docs/prd/<name>.md`

## Delivers

1. **<milestone 1 title>.** Done when: <its outcomes, as the owner would say them>.
   Try it: <how the owner checks it, from the Try it line>.
2. …

## Does not deliver

- <each non-goal of the PRD>

## What the build may change

The build enforces exactly this block and nothing else on this page. It covers the milestones
listed, and the follow-ups filed for later (polish) are held to `never touches` too.

```build-contract
milestones
- <exact milestone 1 title>
- <exact milestone 2 title>
may change
@@BUILD_CONTRACT_GENERATED@@
- <path>
never touches
@@BUILD_CONTRACT_PROTECTED@@
- <path>
```

## How every change is checked

- Each issue has its own checks, agreed before coding and enforced by the build.
- An independent reviewer approves the exact commit, and CI is green on it before it merges.
- After every merge: @@BUILD_VERIFY_MAIN@@ on `@@INTEGRATION_BRANCH@@`.
- <the council on <risky paths>, when it is on>

## Limits and when the build stops to ask you

- Up to @@BUILD_WORKERS@@ workers at once; one worker attempt at most <budget> minutes.
- It stops and asks you when an issue parks, `@@INTEGRATION_BRANCH@@` stays red, a usage limit
  is reached, or this page changes.
`````

Keep the prose to what the owner can judge: no issue numbers, no check commands. The block is
what the build enforces, read exactly: one block per page, opened by a line that is exactly
```` ```build-contract ```` and closed by a line that is exactly ```` ``` ````; inside, the three
labels in that order, each followed by `- <value>` lines; nothing else, and the word
`build-contract` nowhere else on the page. `milestones` lists every milestone of the build by its
exact title. A path is relative to the repository root and uses only ASCII letters, digits and
`._-/`, with `*` and `?` matching inside one folder, `**` across folders (alone between slashes,
`src/**/*.ts`), a trailing `/` for a folder; a folder covers everything inside it. A path counts
from the repository root: `*.pem` is a file at the root, `**/*.pem` one anywhere. For a name
with spaces or other characters, use `?` or `*` in their place. Milestone titles may hold
letters, digits, punctuation, symbols and plain spaces; control and formatting characters and
unusual spaces are refused. No line of the page may start with `<`, and no `<!--`
anywhere; keep HTML off the page altogether. `may change` lists the folders and files every issue's
`Files:` line covers, or those issues park before a worker starts; it starts with the generated
paths every issue may write (`build.contract_generated`), which the page enforces only because
they are listed there. A data change ripples into outputs nobody can list before the data run
(an eval gold file, a catalogue, a search index), so name them by family, not by file
(`site/data/assistant_*.json`, `docs/assistant/eval/*.json`): before the gate, run each generator
the issues touch, or read what it writes, and add every output family to
`build.contract_generated` in `.ship-kit.yml`; the issue-level check reads it once `bin/kit-update`
has re-rendered `scripts/build.py`. `never touches` keeps the kit's protected paths above
and adds anything the owner named. If an issue must change one protected file, list that exact
file under `may change` and in the issue contract's `protected`; a path the owner added stays
forbidden. No build PR may change a `*.contract.md` page.

## 4. The gate — the only question of the build

Commit the PRD, `ROADMAP.md` and the build contract on a branch and open its PR against the
integration branch (`gh pr create --base @@INTEGRATION_BRANCH@@ --head chore/prd-<name>`, labels
`docs,no-changelog`), then print:

```
Build <name>   (PRD PR #P)   size: <small|feature|big>, because <one line>

Roadmap
  1  v1 — walking skeleton   4 issues   Done when: …
  2  v2 — lists and views    5 issues   Done when: …
  3  v3 — reminders          3 issues   Done when: …

Graph     #a → #b, #c ; #d (independent) ; …
Checks    <n> Done-when boxes: <t> test, <c> command, <s> screen
Areas     api: 4, web: 6, data: 2   → up to @@BUILD_WORKERS@@ workers, area-exclusive; effectively <n> in parallel (<why, if fewer>)
Verify    @@BUILD_VERIFY_MAIN@@ on @@INTEGRATION_BRANCH@@ after every merge
Workers   generated check: @@BUILD_GENERATED_CHECK@@; affected tests: @@BUILD_VERIFY_AFFECTED@@
Try it    @@BUILD_TRY_IT@@ — after each milestone; then `/ship` to release it
Council   <SOUND|REVISE> (n of m agree) — fixed: k points; left for you: <point, or none>   [only when on]
Needs     <from you before go: secret/env/account — where — exists?>; sources checked: <name: terms ok|replaced>   [or: nothing]
Design    PRODUCT.md <written now with you | already there>, DESIGN.md <written | already there | after the first screens> — or: not needed, no UI   [only when build.design is on]
Judge     task manager decides on questions, stuck workers, exhausted reviews, a red
          @@INTEGRATION_BRANCH@@; only a PARK reaches you
Follow    https://github.com/@@REPO@@/milestones
```

Below the gate, when `build.build_contract` is on, first run
`python3 scripts/build.py check-contract docs/prd/<name>.contract.md`. If it says the page is not
usable, fix the page and run it again. Then put the build contract in full, exactly as committed,
**in your reply itself** (the owner may not see tool output), followed by the check's output
word for word, and say: "The build starts only after you confirm this contract. The block is
what it enforces. Reply `go` to confirm it and start."

Then stop and wait for `go`. Anything else is a correction: redraft, ask again. Only the owner's
own `go`, typed after the contract was shown, counts; never confirm it on their behalf, and a
changed contract is shown again in full before the next `go`.

## 5. Hand-off

On `go`:

When `build.build_contract` is on, record the owner's `go` on the page first:

```bash
git switch chore/prd-<name>
python3 scripts/build.py confirm-contract docs/prd/<name>.contract.md --owner-said-go
git add docs/prd/<name>.contract.md && git commit -m "Confirm the build contract of <name>"
git push origin chore/prd-<name>
```

Then, in every case:

```bash
gh pr checks <P> --watch --fail-fast    # "no checks reported" is fine; a red check is not: stop
gh pr merge <P> --squash --match-head-commit "$(git rev-parse chore/prd-<name>)"   # exactly what was pushed lands
git switch @@INTEGRATION_BRANCH@@ && git pull --ff-only
```

Who starts the build depends on `build.start`, here `@@BUILD_START@@`:

- `autostart`: you do not start it. The build user's timer (`scripts/build.py autostart`, every
  few minutes, as the unprivileged build user) finds the confirmed page on
  `@@INTEGRATION_BRANCH@@` and starts its milestones in order. A repository the build user has no
  clone of yet (a new one) is cloned by the same timer first, once `build.start: autostart` is on
  `@@INTEGRATION_BRANCH@@`, so the owner never has a setup step. Tell the owner that, and that the
  first `Build: <milestone>` issue appears within about ten minutes; if none does, the build user's
  timer is not running or could not clone the repository (`journalctl --user -u
  claude-build-autostart` as that user, which names both). Never ask the owner to clone it by hand
  or to run a setup script as a step of the build. If this
  repository was built with `session` before, the owner's own dispatcher unit may still be
  enabled: tell them to run `python3 scripts/build.py stop` in their clone and
  `systemctl --user disable claude-build@<repo>`, or two dispatchers build the same milestones.
- `session`: start it here:

  ```bash
  python3 scripts/build.py start '<milestone 1 title>' '<milestone 2 title>' …   # in order
  ```

If any step fails, stop and tell the owner what failed; do not retry around it. If `start`
refuses, tell the owner its message word for word and stop. A build contract problem: never
write, edit or confirm a build contract yourself to get past it; only the owner's `go` on the
page shown to them confirms it. A privileged user (`docker`, `sudo`, …): never pass
`--as-privileged-user` on your own. Explain that the build's sessions would get that user's
rights (Docker is root on most machines) and that `build.start: autostart` lets the build user
start it; pass the flag only if the owner then explicitly asks for it. Never start the
dispatcher any other way either (`build.py run`, `systemctl --user start claude-build@…`).

If a build is already running in this repository, `start` does not restart it: it queues
your milestones after the running ones and says so. Tell the owner they are queued.

Report: the milestones page link, the `journalctl` line the script prints (with `session`), and that each
milestone gets a `Build: <milestone>` issue with a live status board. Then you are done. Do
not poll, do not watch, do not answer questions here — the task manager does that.
