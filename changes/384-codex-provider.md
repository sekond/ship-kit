minor
Claude Code and Codex both implement and both review in the serial loop; a pull request is reviewed by the provider that did not write it.

### Added

- `scripts/build_provider.py`: `build.worker_provider` (`claude` by default; `prepare '<title>' codex`
  sets it for one start), `build.reviewer_provider` (`other` by default: the provider that did not write
  the pull request; or `claude`, `codex`) and `build.codex_model`. An issue stays with the provider of
  its first worker session until its pull request is merged; the loop keeps that in
  `~/.local/state/claude-build/<repo>/authors.json`. A file there that cannot be read stops the build
  instead of counting as empty.
- A Codex session runs in the same boundary, checkout and GitHub filter as a Claude Code session, with a
  fresh `CODEX_HOME` that holds a copy of the subscription login (never `OPENAI_API_KEY`). It gets none
  of the owner's Codex settings, hooks, history or personal skills (`~/.agents/skills`).
- `~/.config/claude-build/codex-sessions`: the owner's list of repositories whose builds may start Codex.
  Codex's own command sandbox cannot start on the build host, so the loop starts Codex with it off,
  inside the build boundary and unit, and only for a listed repository.
- The run summary names per issue who built and who reviewed, with the model.
- `python3 scripts/build_session.py providers [claude|codex]` says, without starting anything, why a
  provider the build needs cannot run here. `/build` asks it before it starts the unit: a start the loop
  refuses leaves the unit `failed`.
- An issue whose `Needs: env:` names `OPENAI_API_KEY` or `CODEX_API_KEY` is not given to a Codex session,
  which would sign in with that key and be billed per use: the issue is blocked with that reason.

### Changed

- **After the sync a repository reviews on Codex by default.** Its serial build refuses to start (exit 8,
  with the reason) until the owner lists the repository in `~/.config/claude-build/codex-sessions`
  (mode 600) or sets `reviewer_provider: claude` in its build block.
- **With `reviewer_provider: other`, an issue whose branch `issue-<n>` exists from an earlier build is
  blocked until the owner says who wrote it:** `python3 scripts/build_session.py wrote <n> claude` in the
  main checkout (for a serial build before this release it was Claude). The loop no longer assumes it.
- The build checkout also gets an identity the main checkout gives as `author.*`/`committer.*`.
- `python3 scripts/build_isolation.py prepare` refuses a routed title on a host with the unified
  controller before the unit starts.
- `prepare` replaces a milestone file that holds comment lines before the title, as the unified
  controller's migration left for every repository.
