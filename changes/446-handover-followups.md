patch
The hand-over of a standalone change to the build asks about more of what a direct run stops at (#446). Each of
these was handed over, or called `direct` by the lane, although the run then stopped; now Claude reviews in the
session and one line says why.

### Fixed

- An issue whose title begins with `Build: `, which a direct run takes for a tracking issue and refuses.
- A pull request whose text holds a second closing word (`fixes #5` next to `Closes #9`). The loop's review
  blocks it; the rule is now one function, `build_review.closes`, asked on both sides.
- A `Blocked by` line that names an issue that cannot be read: the merge ended with a bare
  `Stop: CalledProcessError`. Such a blocker now counts as not done.
- The lane no longer says `direct` for a pull request that renamed a workflow file out of
  `.github/workflows/`, or that changes a listed sensitive path its issue does not name.
- The stop on two recorded authors says which way out works: `reviewer_provider: claude`. Naming `codex`
  does not get past it, and the message and the docs no longer suggest that it does.

`docs/build-system.md` lists what the hand-over still does not ask: a conflict with the integration branch and
the repository's `generated_check` and `verify_affected`, which the loop finds when it prepares the branch.
