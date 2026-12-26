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
path and an HTTPS `live_version_url`. Keep integration separate from automatic production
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

`/build` turns one request into one milestone and builds it without a human between two approvals: the
owner's `go` on the specification and the owner's `go` on `/ship`. The loop that does the work,
`scripts/build_serial.py`, is a script with no model in it. Claude Code and Codex both implement and both
review, and a pull request is reviewed by the provider that did not write it. The full description is
[docs/build-system.md](docs/build-system.md).

### Which route

Screen risk before sizing. Money, authentication, security, stored data, new sources and unclear changes
go through `/build`, whatever their size. A clearly low-risk change can take `/issue`, and still gets a
separate reviewer on the tested commit. Both routes require `build.required_checks` and a successful
Issue link job. Under `## Verification`, use `Red: <command> failed <result>` and
`Green: <command> passed <result>` for behavior changes. Other work needs a specific `Not applicable:`
reason.

### From request to merged milestone

1. **Kit and engine.** `bin/kit-status <repo>` says whether the repository is on the current kit.
   `python3 scripts/build_isolation.py engine` says which engine builds it (see "Before the first build").
2. **Plan.** `/build` maps the code it will touch, writes the PRD (`docs/prd/<name>.md`) and files one
   milestone with its issues: Done-when boxes that each name a command, one area label, a
   `Needs: env:NAME` line per secret, `Blocked by #N` for real dependencies. A preflight checks all of it.
3. **Second opinion.** A fresh advisor session that did not write the plan challenges it. Plans that
   touch money, authentication, security, stored data or new sources, unclear plans and plans of more
   than eight issues also go to a council of three further models, or the owner records a specific
   exception for that proposal. A council that cannot be reached is recorded as unavailable and the owner
   is told before the approval.
4. **`go`.** The approved scope is frozen with the digests of the PRD and of every issue, verified
   against the reviewed commit and pinned in a local git ref. A later edit needs a new approval.
5. **The loop**, one issue at a time, blockers first:

   ```
   worker  /issue N --orchestrated in .claude/worktrees/serial, on Claude Code or Codex;
           one retry with the log tail; a `[question]` goes to the advisor once
   checks  integration branch merged in, `generated_check` and `verify_affected`, push,
           `required_checks`
   review  a fresh /review session on the other provider; changes requested → the worker
           again with the findings (`serial_review_rounds` reviews at most)
   merge   squash-merge pinned to the approved head; anything else: label `blocked`, reason
           in a comment, dependents wait, independent issues go on
   end     one summary comment on the `Build: <milestone>` tracking issue: per issue the
           result, who built it and who reviewed it, with the model
   ```

6. **Report.** `/build` reads the summary and reports what merged, what is blocked and why. To resume a
   blocked issue: answer or fix, swap `blocked` for `ready`, and start the loop again. It continues from
   GitHub's state.

The owner approves the release separately, with `/ship`.

### What a build session can reach

Every worker, reviewer and advisor session, every configured check and every git command in the build
checkout runs inside an allow-list of paths that the kernel enforces (Landlock; no extra account, no
root). A session works in a checkout of its own and gets a provider folder that is deleted when it ends.
It cannot open the GitHub login, the main checkout's files and `.env`, other repositories or the owner's
caches, memory and stored logins, and no process it started outlives it.

A session holds no GitHub login. Its `gh`, `git push` and `git fetch` go to the loop, which runs a call
with the owner's login when it is on the list for the session's role and refuses it otherwise. A worker
can push its own `issue-N` branch and open its pull request; a reviewer can post its review. Nobody but
the loop merges, and it merges only a commit the reviewer approved whose required checks passed on it.

This narrows what a session can do; it does not make untrusted work safe. A session still holds its
provider's token and has network access, and everything runs on one account.
[docs/build-credentials.md](docs/build-credentials.md#what-remains) lists what remains. Keep work whose
issues or dependencies are not trusted off the build machine.

Claude Code sessions run in auto mode, never with `--dangerously-skip-permissions`. Codex's own command
sandbox cannot start on the build host, so the loop starts Codex with it off, inside the same
boundary, and only for repositories the owner listed.

### Before the first build

Three things are the owner's to say, so no session and nothing in the kit says them. Without the first
or the third the loop refuses to start, with the reason; without the second it blocks that one issue and
builds the rest.

- **Codex as reviewer.** `reviewer_provider: other` is the default. The build starts only when the
  repository's folder name is a line in `~/.config/claude-build/codex-sessions` and a Codex subscription
  login exists; otherwise exit 8. Without Codex, set `reviewer_provider: claude`.

  ```bash
  install -m 600 /dev/null ~/.config/claude-build/codex-sessions   # once; skip when the file exists
  echo '<repo>' >> ~/.config/claude-build/codex-sessions
  ```

- **Branches from an earlier build.** With `reviewer_provider: other`, an issue whose branch `issue-<n>`
  already exists is blocked until the owner says who wrote it:
  `python3 scripts/build_session.py wrote <n> claude` (or `codex`) in the main checkout.
- **A host with the unified controller.** There the serial loop starts only for repositories listed in
  `~/.config/claude-build/serial-engine`, made the same way. See
  [docs/build-system.md](docs/build-system.md), "On a host that also has the unified controller".
- **Does it all hold?** `python3 scripts/build_session.py providers` says, without starting anything,
  why a provider the build needs cannot run.

### Configure it

In `.ship-kit.yml`; every key is in [docs/build-system.md](docs/build-system.md), "Configuration".

```yaml
build:
  required_checks: [tests]     # job names that must pass on the approved commit (required)
  verify_main: python -m pytest -q
  worker_provider: claude      # who implements: claude | codex (`prepare '<title>' codex` for one start)
  reviewer_provider: other     # who reviews: the provider that did not write the pull request (or claude | codex)
  worker_model: claude-sonnet-5-6
  reviewer_model: claude-opus-5-6
  codex_model: gpt-6.3-astra   # the model of a Codex worker or reviewer session
  advisor_model: claude-fable-5-2   # the plan, worker questions and interruption advice; falls back to Opus 5.6
  serial_review_rounds: 2      # fresh reviews per issue and run
```

Keys of the removed dispatcher (`workers`, `task_manager`, `council`, `contract`, ...) in an older
`.ship-kit.yml` are ignored with one warning; a sync also deletes the files they rendered. Existing
version 1 approval manifests need fresh approval: follow the [migration steps](docs/build-system.md)
before resuming a milestone.

### Limits

- A start names one worker provider for the issues it begins, and an issue stays with the provider of
  its first worker session until its pull request is merged.
- The advisor is always Claude.
- A Codex session has the time limit of its role; `max_turns` and `max_budget_usd` are Claude Code's.
- Follow-ups a reviewer files are built by a later run, not the same one.

Follow a build with `journalctl -u claude-build-serial@<repo> -f`.

### Skills from outside the kit

The kit also renders what `mattpocock-skills` expects per repository (`docs/agents/*.md`, an
`## Agent skills` block at the end of `CLAUDE.md`), so `/to-spec`, `/to-tickets`, `/tdd`
and `/code-review` work in every synced repo without a setup step. `DESIGN.md` for the
impeccable skill is the one per-repo file the kit cannot write: run `/teach-impeccable` once;
`sync.py` reminds you until it exists.

## License

MIT, see [LICENSE](LICENSE).
