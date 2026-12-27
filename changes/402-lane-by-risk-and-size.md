minor
### Added
- **`/build` chooses the lane by risk and size and says it (#402).** Before anything starts it prints
  `Lane: <lane>, because <reason>`: direct for one to three `ready` issues that name their files, touch
  nothing sensitive and leave no decision open; planned for more, or for an issue a worker cannot start
  from as it reads; sensitive, planned with the council, as soon as one issue touches a path on
  `build.sensitive_paths` (or names one of the two subjects where the repository keeps no list). One
  function decides (`lane` in `build_risk.py`, `python3 -B scripts/standalone_review.py lane <numbers>`).
  The owner's word raises the lane and lowers none. A small request in words is filed as an issue and
  started on the same message when its lane is direct.
### Changed
- A direct run does not start when one of the named issues is sensitive, also when the owner names its
  number (exit 5, nothing changed).
- A branch that changes a path on `build.sensitive_paths` while its issue was not judged sensitive is not
  pushed, in a direct run and in a planned one. Only where the repository keeps the list.
- `/issue` judges by the same call as the lane; its own limits (one or two issues, a test job, no
  `Files:` line needed) are unchanged.
