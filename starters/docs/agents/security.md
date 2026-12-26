<!-- ship-kit starter: fill in the four parts, then delete this line. While it stands, nothing in this file counts. -->
# What is sensitive in @@PROJECT@@

A session that works on an issue here reads this file before it plans, and the reviewer of a pull request
gets it with its instructions. It says what this repository has to protect, so a reviewer can tell a
harmless change from one that needs a closer look. Keep it short and concrete: one line per item, real
paths, no general advice.

## What is worth protecting

<!-- What would hurt if it leaked, got lost or changed unnoticed: accounts and logins, API keys and tokens,
     payment data, personal data, the way to production. One line each. Write "Nothing." if that is the case. -->

## Where it lives

<!-- The files and folders that hold or handle the above, from the repository's root, one per line.
     Put the same paths into `build.sensitive_paths` in `.ship-kit.yml` ([] when there are none): a change
     to one of them goes through /build and is reviewed against this file. -->

## What a session must never do here

<!-- For example: print, log or commit a secret; read a `.env` file; call the live payment or mail service
     from a test; weaken a login check to make a test pass. -->

## What is not at risk

<!-- What looks sensitive and is not, so nobody stops for it: demo data, fixtures with made-up keys, page
     text that only talks about logins or prices. -->
