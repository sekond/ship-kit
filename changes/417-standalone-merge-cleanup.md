patch
### Fixed

- **A standalone `/issue` merge clears what it left behind (#417).** After a confirmed merge,
  `standalone_review.py merge` removes `in-progress` from the issue and deletes the remote branch `issue-N`
  when it still points at the reviewed head, as the loop does for its own issues. A branch that moved stays,
  with one line that says so. What could not be done is named in one line, and the merge stands.
