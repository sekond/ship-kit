minor
Build sessions no longer hold the owner's GitHub login, and nothing a session wrote runs with it.

### Added

- `scripts/build_boundary.py`: every provider session, configured check and git command in the build
  worktree runs inside a Landlock allow-list. A session cannot open the GitHub login, the build's
  configuration, the main checkout, other repositories or the other provider's login, and cannot write
  the repository's git config or hooks or Claude Code's settings. The loop refuses to start (exit 7)
  on a kernel without Landlock ABI 3. `build.boundary_read` and `build.boundary_write` add paths.
- `scripts/build_broker.py`: a session's `gh` and its `git push` and `git fetch` go to the loop, which
  runs the call with the owner's login when it is on the list for the session's role and refuses it
  otherwise. Nobody merges, closes or reaches another repository.

### Changed

- The loop pushes the worktree's commit by its ID from the main checkout, with git hooks off.
- Claude Code build sessions load no account connectors (`--strict-mcp-config`) and keep their state
  in `~/.claude` instead of the owner's `~/.claude.json`.
