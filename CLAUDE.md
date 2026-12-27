# ship-kit

The kit every product repository is rendered from (`sync.py` + `templates/`), including the
autonomous build (`templates/scripts/build_serial.py`). A defect here reaches every running build, so
the kit's own changes get the checks it enforces elsewhere:

- Test: `python3 -m pytest -q -n 4 tests` (needs `pytest-xdist`; the serial loop runs against fake `gh`
  and `claude` over real git).
- Every PR gets an **independent review** by a fresh session that did not write it: it reads the
  diff and the rendered templates, runs the tests, and posts one PR comment starting with
  `**Independent review: approve**` or `**Independent review: changes**`, then a line
  `Reviewed head: <sha>` naming the exact commit it read, then its findings. Any push after
  that needs a new review of the new head.
- Merge only with `bin/merge-pr <n>`: it refuses unless the checks finished green on the head and
  the latest independent review approves that same head. Never merge while CI is queued or running.
  It also refuses a PR behind `main`: merge `main` into the branch first, so the tested tree is
  the tree that lands (`main` gets no CI run of its own).
- One PR per change, based on `main`: stacked PRs need a re-sync, new CI and a new review after
  each merge below them.
- A release that changes `build_serial.py` or a skill is run once on a small repository, watched, before
  it is synced everywhere.
- A PR never edits `VERSION` or `CHANGELOG.md`. It adds `changes/<pr-or-issue>-<slug>.md` (first line
  `minor` or `patch`, then the changelog text; see `changes/README.md`), or carries the `no-changelog`
  label. `bin/merge-pr` refuses anything else. Release: `bin/kit-release` turns the fragments into a
  draft `release-X.Y.Z` PR (VERSION, CHANGELOG.md, fragments deleted); it gets the independent review
  like any PR, then `bin/merge-pr <n>`, then `bin/kit-update`.
- `bin/kit-status <repo>` says, without changing anything, whether a repository is on the current kit and
  what `bin/kit-update` would do with it; `/build` runs it first.
- `bin/kit-report` prints, without changing anything, what the builds on this machine did in the last seven
  days. A weekly timer ([host/](host/README.md)) keeps it in `~/.local/state/claude-build/reports/latest.md`:
  show that file when the owner asks for the report. It names private repositories and is posted nowhere.
- Rolling out to the product repositories is `bin/kit-update` on the build machine. It opens sync PRs for review
  and leaves integration checkouts unchanged until the owner fast-forwards after merge. It refuses while
  `changes/` holds unreleased fragments (`--unreleased` overrides; it then stamps the old version). It
  skips a repository whose build is running; with `--force` the running loop keeps its script and the
  next start uses the new one.
