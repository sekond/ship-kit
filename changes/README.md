# Changelog fragments

A PR does not edit `VERSION` or `CHANGELOG.md`. It adds one file here, `changes/<pr-or-issue>-<slug>.md`:

- First line: `minor` or `patch` (any `minor` makes the release a minor bump).
- The rest is the changelog text as it should read: a lead paragraph and/or `### Added`, `### Changed`,
  `### Fixed`, `### Removed` subsections with bullets.

`bin/kit-release` merges the fragments into one `CHANGELOG.md` section, sets `VERSION` and deletes them.
A PR that needs no entry carries the `no-changelog` label instead. This README is never consumed.
