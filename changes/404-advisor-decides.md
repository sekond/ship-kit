minor
### Changed
- After the advisor a worker goes on with a flagged decision (#404). The advisor's one session on a
  worker's `[question]` can end with a third tag: `[decision]`, its own choice with one sentence of
  reason, where no line of the issue, the PRD or the standing rules settles the question. The worker
  gets one more session and names the decision in the pull request (`Decided without the owner:`), the
  reviewer judges it, and the run's summary lists it under "Decided without you" with the comment's
  link. The owner keeps what was the owner's: an issue on a sensitive path, every question about money
  or about authentication and secrets whatever the path, a change of scope, a source's terms, anything
  irreversible, a missing key or tool, a request for a `Blocked by` line. For the first two the loop
  does not offer the tag and does not count a `[decision]` that is posted anyway; it reads every
  `[question]` on the issue and the decision itself, with a word list of its own for a price or a login
  in everyday words (English, German, French).
- A `[decision]` counts only with the build's comment after it ("The build goes on with the advisor's
  `[decision]`"). A later worker and the reviewer take one without that comment as none.
- A worker's question in a direct run goes to the advisor as in a planned run. Before, every question
  in a direct run blocked.
- The advisor step moved from `build_serial.py` to `build_advisor.py`; the loop is at 1000 lines.
