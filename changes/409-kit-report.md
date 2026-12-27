minor
### Added

- **`bin/kit-report`: what the builds on the machine did in the last seven days (#409).** It reads the timing
  record every run writes (#405), the checkouts under `~/repos` and GitHub (GET only), and prints five parts:
  per repository the runs, the issues merged and blocked and the releases; per lane the median machine time and
  the median wait for the owner; the advisor's decisions that the build counted, with links; the kit version of
  each checkout and its open sync pull requests; the three longest waits and what they waited for. It changes
  no repository and posts nothing. A week without a recorded run is one line. A repository on a kit older than
  1.75.0 writes no record and is named as such.
- **A weekly timer for it, in the new `host/` folder.** `host/kit-report.timer` and `host/kit-report.service`
  run `bin/kit-report --write` every Monday as a user unit and keep the report in
  `~/.local/state/claude-build/reports/` (`latest.md` and one file per date). `host/README.md` has the three
  commands that install it; the owner runs them once on the build machine.
