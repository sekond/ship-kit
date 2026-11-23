minor
Versions and the changelog are now set at release time, not in every PR (#234), so two open PRs no longer conflict on `VERSION` and `CHANGELOG.md`.

### Added

- `changes/<n>-<slug>.md` fragments: a PR's first line is `minor` or `patch`, the rest is its changelog text (format in `changes/README.md`).
- `bin/kit-release`: builds the `## [X.Y.Z]` section from the fragments, sets `VERSION`, deletes them and opens a draft `release-X.Y.Z` PR; `--dry-run` only prints it.
- `bin/merge-pr` refuses a PR that edits `VERSION` or `CHANGELOG.md` off a `release-*` branch, a PR with neither a fragment nor the `no-changelog` label, and a `release-*` PR that changes anything but those two files and the fragments it deletes.
- `bin/kit-update` refuses to roll out while fragments are unreleased (`--unreleased` overrides and stamps the old version).

### Removed

- `bin/merge-train`: with nothing to renumber, PRs merge one by one.
