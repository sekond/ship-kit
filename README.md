# ship-kit

One release process for every sekond repository: issue → plan gate → PR → merge on green →
`/ship` → tag, GitHub Release, deploy check, smoke test and milestone, all in
CI. The owner says two words per change: the plan and the release; the merge happens on green.
A repository that sets `integration_branch` adds the owner's `merge` word for each promotion hop.

## What it holds

- `templates/` — the files a repository runs: the `/issue`, `/ship`, `/status`,
  `/triage`, `/build` and `/review` skills (`.claude/skills/<name>/SKILL.md`), the branch
  guard hook, the serial build loop (`scripts/build_serial.py`) and its preflight, the Release and Issue-link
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

Edit a template here and add a changelog fragment `changes/<n>-<slug>.md` (see `changes/README.md`;
`bin/kit-release` sets `VERSION` and `CHANGELOG.md` at release time), then re-sync each
repository on its own issue branch. Never edit a rendered file in a repository: the next
sync replaces it.

## Autonomous build

`/build` plans one milestone (a new project or a multi-issue job; a small change is one `/issue`
session), runs a preflight, and on the owner's `go` starts the serial loop
(`scripts/build_serial.py`) as a user unit, then reports in its chat when the loop ends. The owner
is asked twice, both times off the critical path: `go` on the spec, `go` on `/ship`. Nothing in
between asks anyone anything. Design, roles and the loop in detail:
[docs/build-system.md](docs/build-system.md).

```
/build [name] <idea>     orchestrator: grill-me → PRD (docs/prd/<name>.md) → one milestone with
                         issues, each with `Blocked by #N` lines where needed and one area label
                         → preflight → waits for `go` → merges the PRD PR → starts the loop
scripts/build_serial.py  the loop, a user service with no model in it, one issue at a time:
  worker  claude -p "/issue N --orchestrated" in .claude/worktrees/build, auto mode, turn and
          budget limits; one retry with the log tail
  checks  main merged in, `generated_check` and `verify_affected`, push, `required_checks`
  review  a fresh claude -p "/review PR"; changes requested → the worker again with the
          findings (`serial_review_rounds` reviews at most)
  merge   squash-merge pinned to the approved head; anything else: label `blocked`, reason in
          a comment, dependents wait
  end     one summary comment on the `Build: <milestone>` tracking issue
```

Configure it in `.ship-kit.yml`:

```yaml
build:
  required_checks: [tests]     # job names that must pass on the approved commit (required)
  verify_main: python -m pytest -q
  worker_model: claude-sonnet-5-5
  reviewer_model: claude-opus-5-5
  advisor_model: claude-fable-5-2   # challenges the spec, decides on the council, answers a worker's question; "" = off
  serial_review_rounds: 2      # fresh reviews per issue and run
```

Keys of the removed dispatcher (`workers`, `task_manager`, `council`, `contract`, ...) in an older
`.ship-kit.yml` are ignored with one warning; a sync also deletes the files they rendered.

The kit also renders what `mattpocock-skills` expects per repository (`docs/agents/*.md`, an
`## Agent skills` block at the end of `CLAUDE.md`), so `/to-spec`, `/to-tickets`, `/tdd`
and `/code-review` work in every synced repo without a setup step. `DESIGN.md` for the
impeccable skill is the one per-repo file the kit cannot write: run `/teach-impeccable` once;
`sync.py` reminds you until it exists.

Workers and reviewers run in auto mode (never `--dangerously-skip-permissions`); the branch guard
hook still fires, `/issue --orchestrated` forbids merging, and `/review` only approves: the loop
merges the approved commit. Follow a build with `journalctl --user -u claude-build-serial@<repo> -f`.
To resume a blocked issue: answer or fix, swap `blocked` for `ready`, and start the loop again.

## License

MIT, see [LICENSE](LICENSE).
