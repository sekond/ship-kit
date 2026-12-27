minor
### Changed

- **A standalone change is reviewed by the provider that did not write it (#412).** `standalone_review.py
  merge`, the last step of `/issue`, now takes `--author claude` or `--author codex` from the session that
  ran `/issue` and follows the loop's rule (`build.reviewer_provider`, default `other`). When Claude is the
  reviewer nothing else changes. When Codex is the reviewer the merge starts no session, because a Codex
  session runs in the build's unit only: it records the author for the build, merges nothing and names the
  next step: `/build <n>` from the main checkout on the integration branch. The direct run starts no
  worker, has Codex review the ready pull request and merges it. Where Codex cannot review on the machine,
  or the direct run would not go on with the issue (sensitive by its wording, `blocked`, no flow label, a
  `Needs:` line, an open blocker, a workflow file in the pull request), one line says why and Claude reviews.
- **The loop judges a ready head it did not push as it judges its own push.** Before the review of a pull
  request it found ready (handed over by `/issue`, or its own from an earlier run), it asks the two
  questions it asks before a push: a workflow file the issue does not name, a listed sensitive path the
  issue was not screened for. Either blocks the issue.
- `/build <n>` says `Lane: direct` for one issue whose pull request is ready and whose author the build has
  recorded, also when the issue is labelled `in-progress` or names no files: only the review and the merge are
  left. What is sensitive stays sensitive, and the owner's word for a plan still raises the lane.
- The merge stops when the build's record names another author for the issue than the session does, and
  when that record cannot be relied on. A pull request that changes any `scripts/build_*.py` is not merged
  or handed over on this path.

To do after the sync: nothing. `/issue` in a repository on this kit passes `--author` itself.
