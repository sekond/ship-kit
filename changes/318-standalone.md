minor

### Changed

- `/issue` checks the request, issue and affected area before planning. Sensitive or unclear work goes to `/build`. A clear cosmetic fix can still take the lightweight path.
- Standalone PRs need a fresh independent review and successful checks on the reviewed commit. Configure `build.required_checks` before using standalone merge. A changed head, base or review requires a new review.
