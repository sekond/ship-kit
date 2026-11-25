minor
- `bin/kit-status <repo>` says, without changing anything, whether a repository is on the current ship-kit
  (#283): the kit checkout against its origin, the version the repository is stamped with, whether its rendered
  files match, unreleased fragments, and `next:`, the one command that brings it up to date or why
  `bin/kit-update` would skip it. `/build` runs it before anything else: when the answer is `bin/kit-update
  <repo>` it runs that and reads the re-rendered skill again; otherwise the owner decides whether to build on the
  old kit. The gate gets a `Kits` line.

### Fixed
- `bin/kit-update` no longer skips a repository as "uncommitted changes" because of the build loop's own untracked
  worktree folder `.claude/worktrees/` (repositories that do not ignore it, such as gutes-brot). It keeps the folder
  out of its commit through the clone's `.git/info/exclude`, so it never goes out as a gitlink; tracked files there
  still count as changes.
