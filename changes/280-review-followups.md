patch
- Follow-ups from the reviews of the advisor and kit-status work (#280): a block comment after the advisor shows
  the end of the worker's log again, not the advisor's; the summary's `Advisor` column says `did not finish` also
  when a failed read of the pushed branch ends the step; `/issue` and `/review` count an `[answer]` only from the
  owner or a collaborator, as the loop does; `bin/kit-update` excludes only the loop's own worktree
  (`/.claude/worktrees/build/`), so other untracked files there stay visible, and its docstring and the docs name
  the exclude.
- Tests: the outage test now fails without the retried branch read, the detached notify case detaches reliably, and
  a hanging notify command is checked to be gone after the kill.
