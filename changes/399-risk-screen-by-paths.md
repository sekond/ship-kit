minor
What counts as sensitive follows the owner's decision of 26 December: authentication and secrets, money and
payments. Where a repository lists the paths that hold them, the paths decide and the wording does not.

### Added

- `build.sensitive_paths`: globs of where authentication, secrets and money live in a repository (`[]` when
  it has none). A change to a listed path goes through `/build` and the council whatever its wording; a change
  elsewhere does not, whatever its wording. Not set: wording about those two areas decides, over the issue
  text and the names of the changed files.

### Changed

- `/issue` takes any change of one or two issues that touches nothing sensitive and leaves no decision open.
  Until now every clause of the request needed a cosmetic word ("typo", "spacing"), and any word of the kit's
  list in the issue, its comments or the whole diff refused it: "saved", "records", "sessions", "roles",
  "prices", "tokens", "source:". A text change to a static page about the build was refused on 26 December
  because the page mentions logins and sessions.
- The standalone merge judges the files the pull request changed and its title and text. It no longer searches
  the content of the diff for words.
- Stored data, a new source or an open question in a plan no longer call the council by their wording. The
  advisor's `COUNCIL: yes`, more than eight issues and sensitive work still do. An open question still keeps a
  change out of `/issue`.
- A label on the issue that names one of the two areas keeps it out of `/issue` with or without a list.
