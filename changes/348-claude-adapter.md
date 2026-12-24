patch
### Changed

- Extracted Claude Code session handling for workers, reviews and advice. Existing builds keep their configured models and limits. A usage limit after a tool call no longer triggers an immediate replay of that session.
