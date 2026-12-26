patch
### Fixed

- Whatever the loop could not read of a Codex session's record (more than 4 MiB of one file, a closed
  folder or file, a link) makes the session one that acted, so a usage limit after it is a failure and
  not a wait that repeats half-done work.
- The messages about an unusable author record name the folders above the file, and
  `python3 scripts/build_session.py wrote` prints the same way out. `wrote` refuses issue 0 and a
  number that is none.
- A review Codex cannot give no longer says Claude wrote a pull request whose author is not recorded.
