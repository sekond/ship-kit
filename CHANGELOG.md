# Changelog

## [1.1.0] — 2026-10-16

### Added

- `firebase_project` in `.ship-kit.yml`: the Release workflow deploys the tagged commit to
  that Firebase project's live channel, and warns and skips while
  `FIREBASE_SERVICE_ACCOUNT` is not set. `deploy_workflow` keeps the confirm mode (#3).
- The smoke command runs with `$VERSION` set to the released version (#3).
- Per-repo switches for text that differed between repositories: `verify_command`,
  `draft_prs`, `readme_sweep`, `version_file` (the mirrored version file and its drift
  check), and the area list in the issue templates and `/triage`, taken from
  `area_labels`. Templates take `@@IF key@@ … @@ELSE@@ … @@ENDIF@@` blocks (#3).

### Changed

- Workflow values are rendered as JSON strings, so a command with quotes or `$` stays
  intact; the kit's tests read the rendered workflow (#3).

## [1.0.1] — 2026-10-16

### Fixed

- The tag job tags main's head when GitHub refuses the release merge because a workflow
  file changed after it, provided `VERSION` there still holds the version, and says so in
  the run log (Wattlas #754).

## [1.0.0] — 2026-10-16

### Added

- The kit moves to its own repository, `sekond/ship-kit`, after `sekond/sbrain-workspace`
  was retired. `sync.py` renders the templates into a repository from its `.ship-kit.yml`
  and checks one for drift with `--check`.
- The Release workflow tags the release itself. It runs when the release merge changes
  `VERSION` on `main`, creates and pushes `vX.Y.Z` on that commit, then publishes the GitHub
  Release, confirms the deploy, smoke-checks production and files the closed issues under a
  closed `vX.Y.Z` milestone. `/ship` pushes no tag, so a release cut from a Claude Code
  session on the web needs no step from the owner after "go" (Wattlas #749).
