patch
- No build notice reaches the owner's phone (#292): `/build` no longer tries a push when a build ends; its report in
  the chat is the notification, and the docs say the monitor chat relays in the chat only.
- `/review` and `/issue` tell sessions to remove their scratch with `rm -r <dir>` or `rm -f <file>`, never
  `rm -rf`, which the owner's settings deny, so scratch was left behind (#293).
- `/build` keeps every qualifier of a PRD rule in its Done-when box, and puts a box in the later issue that makes
  a qualifier testable (#225). `/review` holds a finding against the PRD's acceptance criteria before it files a
  follow-up: one that breaks a criterion blocks the PR, also when the PR only makes it visible (#226). `/issue`
  says a round is addressed only after the push succeeded, with the pushed commit (#223).
