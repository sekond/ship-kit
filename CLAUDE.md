# ship-kit

The kit every product repository is rendered from (`sync.py` + `templates/`), including the
autonomous build (`templates/scripts/build.py`). A defect here reaches every running build, so
the kit's own changes get the checks it enforces elsewhere:

- Test: `python3 -m pytest -q tests` (the dispatcher runs against fake `gh` and `claude` over real git).
- Every PR gets an **independent review** by a fresh session that did not write it: it reads the
  diff and the rendered templates, runs the tests, and posts one PR comment starting with
  `**Independent review: approve**` or `**Independent review: changes**` plus its findings.
- Merge only with `bin/merge-pr <n>`: it refuses unless the checks finished green on the head and
  the independent review is there. Never merge while CI is queued or running.
- Bump `VERSION` and add a `CHANGELOG.md` section in the same PR. Rolling out to the product
  repositories is `bin/kit-update` on the build machine; running dispatchers pick up the new
  `scripts/build.py` by themselves.
