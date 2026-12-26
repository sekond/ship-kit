patch
### Fixed

- A Claude session of the build no longer takes over `advisorModel` from the owner's
  `~/.claude/settings.json`. With it set, every worker and reviewer session called Claude Code's built-in
  advisor on that model: the log said "unexpected model", the summary named two models, and the advisor
  used more than half of the session's allowance (53 to 82 % in the builds of 26 December).
