patch
### Fixed

- **The lane section of the build skill says what to do in three cases it left open (#429).** For issues
  named by number whose lane is `planned`, the session goes on with step 1 when the owner asked for a plan
  and asks otherwise. After step 5 the lane command runs with `--asked sensitive` when the owner asked for
  the council.
- **A `Files:` glob that begins with a wildcard is no direct run when it can reach a workflow file (#429).**
  `**/*.sh` or `?github/workflows/a.yml` were tried against `.yml` names only, so the lane said `direct`
  where the loop's push check then refused the file. The lane now asks whether any file below
  `.github/workflows/` or `.github/actions/` can match, and says "names files by a pattern that can match a
  workflow file". A glob with a `*` at both ends counts when it stands in backticks (`` `*deploy*` ``);
  outside them it is read as an emphasised word, as GitHub shows it. An entry such as `.github/?/a.yml`,
  which cannot reach either folder, no longer counts.
