---
description: Prepare a checked release PR, ask the owner to approve its exact tree, then merge and verify the release
argument-hint: "[optional: major|minor|patch or an explicit X.Y.Z]"
allowed-tools:
  - Bash
  - Read
  - Edit
  - Write
  - Grep
  - Glob
  - Skill
---

# Ship

@@IF release_on_merge@@
**This repository releases on merge.** The release workflow deploys every merge to `main`, checks the live
version, runs the smoke command and tags the commit as the next patch version (`scripts/release_merge.py`);
when a check fails it deploys the previous tag again and ends red. Nothing is to be done here for that.
Use `/ship` for a minor or major step only. The tags run ahead of `VERSION` by the patches released on
merge: that is no finding, and the new version must be above the newest tag.

@@ENDIF@@
Prepare the release PR for @@PROJECT@@ before asking for the owner's release approval.
Keep the candidate, acceptance results and merge receipts together outside the worktree.
Use the same directory throughout this session. Keep the records for the owner.
Restore shell variables from the recorded values between commands as needed.

Stop on any failed command, warning about security, unclear result or missing evidence.
Never retry a merge blindly. If GitHub accepted it, the push may already be deploying.
Report the PR, last verified commit and any deployment in progress before recovery.

## Phase A — prepare a candidate

### A1. Is the tree shippable?

```bash
git fetch origin --tags
git status --short                      # must be clean
gh pr list --state open --base @@INTEGRATION_BRANCH@@
gh run list --branch @@INTEGRATION_BRANCH@@ --limit 5
```

@@IF release_on_merge@@
Stop and report instead of proposing if: CI is red on @@INTEGRATION_BRANCH@@, the working
tree is dirty, the newest Release run on `main` is red, or there is nothing new since the last
release made here (the tag `VERSION` names; `range` below starts there, because every merge
since is tagged). An open PR is not a blocker, but
name any that look like they belong in this release and let the user decide.
@@ELSE@@
Stop and report instead of proposing if: CI is red on @@INTEGRATION_BRANCH@@, the working
tree is dirty, or there is nothing new since the last tag. An open PR is not a blocker, but
name any that look like they belong in this release and let the user decide.
@@ENDIF@@

### A2. What is in it?

```bash
RANGE=$(python3 scripts/release_candidate.py range) || exit 1
git log "$RANGE" --oneline
gh pr list --state merged --limit 50 --json number,title,labels,body,mergedAt
```

`range` checks this repository's release settings first, by the rules the release workflow
applies after the merge. If it stops with `release settings:`, create no branch: correct
`.ship-kit.yml`, sync and merge that change, then start `/ship` again.

@@IF release_on_merge@@
With no reachable version tag, include the full integration history for the first
release. Otherwise include the changes since the last release made here, as `range` gives them. Page
@@ELSE@@
With no reachable version tag, include the full integration history for the first
release. Otherwise include only changes since the last reachable version tag. Page
@@ENDIF@@
through the merged PRs as needed and reconcile them with this range. For each, get
its number, its labels, and its **Changelog line** from the PR body.
A merged PR with neither a changelog line nor the
`no-changelog` label is a hole — write the line yourself from the diff and say you did.

A merged PR carrying **no type label at all** is a second kind of hole, and the dangerous
one: it is silently indistinguishable from a patch. Do not read it that way. Fall back to
the labels on the issue its `Closes #N` names:

```bash
gh pr view <PR> --json body -q .body | grep -oiE 'closes #[0-9]+'
gh issue view <ISSUE> --json labels -q '[.labels[].name] | join(",")'
```

Keep a note of every PR resolved this way. A3 uses those labels and A9 has to name them —
a bump derived from an issue rather than from its own PR is a fact the gate needs to see.

### A3. The version

Derived from labels, not from feeling:

| Any label present | Bump |
|---|---|
| `breaking` | major |
| `feature` | minor |
| everything else | patch |

"Label present" means on the PR itself, or on the issue it closes when the PR carries none
(A2). Never treat a missing label as an absent one.

@@IF release_on_merge@@
An explicit `$ARGUMENTS` overrides the derivation. Read the current version from the newest version
tag (`git tag --sort=-v:refname | head -1`), not from `VERSION`: merges released the patches since.
A patch derived here is the next merge's number, so there is nothing to ship: say so and stop.
@@ELSE@@
An explicit `$ARGUMENTS` overrides the derivation. Read the current version from
`VERSION`, not from the last tag — if they disagree, that is itself a finding and
goes at the top of the proposal.
@@ENDIF@@

### A4. The notes

Draft the section for `@@NOTES_FILE@@` in this repo's own voice. Read the last two releases
in that file first and match them: heading shape, section order, sentence rhythm, the
closing line if it has one. Rules that do not bend:

- One line per user-visible change, grouped by type. Internal work gets one combined line.
- Say what changed for the reader, not what the diff did. "The score now refuses stale
  fundamentals" beats "refactored the freshness guard in score_engine.py".
- Every line carries its issue or PR number in parentheses.
- No invented impact. If you cannot say why a change matters, quote the changelog line and
  move on.
- Then run the humanizer skill (`humanizer:humanizer`, on the claude.ai account) over the draft
  (`build.humanize`: @@BUILD_HUMANIZE@@; skip when it is `off`). It keeps every number and
  issue reference; the last two releases' voice still wins where they disagree. If the skill
  is not available, say so in the proposal.

### A5. The docs sweep

For every merged PR, find the documentation that its change makes stale. Look at, at minimum:

- @@README_SWEEP@@
- @@DOCS_SWEEP@@
@@IF notes_heading@@
@@ELSE@@
- `CHANGELOG.md` `[Unreleased]` — everything in it moves into this version's section
@@ENDIF@@
- Command and runbook docs, if a command or a step changed

Draft the edits as concrete diffs. **Do not apply them yet.** A docs sweep that finds
nothing is a legitimate outcome — say "no doc changes needed" rather than inventing churn.

### A6. Branch and bump

Use a fresh branch at the integration tip just reviewed. If it moved, refresh the
contents and notes first. Never reuse a previous candidate's approvals.

```bash
RECORDS=$(mktemp -d) || exit 1
git switch -c release-X.Y.Z origin/@@INTEGRATION_BRANCH@@
echo "X.Y.Z" > VERSION
```
@@IF version_text@@

Mirror the version into the deployed site in the same commit, so the smoke check can
prove the new build is actually live:

```bash
cp VERSION @@VERSION_FILE@@
```
@@ENDIF@@
@@IF version_json@@

Mirror the version into the `version` key of `@@VERSION_FILE@@` in the same commit, so the
two never drift:

```bash
python3 - <<'PY'
import json, pathlib
v = pathlib.Path("VERSION").read_text().strip()
p = pathlib.Path("@@VERSION_FILE@@")
d = json.loads(p.read_text())
d["version"] = v
p.write_text(json.dumps(d, indent=2) + "\n")
PY
```
@@ENDIF@@


### A7. Write the notes and the docs

@@IF notes_heading@@
- Add the drafted section at the top of `@@NOTES_FILE@@` under the heading
  `@@NOTES_HEADING@@`, separated from the previous release by a `---` line as the
  earlier sections are. The file has no `[Unreleased]` section to cut.
@@ELSE@@
- Cut `## [Unreleased]` into `## [X.Y.Z] — <today, from `date`, not from memory>` and open a
  fresh empty `[Unreleased]` above it.
- Write the drafted section into `@@NOTES_FILE@@`.
@@ENDIF@@
- Apply the drafted doc edits.

### A8. Open the release PR and verify the final tree

Review the complete diff, including new files. Stage only release files with
`git add -- <paths>` and verify the staged diff.

```bash
git commit -m "[release] vX.Y.Z"
git push -u origin release-X.Y.Z
gh pr create --base @@INTEGRATION_BRANCH@@ --title "[release] vX.Y.Z" --body "<summary>"
```

Record the returned PR number as `PR`. For this and every later PR verify the URL
belongs to `@@REPO@@`. Watch that specific PR, then run all critical acceptance
checks on this exact clean checkout. Use the owner's criteria from the approved
scope, linked issues and release instructions. Include manual checks and their
actual observations. If criteria or results are missing, ask for them and wait.
Never infer acceptance from green CI alone.

```bash
gh pr checks "$PR" --repo @@REPO@@ --watch --fail-fast
git rev-parse HEAD HEAD^{tree}
```

Write `$RECORDS/acceptance.json` with that full tree SHA and one entry per critical
check. Use concrete evidence, with secrets removed. Only verified passes qualify.

```json
{"tree":"<tree SHA>","critical":[{"check":"<criterion>","result":"pass","evidence":"<command or observation and actual result>"}]}
```

```bash
python3 scripts/release_candidate.py prepare "$PR" X.Y.Z "$RECORDS/acceptance.json" "$RECORDS/release.json"
```

### A9. Present the final proposal

Show the complete printed candidate and digest, including repository, PR URL and
number, base branch and SHA, head branch and SHA, tree, version, CI and critical
acceptance results. Include the bump and its rationale (including issue-derived
labels), all included PRs, verbatim notes, docs diff, and any excluded open PRs.

Release plan — @@RELEASE_PLAN@@

Check the rendered plan against the candidate's workflow. Stop before asking for
approval if settings are incomplete or conflicting. Redact secrets in the proposal.
@@IF deploy_line@@
- Supplemental deployment notes — @@DEPLOY_LINE@@
@@ENDIF@@
@@IF smoke_line@@
- Supplemental verification notes — @@SMOKE_LINE@@
@@ENDIF@@

## Gate

Wait for the owner's explicit `go` on this displayed candidate. Save its printed
digest as `APPROVED`. A correction, even `go as X.Y.Z`, requires a new candidate,
checks and approval. Never regenerate a digest to reuse consent after drift.

## Phase B — merge and verify

### B3. Merge only the approved release PR

```bash
python3 scripts/release_candidate.py merge "$RECORDS/release.json" "$APPROVED" "$RECORDS/release-merged.json"
RECEIPT="$RECORDS/release-merged.json"
```

Use the guard for every merge. It rechecks the proposal, pins the head with
`--match-head-commit` and verifies the resulting merge's parents and tree. GitHub
cannot pin the base in that request. Keep competing merges paused. A mismatch
after merge is an incident, even if CI has already started.
@@IF promotes@@

### B3b. Promote to `main`

Promote along @@PROMOTION_PATH@@, one PR at a time. **Each hop needs its own
owner approval.** Set `HOP` to the new PR number after creation, watch its checks,
then run `promote` with the previous receipt. A moved source, changed tree or base
that is not included in the head stops promotion. Keep the original acceptance
record. Show the complete new candidate, digest and checks, then wait for `merge`
on this specific hop. Only then set `HOP_APPROVED` to the digest just shown.
Anything else halts. Report the last branch reached and never skip a hop.
Use merge commits to keep the histories joined.

Never open a hop with a protected branch as its head. A repository that deletes head
branches on merge then deletes that branch (StockScore v1.17.16 lost `develop` and
`staging` this way, ship-kit #7). Each hop's head is a throwaway `promote-X.Y.Z-<base>`
branch cut from the source branch. Check that the fetched source SHA equals the
previous receipt's `merge` before creating any branch, including the back-sync.
@@ENDIF@@
@@IF staging_branch@@

```bash
git fetch origin
git switch -c promote-X.Y.Z-@@STAGING_BRANCH@@ origin/@@INTEGRATION_BRANCH@@
git push -u origin promote-X.Y.Z-@@STAGING_BRANCH@@
gh pr create --base @@STAGING_BRANCH@@ --head promote-X.Y.Z-@@STAGING_BRANCH@@ --title "[release] vX.Y.Z → @@STAGING_BRANCH@@" --body "Promotes the vX.Y.Z release."
gh pr checks "$HOP" --repo @@REPO@@ --watch --fail-fast
python3 scripts/release_candidate.py promote "$HOP" "$RECEIPT" "$RECORDS/staging.json"
# the owner's `merge`, then:
python3 scripts/release_candidate.py merge "$RECORDS/staging.json" "$HOP_APPROVED" "$RECORDS/staging-merged.json"
RECEIPT="$RECORDS/staging-merged.json"
```
@@ENDIF@@
@@IF staging_check@@

Then check the staging tier before promoting to production; skipping it makes staging
decorative. A red staging deploy or a failed check halts the release:

```bash
@@STAGING_CHECK@@
```
@@ENDIF@@
@@IF promotes@@

```bash
git fetch origin
git switch -c promote-X.Y.Z-main origin/@@MAIN_HOP_HEAD@@
git push -u origin promote-X.Y.Z-main
gh pr create --base main --head promote-X.Y.Z-main --title "[release] vX.Y.Z → production" --body "Promotes the vX.Y.Z release."
gh pr checks "$HOP" --repo @@REPO@@ --watch --fail-fast
python3 scripts/release_candidate.py promote "$HOP" "$RECEIPT" "$RECORDS/main.json"
# the owner's `merge`, then:
python3 scripts/release_candidate.py merge "$RECORDS/main.json" "$HOP_APPROVED" "$RECORDS/main-merged.json"
RECEIPT="$RECORDS/main-merged.json"
```
@@ENDIF@@


### B4. Follow this release only

The `VERSION` push to `main` starts `.github/workflows/release.yml`. CI alone
creates the tag at the exact merge commit and publishes from `@@NOTES_FILE@@`.

```bash
python3 scripts/release_candidate.py watch "$RECEIPT"
```

Require one successful push run for that SHA and the matching remote tag. If the
run is missing, stop and check again with the same receipt once GitHub indexes
it. Ambiguity, a failed job or a refused tag halts the release. Never take the
latest run, dispatch from a moving branch or move the tag. Inspect that run's
jobs and release URL. For production verify the deploy, live version and smoke
results before reporting success. For publication only, explicitly report that
no production deployment was verified. Check the milestone result in either mode.
@@IF promotes@@

### B5. Back-sync `main` into `@@INTEGRATION_BRANCH@@`

The promotion merges, and so the tag, are on `main` only. Bring them back so the next
`git describe --tags` on `@@INTEGRATION_BRANCH@@` finds this release. A PR, not a push:
the branch guard refuses any push to `@@INTEGRATION_BRANCH@@`. It changes no files, and
the release approval covers only that identical tree. Set `BACK` from the returned
PR number and `BACK_DIGEST` from the printed back-sync candidate after confirming
the tree and version match. If integration moved, stop for separate reconciliation.

```bash
git fetch origin
git switch -c promote-X.Y.Z-@@INTEGRATION_BRANCH@@ origin/main
git push -u origin promote-X.Y.Z-@@INTEGRATION_BRANCH@@
gh pr create --base @@INTEGRATION_BRANCH@@ --head promote-X.Y.Z-@@INTEGRATION_BRANCH@@ --title "[release] vX.Y.Z back-sync" --body "Brings the vX.Y.Z promotion merges back into @@INTEGRATION_BRANCH@@."
gh pr checks "$BACK" --repo @@REPO@@ --watch --fail-fast
python3 scripts/release_candidate.py promote "$BACK" "$RECEIPT" "$RECORDS/back.json"
python3 scripts/release_candidate.py merge "$RECORDS/back.json" "$BACK_DIGEST" "$RECORDS/back-merged.json"
```
@@ENDIF@@

### B6. Report

Give the approved version, tree, final merge SHA, tag, release and run URLs,
milestone and acceptance results. Distinguish publication from production and
include the actual live version and smoke evidence when deployed. Note any
manual edits or retries, and where the owner can find the records.
