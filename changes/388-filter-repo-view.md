patch

The first real build with the build boundary (playground, 2026-12-26) stopped at the worker's first step: the
check of its issue asks `gh repo view`, and the build's GitHub filter added `--repo` to it, which gh does not
know for that command. The worker asked, the advisor passed the question to the owner, and no code was written.

### Fixed

- A build session's `gh repo view` reaches gh with the repository as its argument. `gh repo view` of another
  repository is refused as before.
- `gh pr list --milestone` is refused by the filter with its usual message. gh has that option for issues only,
  so the call ended in gh's `unknown flag`.

### Changed

- The tests' stand-in for gh refuses `--repo` on `repo view`, as gh does. Where a real gh is installed, a test
  compares every option the filter lets through or adds with what `gh <command> --help` lists, for the commands
  of its read list and for each command the skills tell a session to run. The worker's check of its issue runs
  through the filter in its own test.
