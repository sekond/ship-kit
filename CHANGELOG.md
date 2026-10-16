# Changelog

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
