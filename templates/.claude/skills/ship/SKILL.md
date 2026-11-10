---
description: Propose a release, then cut it end to end after one approval — version, notes, docs, tag, deploy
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

Cut a release of @@PROJECT@@. Two phases with exactly one gate between them. Phase A
proposes and changes nothing. Phase B executes the whole release without asking again.

**This is the second of the two human gates. Do not cross it without the word.**

---

## Phase A — the proposal (read-only)

### A1. Is the tree shippable?

```bash
git fetch origin --tags
git status --short                      # must be clean
gh pr list --state open --base @@INTEGRATION_BRANCH@@
gh run list --branch @@INTEGRATION_BRANCH@@ --limit 5
```

Stop and report instead of proposing if: CI is red on @@INTEGRATION_BRANCH@@, the working
tree is dirty, or there is nothing new since the last tag. An open PR is not a blocker, but
name any that look like they belong in this release and let the user decide.

### A2. What is in it?

```bash
LAST=$(git describe --tags --abbrev=0)
git log $LAST..origin/@@INTEGRATION_BRANCH@@ --oneline
gh pr list --state merged --limit 50 --json number,title,labels,body,mergedAt
```

Take every PR merged after the last tag. For each: its number, its labels, and its
**Changelog line** from the PR body. A merged PR with neither a changelog line nor the
`no-changelog` label is a hole — write the line yourself from the diff and say you did.

A merged PR carrying **no type label at all** is a second kind of hole, and the dangerous
one: it is silently indistinguishable from a patch. Do not read it that way. Fall back to
the labels on the issue its `Closes #N` names:

```bash
gh pr view <PR> --json body -q .body | grep -oiE 'closes #[0-9]+'
gh issue view <ISSUE> --json labels -q '[.labels[].name] | join(",")'
```

Keep a note of every PR resolved this way. A3 uses those labels and A6 has to name them —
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

An explicit `$ARGUMENTS` overrides the derivation. Read the current version from
`VERSION`, not from the last tag — if they disagree, that is itself a finding and
goes at the top of the proposal.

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

### A6. Print the proposal

```
Release @@PROJECT@@ vX.Y.Z   (was A.B.C, bump: minor — 2 feature PRs,
                                             #N labelled via issue #M)

Contents
  #N  title                                    (label)
  ...

Notes                    <the drafted section, verbatim>
Docs                     <file: one line per edit, with the diff>
Deploy                   @@DEPLOY_LINE@@
Smoke                    @@SMOKE_LINE@@
Not included             <open PRs left out, and why>
```

Then stop. Ask for one word.

---

## Gate

Wait for `go`. `go as X.Y.Z` overrides the version. Anything else is a correction: redraft
and ask again. Do not proceed on a maybe, and do not ask a second question after "go" —
everything below runs unattended.

---

## Phase B — execute

Halt conditions: authentication failure, security warning, deploy error, red smoke check,
merge conflict. On halt, leave the release branch in place, say exactly what stopped it,
and never leave a half-bumped main. Everything else retries three times.

### B1. Branch and bump

```bash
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


### B2. Write the notes and the docs

@@IF notes_heading@@
- Add the approved section at the top of `@@NOTES_FILE@@` under the heading
  `@@NOTES_HEADING@@`, separated from the previous release by a `---` line as the
  earlier sections are. The file has no `[Unreleased]` section to cut.
@@ELSE@@
- Cut `## [Unreleased]` into `## [X.Y.Z] — <today, from `date`, not from memory>` and open a
  fresh empty `[Unreleased]` above it.
- Write the approved section into `@@NOTES_FILE@@`.
@@ENDIF@@
- Apply the approved doc edits.

### B3. The release PR

```bash
git commit -am "[release] vX.Y.Z"
git push -u origin release-X.Y.Z
gh pr create --base @@INTEGRATION_BRANCH@@ --title "[release] vX.Y.Z" --body "<summary>"
gh pr checks --watch --fail-fast
gh pr merge --squash
```

Auto-merge is not available on this private repo without a paid plan: watch the checks,
then merge by hand once they are green. Never merge over a red check.
@@IF promotes@@

### B3b. Promote to `main`

The release is on `@@INTEGRATION_BRANCH@@`. Walk it up one hop at a time, @@PROMOTION_PATH@@,
each hop a PR that lands before the next one opens. **Each hop merges only on the owner's
word.** `go` approved the release; it does not approve a promotion, and the `main` merge
always needs explicit approval. For every hop: open it, watch its checks, then say
"vX.Y.Z → <branch> is green: merge?" and wait for `merge`. Anything else halts the release
with the release on the branch it reached; say so.

Merge each hop with `--merge`, never `--squash`: a merge commit keeps the branches'
history joined, so the tag and the milestone see every PR the release carries.

Never open a hop with a protected branch as its head. A repository that deletes head
branches on merge then deletes that branch (StockScore v1.17.16 lost `develop` and
`staging` this way, ship-kit #7). Each hop's head is a throwaway `promote-X.Y.Z-<base>`
branch cut from the source branch; the merge deletes it, and `issue-link.yml` exempts it.
@@ENDIF@@
@@IF staging_branch@@

```bash
git fetch origin
git switch -c promote-X.Y.Z-@@STAGING_BRANCH@@ origin/@@INTEGRATION_BRANCH@@
git push -u origin promote-X.Y.Z-@@STAGING_BRANCH@@
gh pr create --base @@STAGING_BRANCH@@ --head promote-X.Y.Z-@@STAGING_BRANCH@@ --title "[release] vX.Y.Z → @@STAGING_BRANCH@@" --body "Promotes the vX.Y.Z release."
gh pr checks --watch --fail-fast
# the owner's `merge`, then:
gh pr merge --merge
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
gh pr checks --watch --fail-fast
# the owner's `merge`, then:
gh pr merge --merge
```
@@ENDIF@@


### B4. Tag, publish, milestone — CI does it

@@IF promotes@@
The promotion merge into `main` changes `VERSION` there, and that push starts
`.github/workflows/release.yml`. It creates and pushes the `vX.Y.Z` tag on that merge
commit (the last commit on `main`'s first-parent line that changed `VERSION`), publishes
the GitHub Release from `@@NOTES_FILE@@`, confirms the deploy, smoke-checks production,
and files the closed issues under a closed `vX.Y.Z` milestone. The session pushes no tag:
a Claude Code session on the web cannot, its git proxy drops the connection, and a local
session pushing one as well would only race CI.
@@ELSE@@
The release merge changes `VERSION` on `main`, and that push starts
`.github/workflows/release.yml`. It creates and pushes the `vX.Y.Z` tag on the commit
that set `VERSION`, publishes the GitHub Release from `@@NOTES_FILE@@`, confirms the
deploy, smoke-checks production, and files the closed issues under a closed `vX.Y.Z`
milestone. The session pushes no tag: a Claude Code session on the web cannot, its git
proxy drops the connection, and a local session pushing one as well would only race CI.
@@ENDIF@@

```bash
gh run list --workflow release.yml --branch main --limit 1
gh run watch <run-id>
```

Without `gh`, read the same run through the GitHub API or the GitHub tools the session
has. A release is not shipped until the run's `smoke` and `milestone` jobs are green.
If the run did not start (the merge did not change `VERSION`), or a job failed and the
fix is in place, start it by hand: `gh workflow run release.yml -f tag=vX.Y.Z`, or the
same `workflow_dispatch` through the API.
@@IF promotes@@

### B5. Back-sync `main` into `@@INTEGRATION_BRANCH@@`

The promotion merges, and so the tag, are on `main` only. Bring them back so the next
`git describe --tags` on `@@INTEGRATION_BRANCH@@` finds this release. A PR, not a push:
the branch guard refuses any push to `@@INTEGRATION_BRANCH@@`. It changes no files, and
`go` covers it.

```bash
git fetch origin
git switch -c promote-X.Y.Z-@@INTEGRATION_BRANCH@@ origin/main
git push -u origin promote-X.Y.Z-@@INTEGRATION_BRANCH@@
gh pr create --base @@INTEGRATION_BRANCH@@ --head promote-X.Y.Z-@@INTEGRATION_BRANCH@@ --title "[release] vX.Y.Z back-sync" --body "Brings the vX.Y.Z promotion merges back into @@INTEGRATION_BRANCH@@."
gh pr checks --watch --fail-fast
gh pr merge --merge
```
@@ENDIF@@

### B6. Report

Version, release URL, deploy URL, smoke result, milestone (all from the Release run), and anything you skipped or had
to write yourself. If any step was retried, say which and why. Verify each claim before
making it: read the release back, check the tag exists, confirm the smoke job's conclusion.
A success message from a tool is not proof.
