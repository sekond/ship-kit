minor
What counts as sensitive follows the owner's decision of 26 December: authentication and secrets, money and
payments. Where a repository lists the paths that hold them, the paths decide and the wording does not.

### Added

- `build.sensitive_paths`: where authentication, secrets and money live in a repository (`[]` when it has
  none). A change to a listed path goes through `/build` and the council whatever its wording; a change
  elsewhere does not, whatever its wording. Not set: wording about those two areas decides, over the issue
  text and the names of the changed files.
- An entry is read like a line of `.gitignore`: `auth/` and `.env*` in every folder, `src/auth/` from the
  root, each with everything below it; `*` also crosses folders, brackets are part of the name. `sync.py`
  refuses an entry that can match nothing.
- The wording is judged as well where an issue names no file, or where a `Files:` line or the area of
  `/issue` holds more than paths (a file with its extension, a folder with its slash).

### Changed

- `/issue` takes any change of one or two issues that touches nothing sensitive and leaves no decision open.
  Until now every clause of the request needed a cosmetic word ("typo", "spacing"), and any word of the kit's
  list in the issue, its comments or the whole diff refused it: "saved", "records", "sessions", "roles",
  "prices", "tokens", "source:". A text change to a static page about the build was refused on 26 December
  because the page mentions logins and sessions.
- The standalone merge judges the files the pull request changed, by name, and its title and text (with a
  list only for a decision left open). It no longer searches the content of the diff for words.
- A plan needs a council only when it is sensitive, has more than eight issues or the advisor says
  `COUNCIL: yes`. Until now every plan that was not purely cosmetic went to the council as "uncertain"; stored
  data, a new source and an open question called one by name. An open question still keeps a change out of
  `/issue`, also in the pull request's title and text.
- A plan frozen under the old rule and not yet pinned when a repository gets this kit may need a new freeze:
  `build_preflight.py` computes the risks again. A pinned approval keeps running.
- The routed controller (`build_challenge.py`) rates work on stored data or a new source `standard` where it
  was `high`; it reads the same signals and is removed with #406.
- "Make the search case-sensitive" no longer reads as an open decision.
- A label on the issue that names one of the two areas keeps it out of `/issue` with or without a list.
