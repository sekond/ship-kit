patch
The hand-over of a standalone change to the build asks about more of what a direct run stops at (#446). Each of
these was handed over although the run then stopped; now Claude reviews in the session and one line says why.

### Fixed

- An issue whose title begins with `Build: `, which a direct run takes for a tracking issue and refuses.
- A pull request whose text holds a second closing word (`fixes #5` next to `Closes #9`). The loop's review
  blocks it; the rule is now one function, `build_review.closes`, asked on both sides.
- A `Blocked by` line that names an issue that cannot be read: the merge ended with a bare
  `Stop: CalledProcessError`. Such a blocker now counts as not done.
- An issue the lane would call `planned` is no longer called `direct` on the strength of its ready pull
  request when that pull request renamed a workflow file out of `.github/workflows/`, or changes a listed
  sensitive path the issue does not name. An issue that is `direct` by its own text (a `Files:` line, the
  label `ready`) is still called that whatever its pull request holds; the run then stops with the reason.
- The stop on two recorded authors says which way out works: `reviewer_provider: claude`. Where Codex can
  review, naming `codex` does not get past it, and the message and the docs no longer suggest that it does.

`docs/build-system.md` lists what the hand-over still does not ask: a conflict with the integration branch and
the repository's `generated_check` and `verify_affected`, which the loop finds when it prepares the branch.
