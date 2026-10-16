# ship-kit

One release process for every sekond repository: issue → plan gate → PR → merge on the
owner's word → `/ship` → tag, GitHub Release, deploy check, smoke test and milestone, all in
CI. The owner says three words per change: the plan, the merge and the release.

## What it holds

- `templates/` — the files a repository runs: the `/issue`, `/ship`, `/status` and
  `/triage` commands, the branch guard hook, the Release and Issue-link workflows, issue and
  PR templates, the label taxonomy and the release scripts. Values that differ between
  repositories are `@@PLACEHOLDERS@@`.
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
   `deploy_line`, `smoke_line`, `docs_sweep`, `area_labels`, `extra_allow`.
2. `python3 sync.py /path/to/repo`, review the diff, commit it on an issue branch.
3. `python3 sync.py /path/to/repo --check` exits 1 when the repository has drifted.

## Change the kit

Edit a template here, bump `VERSION`, add a `CHANGELOG.md` line, then re-sync each
repository on its own issue branch. Never edit a rendered file in a repository: the next
sync replaces it.
