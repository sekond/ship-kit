patch
Codex in the serial loop: what the second independent review of #384 named, and two points from the Codex program itself.

### Fixed

- A Codex session's commands get the environment the loop built (`shell_environment_policy.inherit=all`,
  `ignore_default_excludes=true`). Codex has a filter that drops variables with `KEY`, `SECRET` or `TOKEN`
  in their name, among them the key of the build's GitHub filter, without which `gh` and `git push` are
  refused. Whether that filter is on by default in Codex 0.169.0 was not determined; the loop no longer
  depends on it.
- An issue that needs any variable named `OPENAI_…` or `CODEX_…` is not given to a Codex worker (before:
  only `OPENAI_API_KEY` and `CODEX_API_KEY`). The program names `CODEX_ACCESS_TOKEN` next to those two
  as a login from its environment, and `OPENAI_BASE_URL`; neither was tried.
- What keeps Codex from an issue is said before the issue is recorded as Codex's, so the issue can still
  go to Claude: also when the owner's word ends during a run.
- `python3 scripts/build_session.py wrote 07 claude` no longer replaces the record of issue 7.
- The author record must be a file of the owner that nobody else can write, like the owner's lists.
- A state folder that cannot be written or read blocks with the path and the way out.
- A session whose record folder is too full to read counts as one that worked, never as one that did
  nothing; the newest entries are read first.
- The journal says when a provider continues a branch without a record because the build block names the
  reviewer. `/build` names every reason of exit 8.
