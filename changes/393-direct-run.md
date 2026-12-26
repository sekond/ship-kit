minor
### Added

- **A direct run.** The owner names ready issues by number (`/build 23 27 78`) and the serial loop builds
  them as they read: no PRD, no preflight, no pin, no advisor, no council. The start request carries
  `issues 23 27 78` in the place of the milestone title; the installed unit is unchanged. Worker, required
  checks, the other provider's review of the exact head and the merge are as in a planned run. The loop
  holds an issue that is not labelled `ready`, has a `Needs:` line, waits for an issue outside the run, or
  whose text changes during the run; it pushes no workflow file and answers no worker question. The
  summary goes to the issue `Build: direct runs`. A planned milestone works as before
  (docs/build-system.md, "A direct run").
