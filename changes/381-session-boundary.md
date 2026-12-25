minor
Build sessions no longer hold the owner's GitHub login, and nothing a session wrote runs with it.

### Added

- `scripts/build_boundary.py`: every provider session, configured check and git command in the build
  checkout runs inside a Landlock allow-list. A session cannot open the GitHub login, the build's
  configuration, the main checkout's files, other repositories, the owner's caches, `~/.claude` or
  the other provider's folder. The loop refuses to start (exit 7) on a kernel without Landlock ABI 3.
  `build.boundary_read` and `build.boundary_write` add paths.
- `scripts/build_broker.py`: a session's `gh` and its `git push` and `git fetch` go to the loop, which
  runs the call with the owner's login when it is on the list for the session's role and refuses it
  otherwise. Nobody merges, closes or reaches another repository.
- `scripts/build_home.py`: each Claude Code session gets a provider folder of its own with a copy of
  the login, deleted when the session ends.

### Changed

- `.claude/worktrees/build` is a repository of its own instead of a linked worktree. The loop takes
  the commit to publish as a checked pack and pushes it by its ID from the main checkout, with git
  hooks off. The old worktree is removed at the first start.
- Caches and temp folders of a build are `~/.cache/claude-build/<repo>`, not the owner's.
- Claude Code build sessions load no account connectors (`--strict-mcp-config`) and no longer read or
  write the owner's memory.
- What remains is listed in `docs/build-credentials.md`: a session still holds its own provider's
  token and has network access.
