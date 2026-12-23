# Check staged changes

After `git add`, run `python3 -I scripts/check_commit.py` from the repository root.
It reads the Git index, including partial stages and the first commit. A fix in the
working tree only counts after you stage it. Keep running the project's own checks.

## Enable the hook

In a trusted checkout, run `python3 -I scripts/check_commit.py --install` once per
clone. Sync never installs hooks. The installer refuses an existing pre-commit
file or a configured `core.hooksPath`. If you already manage hooks, add
`python3 -I scripts/check_commit.py || exit 1` to your shell hook before it
exits, or register the command in your hook manager without passing filenames.
Keep existing checks enabled. Run the scan after any hook that changes the index.

The installed hook runs the checkout's Python file on every commit, including in
linked worktrees. Only enable it where you trust that code and every branch has
the script. To uninstall, inspect `git rev-parse --git-path hooks/pre-commit` and
remove only the two-line hook this installer created.

## Handle findings

The check reports the file, line and Git blob ID without printing matched lines.
Remove conflict markers. Move credentials into the project's secret store, then
stage the cleaned file and rerun. If a real credential was pushed, revoke or
rotate it immediately and notify the owner privately. Keep values out of logs,
issues and reviews. For tests, construct dummy values from separate pieces.

The required `ship-kit-issue-link` job on ready pull requests checks every
changed file version in the PR history. A later deletion still leaves the earlier
commit in scope. Coordinate cleanup of the branch with the owner. To reproduce
in a full clone, run `python3 -I scripts/check_commit.py --range BASE HEAD`
with both full commit IDs. CI uses the base branch's scanner and checks the PR
scanner against the digest rendered into the workflow. On first adoption it
runs the verified PR scanner. Review workflow changes and protect that job in
branch rules.

## Coverage

These are pattern checks for conflict markers, private-key headers, common GitHub,
AWS, Google, Slack and service key formats, and long literal assignments to selected
credential fields. They inspect raw changed blobs, including binary files, without
following symlinks or retrieving submodule or Git LFS content. They do not inspect
commit messages, decode archives, validate tokens, or identify every secret.
Short, encoded or unfamiliar credentials can pass. Safe examples can also match.
Keep provider secret scanning and push protection enabled where available.
