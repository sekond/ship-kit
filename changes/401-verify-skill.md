minor
### Added
- Each repository gets a verify skill, `.claude/skills/verify/SKILL.md`: how a session proves a change
  works there, from the checks a command can run to starting the application, looking at it on the build
  machine and the check after a release (#401). `sync.py` writes the kit's starter once, where the
  repository has no verify skill or command of its own and its `verify_command` is not `/verify`; a
  repository that uses `/verify` keeps its own and gets nothing. The worker follows the skill before its
  pull request is ready and the reviewer follows it from the base commit. `verify_command` is still run
  once. A repository with `/verify` gets no verify skill and keeps its own. An empty `verify_command`
  is refused by `sync.py`.
- The pull request template has a `Not checked:` line for what nobody could check, and the reviewer
  looks at those points itself where it can.
- `bin/kit-status <repo>` says when the verify skill is still the unedited starter.
