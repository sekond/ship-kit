# ship-kit

One release process for every sekond repository: issue → plan gate → PR → merge on green →
`/ship` → tag, GitHub Release, deploy check, smoke test and milestone, all in
CI. The owner says two words per change: the plan and the release; the merge happens on green.
A repository that sets `integration_branch` adds the owner's `merge` word for each promotion hop.

## What it holds

- `templates/` — the files a repository runs: the `/issue`, `/ship`, `/status`,
  `/triage`, `/build` and `/review` skills (`.claude/skills/<name>/SKILL.md`), the branch
  guard hook, the build dispatcher (`scripts/build.py`), the Release and Issue-link
  workflows, issue and PR templates, the label taxonomy and the release scripts. Values that differ between repositories are `@@PLACEHOLDERS@@`.
- `kit/settings.json` — the allowed commands and hooks every repository shares.
- `sync.py` — renders the templates into a repository from its `.ship-kit.yml`.

## Releases tag themselves

`/ship` opens a release PR that bumps `VERSION`. Its merge is a push to `main` that changes
`VERSION`, and that starts `release.yml`:

1. **tag** — create and push `vX.Y.Z` on the commit that last changed `VERSION`, if missing
2. **publish** — the notes file's section for the version becomes the GitHub Release
3. **deploy** — with `firebase_project`, deploy the tag to Firebase Hosting; with
   `deploy_workflow`, confirm that workflow published that commit or a later one
4. **smoke** — run the repository's smoke command against production
5. **milestone** — file every issue the release closed under a closed `vX.Y.Z` milestone

The session never pushes a tag. A Claude Code session on the web cannot, and a tag pushed
with `GITHUB_TOKEN` starts no workflow, so all five steps run in the one run. To re-publish,
dispatch `release.yml` with `tag: vX.Y.Z`.

## Adopt it in a repository

1. Add `.ship-kit.yml` at the repository root (see `tests/example.ship-kit.yml`):
   `project`, `repo`, `notes_file`, and optionally `deploy_workflow` or `firebase_project`,
   `smoke_command` (it may use `$VERSION`), `verify_command`, `draft_prs`, `readme_sweep`,
   `version_file`,
   `deploy_line`, `smoke_line`, `docs_sweep`, `area_labels`, `extra_allow`, `deny_host_tools`
   (default true: Docker, sudo and su denied in `.claude/settings.json`; see
   `docs/build-system.md`, "Deny rules").
   A repository that integrates on a branch other than `main` also sets
   `integration_branch`, and optionally `staging_branch` and `staging_check`; see below.
2. `python3 sync.py /path/to/repo`, review the diff, commit it on an issue branch.
3. `python3 sync.py /path/to/repo --check` exits 1 when the repository has drifted.

## Repositories that promote to main

Most repositories merge issue branches straight into `main`. One that integrates on, say,
`develop` and promotes through `staging` sets:

| Key | Effect |
|---|---|
| `integration_branch` | `/issue` branches off it and opens its PR into it; `/ship` cuts the release PR into it, then promotes it hop by hop, each hop a `--merge` PR merged only on the owner's `merge`, and opens a back-sync PR from `main`. The branch guard protects it, `issue-link.yml` exempts PRs between protected branches, and the tag job tags `main`'s first-parent commit, the promotion merge. Default `main`: none of this. |
| `staging_branch` | The hop between the two. Needs `integration_branch`. |
| `staging_check` | Commands `/ship` runs after the staging merge; red halts the release. |
| `deploy_workflow` as a list | Each workflow must have a successful run at or before the tag; path-filtered workflows that the release did not start are confirmed by their last earlier run. |
| `version_file` ending `.json` | `/ship` sets its `version` key instead of copying `VERSION` over it. |
| `notes_heading` | The notes file prepends a section under this heading (e.g. `# Project vX.Y.Z Release Notes`) instead of cutting `## [Unreleased]`. |
| `issue_preflight`, `issue_rules` | Repository-specific Markdown appended to `/issue`'s preflight list and its implementation rules. |

## Choose the runner

Every kit job except Issue link reads `runs-on: ${{ vars.RUNNER || 'ubuntu-latest' }}`. Issue link
always runs on `ubuntu-latest`: it takes seconds and must not queue behind the test suite. Set the repository's
Actions variable `RUNNER` to a self-hosted runner's label (`gh variable set RUNNER --body
<label>`) to run the jobs there, for example when the hosted minutes run out; delete it to
go back. No kit job needs root.

## Change the kit

Edit a template here, bump `VERSION`, add a `CHANGELOG.md` line, then re-sync each
repository on its own issue branch. Never edit a rendered file in a repository: the next
sync replaces it.

## Autonomous build

Since 1.56.0 `/build` plans one milestone, runs a preflight, and on the owner's `go` starts the
serial loop (`scripts/build_serial.py`) as a user unit, then reports in its chat when the loop
ends: see "How a build runs now" in [docs/build-system.md](docs/build-system.md). The rest of
this section describes the old dispatcher, which `/build` no longer starts (removed with #233).

One `/build` is a roadmap of milestones, built in order; each finished milestone is
closed, so the repository's milestones page is the roadmap and its progress. The owner is asked twice, both times off the critical path:
`go` on the spec, `go` on `/ship`. Nothing in between asks anyone anything. Design, roles and
diagrams: [docs/build-system.md](docs/build-system.md).

```
/build [name] <idea>     orchestrator: grill-me → PRD (docs/prd/<name>.md) and ROADMAP.md
                         → milestones (goal + done-when each) → issues under them
                         with `Blocked by #N` lines and one area label each → prints the
                         roadmap → waits for `go` → merges the PRD PR → starts the milestones
                         in order
scripts/build.py         the dispatcher, a user service with no model in it:
  poll    open `ready` issues whose blockers are closed, in issue order
  spawn   claude -p "/issue N --orchestrated" per issue, in .claude/worktrees/issue-N,
          `build.workers` at a time, never two of the same area
  review  a ready PR → claude -p "/review PR" in a fresh worktree; merged → next,
          changes requested → the worker again with the findings (`review_rounds` times)
  watch   workers stream their tool calls; loops, failing tests, silence, overlapping
          edits and slowness wake the task manager early (`build.watch` thresholds)
  judge   the task manager, one Opus session per milestone, decides on events:
          answer a `[question]` from the PRD, REDIRECT a stuck worker, RETRY with
          guidance, MERGE with the remaining findings filed as follow-ups, SPLIT, PARK
  retry   a worker that fails or times out runs once more with its log tail; what the
          task manager cannot settle is parked: `blocked` label, reason in a comment
  pause   a usage-limit error pauses everything `pause_minutes`, no credits
  red     `build.verify_main` red after a merge → P0 filed and `ready`; the task manager
          says CONTINUE or STOP
  board   a status comment on the `Build: <slug>` tracking issue, edited in place while the
          build runs; one-line notifications on merges and parks (`progress_notify`)
  digest  one comment on the tracking issue at the end, on pause, on stop, written by the
          task manager
```

Configure it in `.ship-kit.yml`:

```yaml
build:
  workers: 3                   # concurrent workers (area-exclusive by default)
  verify_main: python -m pytest -q   # shell command run on the integration branch after each merge
  worker_model: claude-sonnet-5-5
  reviewer_model: claude-opus-5-5
  review_rounds: 2             # send-backs before the task manager is asked, unless converging
  task_manager: true           # off → every undecidable case is parked for the owner
  allow_main_deploy: false     # the dispatcher refuses to run where a merge deploys without /ship
```

The kit also renders what `mattpocock-skills` expects per repository (`docs/agents/*.md`, an
`## Agent skills` block at the end of `CLAUDE.md`), so `/to-spec`, `/to-tickets`, `/tdd`
and `/code-review` work in every synced repo without a setup step. `DESIGN.md` for the
impeccable skill is the one per-repo file the kit cannot write: run `/teach-impeccable` once;
`sync.py` reminds you until it exists.

Workers run with `--dangerously-skip-permissions`; the branch guard hook still fires, and
`/issue --orchestrated` forbids merging, and `/review` only approves: the dispatcher merges the approved commit. Follow a build with
`journalctl --user -u claude-build-<repo> -f`; `scripts/build.py status` and `stop` do what
they say. To resume a parked issue: answer or fix, remove `blocked`, add `ready`.
