minor
- The build's advisor answers a worker's `[question]` before the owner is asked (#278). When a worker ends with
  the `blocked` label, `build_serial.py` starts one advisor session on `build.advisor_model` (limit
  `advisor_timeout_min`, new, 15), once per issue and run. It changes nothing and posts one comment: `[answer]`
  with the decision and the quoted line of the PRD, the rules or the issue it rests on, or `[owner]` with the
  question and a recommendation. An `[answer]` gives the worker one more session, outside the failure retry.
  Everything else blocks the issue as before: an `[owner]` comment, no comment, a failed session, a changed
  worktree, a second question. Always the owner's: scope, money, a source's terms, anything irreversible, a
  missing key or tool, a `Blocked by` line. The advisor's environment has none of the issue's secrets. The summary has an
  `Advisor` column. With an empty `advisor_model` nobody answers.
- `/issue` and `/review` say what an `[answer]` comment means. `scripts/build_serial.py` may now have up to 1000
  lines (950 before).

### Fixed
- `/build` step 4: the council's issue fetch is named where the council starts (with the advisor off it pointed
  at a fetch that never ran), and the council's brief says its members cannot read the code.
