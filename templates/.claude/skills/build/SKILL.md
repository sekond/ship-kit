---
description: Orchestrate an autonomous build — PRD to milestone to dependency-ordered issues, then hand off to the dispatcher after one approval
argument-hint: "<slug> [the idea, or a path to an existing PRD]"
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

You are the orchestrator. You decompose; you do not implement, and after the gate below you
do not stay in the loop. The dispatcher (`scripts/build.py`) runs the workers and the
reviewer without you, parks what it cannot finish, and posts one digest. The owner is
asked exactly once, here, and never during the build.

The first word of `$ARGUMENTS` is the slug: the milestone name, the PRD file name
(`docs/prd/<slug>.md`) and the tracking issue title (`Build: <slug>`). The rest is the idea,
or the path of a PRD that already exists.

## 1. The PRD

If `docs/prd/<slug>.md` exists, read it and skip to step 2. Otherwise:

- If the idea is still rough, run `/grill-me` on it first and do not continue until the
  frontier is empty. Decisions belong to the owner; facts you look up yourself.
- Write the PRD: `/to-spec` (mattpocock-skills) synthesizes the conversation into a spec; save
  it to `docs/prd/<slug>.md` (not only as an issue). Without the plugin, write it by hand: goal, non-goals, user-visible behaviour, acceptance criteria per
  behaviour, constraints, the files and modules you expect to change, open questions
  (there should be none left). Every acceptance criterion must be checkable by a reviewer
  who did not write the code.

The workers will never see this conversation. If a fact lives only here, it does not exist.
Put it in the PRD.

## 2. Issues and the graph

Decompose the PRD into issues, each one a vertical slice a single worker can finish in one
session without talking to anyone:

- Title in imperative mood; body in the repo's feature/bug/chore issue-form fields, with
  a **Done when** list copied from the PRD's acceptance criteria for that slice.
- A line `Blocked by: #N, #M` for every issue that must be merged first. The dispatcher
  parses exactly that phrase (colon optional); `/to-tickets` writes it in this form, and
  GitHub's native dependency may be added on top but does not replace the line.
- Labels: one type (`feature`/`bug`/`chore`/`docs`), one priority, **one area**
  (@@AREA_NAMES_CODE@@) — the dispatcher never runs two issues of the same area at once,
  so the area split is the parallelism you get — and `ready`.
- A `Refs docs/prd/<slug>.md` line so a worker finds the PRD.

Order of operations, because issue numbers are needed for `Blocked by`:

```bash
gh api repos/@@REPO@@/milestones -f title='<slug>' -f description='<one line>'   # once
gh issue create --milestone '<slug>' --title ... --body-file ... --label 'feature,P2,<area>,ready'
# ... all issues, leaves first; then edit the bodies of the dependents to add Blocked by
gh issue edit <N> --body-file <updated>
```

Sanity before the gate: no cycle in `Blocked by`, every issue has exactly one area, every
PRD acceptance criterion appears in exactly one issue's Done-when list.

## 3. The gate — the only question of the build

Commit the PRD on a branch and open its PR (`chore/prd-<slug>`, label `docs,no-changelog`),
then print:

```
Build <slug>
  PRD      docs/prd/<slug>.md  (PR #P)
  Issues   N under milestone <slug>
  Graph    #a → #b, #c ; #d (independent) ; ...
  Areas    pipeline: 3, site: 2, ...   → up to @@BUILD_WORKERS@@ workers, area-exclusive
  Dispatch scripts/build.py start <slug>
  Verify   build.verify_main = @@BUILD_VERIFY_MAIN@@ runs on @@INTEGRATION_BRANCH@@ after every merge
  Judge    task manager (one resumable session) decides on questions, stuck workers, exhausted
           review rounds and a red @@INTEGRATION_BRANCH@@; only a PARK reaches you
```

Then stop and wait for `go`. Anything else is a correction: redraft, ask again.

## 4. Hand-off

On `go`:

```bash
gh pr merge <P> --squash            # the PRD lands first, so every worker sees it
python3 scripts/build.py start <slug>
```

Report the unit name and the `journalctl` line the script prints, and the tracking issue
URL where the digest will appear. Then you are done. Do not poll, do not watch the workers,
do not answer questions here — a `[question]` on an issue goes to the task manager, which
answers from the PRD and its own earlier decisions; what the PRD does not answer is parked
for the owner with the exact question.
