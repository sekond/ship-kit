minor
### Added
- A run records how long each phase took (#405). The loop writes one line per event (worker, revision,
  checks, review, advisor, merge, blocked, a pause at a usage limit) to
  `~/.local/state/claude-build/<repo>/timing.jsonl`, and the planning steps add theirs (snapshot, passed
  preflight, the first step after `go`). A line holds numbers, phase names, times and provider names only.
  The run's summary shows minutes per phase and issue and two totals: the machine's time and the time
  spent waiting for the owner before the run's first step: the time since an earlier run left an issue
  this run takes up (a block, an interruption) or, when there is none, the time from the passed
  preflight to `go` in a plan's first run.
