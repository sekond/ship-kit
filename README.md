# ship-kit

One release process for every sekond repository: issue → plan gate → PR → merge on green →
`/ship` → tag, GitHub Release, deploy check, smoke test and milestone, all in
CI. The owner approves the plan and the final release candidate. Build merges require review and passing checks.
A repository that sets `integration_branch` adds the owner's `merge` word for each promotion hop.

## What it holds

- `templates/` — the files a repository runs: the `/issue`, `/ship`, `/status`,
  `/triage`, `/build` and `/review` skills (`.claude/skills/<name>/SKILL.md`), the branch
  guard hook, the serial build loop (`scripts/build_serial.py`) and its preflight, the Release and Issue-link
  workflows, issue and PR templates, the label taxonomy and the release scripts. Values that differ between repositories are `@@PLACEHOLDERS@@`.
- `starters/` — files `sync.py` writes once, where a repository has none, and never changes after that:
  the repository owns them (`docs/agents/security.md`, what is sensitive there; `.claude/skills/verify/SKILL.md`,
  how a session proves a change works there).
- `kit/settings.json` — the allowed commands and hooks every repository shares.
- `sync.py` — renders the templates into a repository from its `.ship-kit.yml`.

## Releases tag themselves

`/ship` prepares a release PR and records the exact repository, PR, base, head, tree,
version, checks and critical acceptance results. Show the candidate and its digest to
the owner. If it changes after approval, repeat verification and get a new decision.
The helper pins the merge to the head and verifies the returned commit's parents and tree.
GitHub checks the head atomically. A base change during the merge can only be detected
afterward. Stop on any mismatch and inspect the merge and any resulting deployment.

The push that changes `VERSION` on `main` starts `release.yml`. Follow the run for
that merge SHA. A starter version of `0.0.0` skips publication.

1. **Tag.** Validate the deployment settings and bind `vX.Y.Z` to the version-setting commit
   on main's first-parent history. A conflicting tag or refused push stops the release.
2. **Publish.** Use the verified commit for the release notes and every downstream checkout.
3. **Deploy.** Deploy that commit to Firebase or verify the configured external deployment.
4. **Smoke.** Require the live version marker and run any extra checks. Publication-only
   projects explicitly skip production claims.
5. **Reconcile.** Read all PR links before filing issues. Verify the complete membership
   before closing the version milestone. Correct failed or incomplete lookups and retry.

Prefer rerunning the failed job on the original release run. For a manual retry on
`main`, the optional tag must match the current version. Never move a refused tag.
Check the original merge SHA and the actual job results before reporting success.

Before upgrading a consumer, review [release configuration and migration](docs/release-verification.md).
Set `publication_only: true` for publication without deployment, or configure the production
path and an HTTPS `live_version_url`. A static site can release every merge by itself
(`release_on_merge: true`, same document). Keep integration separate from automatic production
pushes. If a hosting service deploys every push on the integration branch, disable that
behavior or require an explicit production approval before automating merges.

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
| `deploy_workflow` as a list | Each workflow must confirm the verified commit. For path-filtered workflows, declare the complete deploy inputs in `deploy_paths` to allow a proven identical earlier deployment. |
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

Screen risk before sizing. Sensitive changes go through `/build`: authentication and
secrets, money and payments, by the paths in `build.sensitive_paths` or, without that
list, by wording. So does a change that leaves a decision open. An `/issue` still gets a
separate reviewer on the tested commit. Both routes require `build.required_checks`
and a successful Issue link job. Under `## Verification`, use
`Red: <command> failed <result>` and `Green: <command> passed <result>` for behavior
changes. Other work needs a specific `Not applicable:` reason.

Before approving a sensitive milestone, review three distinct council responses
or record a specific owner exception for that proposal. Existing version 1 manifests
need fresh approval. Follow the [migration steps](docs/build-system.md)
before resuming a milestone. The owner approves the release separately.

See the build design and role descriptions in
[docs/build-system.md](docs/build-system.md).

```
/build [name] <idea>     orchestrator: grill-me → PRD (docs/prd/<name>.md) → one milestone with
                         issues, each with `Blocked by #N` lines where needed and one area label
                         → preflight → waits for `go` → merges the PRD PR → starts the loop
scripts/build_serial.py  the loop, an isolated system service with no model in it, one issue at a time:
  worker  claude -p "/issue N --orchestrated" in .claude/worktrees/serial, auto mode, turn and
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
  worker_model: claude-sonnet-5-6
  reviewer_model: claude-opus-5-6
  advisor_model: claude-fable-5-2   # planning, worker questions and interruption advice. Falls back to Opus 5.6
  worker_provider: claude      # who implements: claude | codex
  reviewer_provider: other     # who reviews: the provider that did not write the pull request (or claude | codex)
  serial_review_rounds: 2      # fresh reviews per issue and run
  run_max_sessions: 40         # optional: the sessions one run may start; the run ends there
  run_max_usd: 100             # optional: what one run's sessions may cost in all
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
