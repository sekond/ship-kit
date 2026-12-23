minor

### Changed

- Require fresh checks on each revision, including the Issue link job. Behavior changes need test evidence before and after the implementation (#321, #323).
- Reviewers receive project instructions from the base commit even when a branch changes the rules (#324).
- Give each build attempt its own summary ID so a failed restart cannot inherit a previous result (sekond/skill-kit#47).
