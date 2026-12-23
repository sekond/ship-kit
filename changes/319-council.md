minor

### Changed

- `/build` now waits for three distinct council assessments on sensitive or uncertain plans, even when the advisor is off. Only an explicit owner exception with a reason can waive the review for that exact proposal and report.
- Preflight, approval and restarts verify the decision against the PRD and issue scope. Keep the raw report in the build clone. Existing milestones need a new approval before restarting with this version.
