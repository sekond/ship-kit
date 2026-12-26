patch
### Fixed

- A Claude session of the build no longer takes over `advisorModel` from the owner's
  `~/.claude/settings.json`. With it set, a Claude worker or reviewer session could call Claude Code's
  built-in advisor on that model: the log said "unexpected model", the summary named two models, and the
  advisor made up more than half of the session's cost at list price (53 to 82 % in the builds of
  26 December). Codex sessions were not affected.
