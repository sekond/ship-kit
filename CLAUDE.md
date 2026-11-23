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
- Several approved PRs can land together with `bin/merge-train <pr> ...`: one train PR, one short
  review of the merges, one CI run, then `bin/merge-pr <train>` and `bin/merge-train --close <train>`.
- One PR per change, based on `main`: stacked PRs need a re-sync, new CI and a new review after
  each merge below them.
- A release that changes `build_serial.py` or a skill is run once on a small repository, watched, before
  it is synced everywhere.
- Bump `VERSION` and add a `CHANGELOG.md` section in the same PR. Rolling out to the product
  repositories is `bin/kit-update` on the build machine. It skips a repository whose build is
  running; with `--force` the running loop keeps its script and the next start uses the new one.
