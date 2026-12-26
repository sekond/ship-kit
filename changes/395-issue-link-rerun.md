patch
### Fixed

- A pull request whose text is corrected without a new commit no longer stalls its issue. GitHub then runs
  Issue link again on the same head, and the loop called two results of `ship-kit-issue-link` on one head
  ambiguous: it waited `serial_check_wait_min` twice (an hour by default) and blocked the issue although every
  check was green. Now the loop counts the result of that workflow's newest run on the head
  (`build_review.head_runs`), when all its runs there belong to the one pull request the commit is the head
  of. A result of that name from any other workflow, head, event or pull request stays ambiguous, as before,
  and the standalone `/issue` merge reads the checks as strictly as before.
