minor
### Added
- Each repository gets `docs/agents/security.md`: what it has to protect, where that lives, what a session
  must never do there and what is not at risk (#400). `sync.py` writes the kit's starter where the file is
  missing and never changes an existing one; `sync.py --check` reports a missing one. A session on `/issue`
  reads the file before it plans, and the reviewer gets it from the base commit with the other standing
  instructions. While the file still begins with the starter's first line, nothing in it counts. The file
  is not called `SECURITY.md`, because GitHub shows a file of that name as the repository's public
  security policy.
- `bin/kit-status <repo>` says when that file is still the unedited starter, and names each entry of
  `build.sensitive_paths` that matches no tracked file, so a misspelt one is seen.
