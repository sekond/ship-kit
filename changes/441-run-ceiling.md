minor
**A ceiling for a whole run** (#441). `build.run_max_sessions` and `build.run_max_usd` end a run of the
loop, planned or direct, before the session that would pass them. Both are empty by default: a run without
them behaves as before. The loop counts every session it starts (worker, reviewer, advisor, a repeat after a
usage limit) and the cost Claude Code reports for it; a session without a figure, every Codex session
included, counts with `max_budget_usd`. At the ceiling no further session starts: a running session is not
cut off, an approved head still merges, the issue in progress is labelled `blocked` with the line that names
the total and the limit and with what stood open on it, and a later issue whose next step is a session is
listed as not started. A run counts from zero. The preflight
prints `run ceiling: …` with the scope the owner approves; `sync.py` and the loop's start (exit 9) refuse a
value that is no ceiling. Details: "A ceiling for the whole run" in `docs/build-system.md`.
