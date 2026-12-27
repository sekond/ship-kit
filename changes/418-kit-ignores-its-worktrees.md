patch
### Fixed

- **A worktree in the kit checkout no longer makes the kit look changed (#418).** Work on the kit and every
  independent review happen in `.claude/worktrees/<topic>` of the kit checkout. While one existed,
  `bin/kit-status` ended every repository's report with "has local changes" and exit 1, and `bin/kit-update`
  refused. The kit's `.gitignore` now sets that folder aside. Any other change in the checkout, tracked or
  not, still makes both refuse.
