patch
### Fixed

- `bin/merge-pr` reads the PR's file list tab-separated and `bin/kit-release` lists fragments with
  `git ls-tree -z`, so a file name with a space is read whole: renaming VERSION to `x VERSION` or
  deleting a fragment `changes/a b.md` no longer slips past the release rules (#264 review).
