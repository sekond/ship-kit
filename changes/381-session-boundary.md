minor
Build sessions no longer hold the owner's GitHub login, and a session leaves nothing to the next one but its commit.

### Added

- `scripts/build_boundary.py`: every provider session, configured check and git command in the build
  checkout runs inside a Landlock allow-list. A session cannot open the GitHub login, the build's
  configuration, the main checkout's files, other repositories, the owner's caches, `~/.claude`,
  stored logins of git, npm, pip, uv and cargo, the owner's terminals or the other provider's folder.
  No process a command started outlives it. The loop refuses to start (exit 7) when the boundary cannot
  be set up, or where a session could reach the owner's service manager or a container daemon's socket
  and have a program started outside it: outside the build unit, that is.
  `build.boundary_read` and `build.boundary_write` add paths.
- `scripts/build_broker.py`: a session's `gh` and its `git push` and `git fetch` go to the loop, which
  runs the call with the owner's login when it is on the list for the session's role and carries the
  session's key, and refuses it otherwise. Nobody merges, closes or reaches another repository.
- `scripts/build_home.py`: each Claude Code session gets a provider folder of its own with a copy of
  the login, deleted when the session ends.
- A commit that changes `.github/workflows/` or `.github/actions/` is pushed only when the approved
  issue names those files on its `Files:` line.

### Changed

- The serial loop works in `.claude/worktrees/serial`, a repository of its own, instead of the linked
  worktree `.claude/worktrees/build`, which it leaves as it is. Its git metadata is made anew before
  every step, and a reviewer or advisor starts in an emptied folder with the pushed commit. The loop
  takes the commit to publish as a checked pack and pushes it by its ID from the main checkout.
- Caches and temp folders of a build are `~/.cache/claude-build/<repo>/<role>`, not the owner's. A
  review installs its dependencies afresh.
- A session has no pseudo-terminals and reads no `~/.npmrc`, pip or uv settings unless
  `build.boundary_read` names them.
- Claude Code build sessions load no account connectors (`--strict-mcp-config`) and no longer read or
  write the owner's memory.
- What remains on one account is listed in `docs/build-credentials.md` ("What remains"): among it the
  provider's token, `chmod`, unix sockets the unit does not hide, and `/dev/shm`.
