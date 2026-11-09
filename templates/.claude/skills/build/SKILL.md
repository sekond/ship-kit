---
description: Orchestrate an autonomous build — idea to PRD to a roadmap of milestones with dependency-ordered issues, then hand off to the dispatcher after one approval
argument-hint: "[name] <the idea, or a path to an existing PRD>"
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

## 1. The PRD

If `docs/prd/<name>.md` exists, read it and skip to step 2. Otherwise:

- If the idea is still rough, run `/grill-me` on it first and do not continue until the
  frontier is empty. Decisions belong to the owner; facts you look up yourself.
- Write the PRD: `/to-spec` (mattpocock-skills) synthesizes the conversation into a spec; save
  it to `docs/prd/<name>.md`. Without the plugin, by hand: goal, non-goals, user-visible
  behaviour, acceptance criteria per behaviour, constraints, the modules you expect to
  change, open questions (none left). Every acceptance criterion must be checkable by a
  reviewer who did not write the code.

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

Add a `## Roadmap` section to the PRD: the milestones in order, each with its goal, its
`Done when`, and (after step 3) the link `https://github.com/@@REPO@@/milestone/<number>`.
The PRD is the plan; the milestones page is the live status. Do not keep status anywhere
else.

```bash
gh api repos/@@REPO@@/milestones -f title='v1 — walking skeleton' -f description='<goal>. Done when: …'
```

## 3. Issues and the graph

Decompose each milestone into issues, each a vertical slice one worker can finish in one
session without talking to anyone:

- Title in imperative mood; body in the repo's feature/bug/chore issue-form fields, with a
  **Done when** list copied from the PRD's acceptance criteria for that slice.
- A line `Blocked by: #N, #M` for every issue that must be merged first — across
  milestones too: an issue of milestone 2 may be blocked by one of milestone 1. The
  dispatcher parses exactly that phrase; `/to-tickets` writes it in this form.
- Labels: one type, one priority, **one area** (@@AREA_NAMES_CODE@@) — the dispatcher never
  runs two issues of the same area at once, so the area split is the parallelism — and
  `ready`.
- `--milestone '<its milestone title>'` and a `Refs docs/prd/<name>.md` line.
- The first issue of the first milestone of a new repository is a **scaffold** (skeleton,
  storage, test harness, dependency file) that every other issue of that milestone is
  blocked by.

Sanity before the gate: no cycle in `Blocked by`, every issue has exactly one area and one
milestone, every PRD acceptance criterion appears in exactly one issue's Done-when list,
and no issue is blocked by an issue of a *later* milestone.

## 4. The gate — the only question of the build

Commit the PRD on a branch and open its PR (`chore/prd-<name>`, labels `docs,no-changelog`),
then print:

```
Build <name>   (PRD PR #P)

Roadmap
  1  v1 — walking skeleton   4 issues   Done when: …
  2  v2 — lists and views    5 issues   Done when: …
  3  v3 — reminders          3 issues   Done when: …

Graph     #a → #b, #c ; #d (independent) ; …
Areas     api: 4, web: 6, data: 2   → up to @@BUILD_WORKERS@@ workers, area-exclusive
Verify    @@BUILD_VERIFY_MAIN@@ on @@INTEGRATION_BRANCH@@ after every merge
Judge     task manager decides on questions, stuck workers, exhausted reviews, a red
          @@INTEGRATION_BRANCH@@; only a PARK reaches you
Follow    https://github.com/@@REPO@@/milestones
```

Then stop and wait for `go`. Anything else is a correction: redraft, ask again.

## 5. Hand-off

On `go`:

```bash
gh pr merge <P> --squash            # the PRD lands first, so every worker sees it
python3 scripts/build.py start '<milestone 1 title>' '<milestone 2 title>' …   # in order
```

Report: the milestones page link, the `journalctl` line the script prints, and that each
milestone gets a `Build: <milestone>` issue with a live status board. Then you are done. Do
not poll, do not watch, do not answer questions here — the task manager does that.
