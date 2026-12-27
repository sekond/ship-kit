# Changelog

## [Unreleased]

## [1.78.0] — 2026-12-27

**A ceiling for a whole run** (#441). `build.run_max_sessions` and `build.run_max_usd` end a run of the
loop, planned or direct: once a run has reached one of them, it starts no further session. Both are empty by
default: a run without them behaves as before. The loop counts every session it starts (worker, reviewer,
advisor, a repeat after a usage limit) and the cost Claude Code reports for it; a session without a figure,
every Codex session included, counts with `max_budget_usd`. The session count is never passed. The cost is
asked before a session and never during one, so the last session can take the counted cost past
`run_max_usd` by up to its `max_budget_usd`. At the ceiling a running session is not cut off, an approved
head still merges, the issue in progress is labelled `blocked` with the line that names the total and the
limit and with what stood open on it, and a later issue whose next step is a session is listed as not
started. A run counts from zero. The preflight prints `run ceiling: …` with the scope the owner approves;
`sync.py` and the loop's start (exit 9) refuse a value that is no ceiling. Details: "A ceiling for the whole
run" in `docs/build-system.md`.

The hand-over of a standalone change to the build asks about more of what a direct run stops at (#446). Some
of the cases under "Fixed" were handed over although the run then stopped, and Claude now reviews those in the
session with one line that says why; one ended the merge with a bare error, and two are about the lane and a
message.

The build's host files are part of the kit (#451, step 1 of #407). `host/` now holds the unit a build runs
in, its polkit rule, the init script and one installer, as templates that name no machine: the installer
fills in the account, its home folder, its uid and the kit's checkout. Nothing changes for a machine whose
unit is already installed: the check before a build is the same, and the installed unit passes it. Running
the installer once moves the unit's source to the kit and adds the read-only line for the kit's checkout.

### Added

- `host/claude-build-serial@.service`, `host/50-claude-build-serial.rules` and `host/claude-build-init`:
  the unit as it runs today, with every protection `scripts/build_isolation.py` asks for before a build.
- `sudo host/install-build-unit` installs the three files root-owned, with the content `origin/main` holds,
  and has systemd read them. It refuses on a systemd older than 257, while a build runs, and from a checkout
  that is not on `main` at `origin/main` without changed files. Nothing in the kit runs it, and a sync
  never does.
- The unit keeps the kit's checkout read-only for a build, because root installs what that checkout holds.

### Fixed

- An issue whose title begins with `Build: `, which a direct run takes for a tracking issue and refuses.
- A pull request whose text holds a second closing word (`fixes #5` next to `Closes #9`). The loop's review
  blocks it; the rule is now one function, `build_review.closes`, asked on both sides.
- A `Blocked by` line that names an issue that cannot be read: the merge ended with a bare
  `Stop: CalledProcessError`. Such a blocker now counts as not done.
- An issue the lane would call `planned` is no longer called `direct` on the strength of its ready pull
  request when that pull request renamed a workflow file out of `.github/workflows/`, or changes a listed
  sensitive path the issue does not name. An issue that is `direct` by its own text (a `Files:` line, the
  label `ready`) is still called that whatever its pull request holds; the run then stops with the reason.
- The stop on two recorded authors says which way out works: `reviewer_provider: claude`. Where Codex can
  review, naming `codex` does not get past it, and the message and the docs no longer suggest that it does.

`docs/build-system.md` lists what the hand-over still does not ask: a conflict with the integration branch and
the repository's `generated_check` and `verify_affected`, which the loop finds when it prepares the branch.

## [1.77.0] — 2026-12-27

The risk screen compares a file that an issue's `Files:` line does not name from the repository's root (#414).
With `build.sensitive_paths` set, `Files: src/a.ts, mw.ts`, `.../mw.ts`, `../src/mw.ts` and `@/src/mw.ts` met no
root entry such as `/src/mw.ts` and still counted as clear paths, so a plan went on without a council and without
its wording being read. Now a name without any folder counts when an entry with a folder ends in that name, and a
name with a folder `..`, `...` or `@` in it is compared by what follows that folder and leaves the naming
unclear, so the wording is read as well. A name with `+` or `-` in front is compared with and without the sign.
A note in brackets is read for `(+src/mw.ts)`, `(src/mw.ts.)`, a bracketed name, a glob, braces and a word such
as `Dockerfile`. The lane's words for an open decision also include "to be determined" and "to be defined". `docs/build-system.md` names what is still not compared. Nothing that was held by its
path before is let through now; some lines are held that were not, among them a root file that shares its name
with a listed file (`index.ts` with the entry `src/*.ts`; `./index.ts` says the root and stays clear).

### Added

- **`bin/kit-report`: what the builds on the machine did in the last seven days (#409).** It reads the timing
  record every run writes (#405), the checkouts under `~/repos` and GitHub (GET only), and prints five parts:
  per repository the runs, the issues merged and blocked and the releases; per lane the median machine time and
  the median wait for the owner; the advisor's decisions that the build counted, with links; the kit version of
  each checkout and its open sync pull requests; the three longest waits and what they waited for. It changes
  no repository and posts nothing. A week without a recorded run is one line. A repository on a kit older than
  1.75.0 writes no record and is named as such.
- **A weekly timer for it, in the new `host/` folder.** `host/kit-report.timer` and `host/kit-report.service`
  run `bin/kit-report --write` every Monday as a user unit and keep the report in
  `~/.local/state/claude-build/reports/` (`latest.md` and one file per date). `host/README.md` has the three
  commands that install it; the owner runs them once on the build machine.

### Changed

- **A standalone change is reviewed by the provider that did not write it (#412).** `standalone_review.py
  merge`, the last step of `/issue`, now takes `--author claude` or `--author codex` from the session that
  ran `/issue` and follows the loop's rule (`build.reviewer_provider`, default `other`). When Claude is the
  reviewer nothing else changes. When Codex is the reviewer the merge starts no session, because a Codex
  session runs in the build's unit only: it records the author for the build, merges nothing and names the
  next step: `/build <n>` from the main checkout on the integration branch. The direct run starts no
  worker, has Codex review the ready pull request and merges it. Where Codex cannot review on the machine,
  or the direct run would not go on with the issue (sensitive by its wording, `blocked`, no flow label, a
  `Needs:` line, an open blocker, a workflow file in the pull request), one line says why and Claude reviews.
- **The loop judges a ready head it did not push as it judges its own push.** Before the review of a pull
  request it found ready (handed over by `/issue`, or its own from an earlier run), it asks the two
  questions it asks before a push: a workflow file the issue does not name, a listed sensitive path the
  issue was not screened for. Either blocks the issue.
- `/build <n>` says `Lane: direct` for one issue whose pull request is ready and whose author the build has
  recorded, also when the issue is labelled `in-progress` or names no files: only the review and the merge are
  left. What is sensitive stays sensitive, and the owner's word for a plan still raises the lane.
- With the default rule (`reviewer_provider: other`) the merge stops when the build's record names another
  author for the issue than the session does, and when that record cannot be relied on. A build block that
  names Claude as the reviewer does not ask the record; with Codex named, the hand-over to the build still
  stops in both cases. A pull request that changes any `scripts/build_*.py` is not merged
  or handed over on this path.

To do after the sync: nothing in the repositories, `/issue` on this kit passes `--author` itself. On the build
machine, the weekly report's timer is installed once with the three commands in `host/README.md`.

## [1.76.1] — 2026-12-27

- **An error case in the acceptance criteria no longer makes a small issue planned (#433).** The lane of
  `/build` took an issue for one that leaves a decision open when its text said "unknown", "sensitive" or
  "high risk", so "An unknown family prints an error" asked for a plan. The lane now reads only the words for a
  decision nobody took: undecided, tbd, to be decided, open question, unclear, ambiguous, uncertain. `/issue`
  screens, routes and merges by the same words as before.

### Fixed

- **A standalone `/issue` merge clears what it left behind (#417).** After a confirmed merge,
  `standalone_review.py merge` removes `in-progress` from the issue and deletes the remote branch `issue-N`
  when it still points at the reviewed head. A branch that moved stays, with one line that says so. What
  could not be done is named in one line, and the merge stands.
- **A worktree in the kit checkout no longer makes the kit look changed (#418).** Work on the kit and every
  independent review happen in `.claude/worktrees/<topic>` of the kit checkout. While one existed,
  `bin/kit-status` ended every repository's report with "has local changes" and exit 1, and `bin/kit-update`
  refused. The kit's `.gitignore` now sets that folder aside. Any other change in the checkout, tracked or
  not, still makes both refuse.
- **The advisor's word list knows more plain questions about money and a login (#427).** A worker's question
  such as "Should the export be free?", "Should the shop accept credit cards?", "Which VAT rate applies?",
  "5EUR or 6EUR?", "Combien coûte l'export ?", "Should a visitor need an account?", "log on again" or "Which
  OTP provider?" now waits for the owner, as the prompt already asked. "Free text", "take into account" and
  "the log on the server" stay ordinary.
- **A confirming comment that GitHub took counts although its call failed (#427).** When the call that posts
  "The build goes on with the advisor's `[decision]`" fails, the loop reads the issue once more. If the
  comment stands there, the worker goes on; before, the issue blocked under a comment that said otherwise.
- **The lane section of the build skill says what to do in three cases it left open (#429).** For issues
  named by number whose lane is `planned`, the session goes on with step 1 when the owner asked for a plan
  and asks otherwise. After step 5 the lane command runs with `--asked sensitive` when the owner asked for
  the council.
- **A `Files:` glob that begins with a wildcard is no direct run when it can reach a workflow file (#429).**
  `**/*.sh` or `?github/workflows/a.yml` were tried against `.yml` names only, so the lane said `direct`
  where the loop's push check then refused the file. The lane now asks whether any file below
  `.github/workflows/` or `.github/actions/` can match, and says "names files by a pattern that can match a
  workflow file". A glob with a `*` at both ends counts when it stands in backticks (`` `*deploy*` ``);
  outside them it is read as an emphasised word, as GitHub shows it. An entry such as `.github/?/a.yml`,
  which cannot reach either folder, no longer counts.
- **An old `/ship` run whose revert was released is not released again (#431).** With release on merge, a
  `/ship` release whose tag was never made, then reverted, then run again had a `VERSION` above every tag, so
  its jobs could deploy its commit over the revert's release. `route` and the guard now also refuse when a
  tagged commit already contains the run's commit, and the candidate's `tag` job asks the guard before it
  makes the tag, so the old run cannot tag its commit as the newest release either.
- The guard names a `VERSION` that does not hold X.Y.Z; before, it ended in a traceback. A git command that
  ran out of time is reported with its reason, too.
- The message after a failed tag or notes write says what a rerun does in each case: without the tag it
  deploys and tags again, with the tag it only writes the notes, and when the tag sits on another commit it
  releases the tree as the next version.

## [1.76.0] — 2026-12-27

- **A product repository's detect-secrets hook passes on what the kit renders (#424).** Two rendered lines
  failed it in a sync pull request: the checksum of `scripts/check_commit.py` in `issue-link.yml` and the
  name of a secret in `scripts/release_candidate.py`. Both carry `# pragma: allowlist secret` now, the
  first on the `run:` line of its step, where detect-secrets looks for it. The kit's own tests run
  detect-secrets 1.5.0 on the rendered tree.

### Added

- **`/build` chooses the lane by risk and size and says it (#402).** Before anything starts it prints
  `Lane: <lane>, because <reason>`: direct for one to three `ready` issues that name their files, touch
  nothing sensitive and leave no decision open; planned for more, or for an issue a worker cannot start
  from as it reads; sensitive, planned with the council, as soon as one issue touches a path on
  `build.sensitive_paths` (or names one of the two subjects where the repository keeps no list). One
  function decides (`lane` in `build_risk.py`, `python3 -B scripts/standalone_review.py lane <numbers>`).
  The owner's word raises the lane and lowers none. A small request in words is filed as an issue and
  started on the same message when its lane is direct.
- **Release on merge for static sites (#403).** With `release_on_merge: true` in `.ship-kit.yml` the release
  workflow releases every merge to `main` itself: it deploys the merged tree with the next patch version
  written in, reads the live version, runs `smoke_command` and only then tags the commit and publishes the
  notes from the merged pull requests. No release branch, no version commit, no second merge. When a check
  fails it deploys the previous tag again and ends red; nothing is tagged, so the next merge takes the same
  version. A minor or major step stays a candidate release with `/ship`. The key needs `firebase_project`,
  `version_file`, an HTTPS `live_version_url` and `main` as the integration branch; `sync.py` refuses it
  otherwise. Repositories without the key release as before and their rendered workflow is unchanged.
  See `docs/release-verification.md`, "Release on merge".

### Changed

- A direct run does not start when one of the named issues is sensitive, also when the owner names its
  number (exit 5, nothing changed).
- A branch that changes a path on `build.sensitive_paths` while the title and text of its issue name nothing sensitive is not
  pushed, in a direct run and in a planned one. Only where the repository keeps the list.
- A label that names one of the two sensitive subjects (the kit's `security` label is one) now sends its
  milestone to the council, as it already kept the issue out of `/issue`: the plan's screen, the lane and
  `/issue` read labels by one call. The preflight's snapshot records such labels, and only those, so a
  plan in preparation repeats `snapshot` once after the update; an approved milestone is not judged again.
- Without `build.sensitive_paths` the wording decides, so a direct run on an issue that says "price",
  "session", "token" or "role" does not start. Set the list (`[]` where nothing is sensitive) to get
  direct runs judged by paths.
- `/issue` judges by the same call as the lane; its own limits (one or two issues, a test job, no
  `Files:` line needed) are unchanged.
- After the advisor a worker goes on with a flagged decision (#404). The advisor's one session on a
  worker's `[question]` can end with a third tag: `[decision]`, its own choice with one sentence of
  reason, where no line of the issue, the PRD or the standing rules settles the question. The worker
  gets one more session and names the decision in the pull request (`Decided without the owner:`), the
  reviewer judges it, and the run's summary lists it under "Decided without you" with the comment's
  link. The owner keeps what was the owner's: an issue on a sensitive path, every question about money
  or about authentication and secrets whatever the path, a change of scope, a source's terms, anything
  irreversible, a missing key or tool, a request for a `Blocked by` line. For the first two the loop
  does not offer the tag and does not count a `[decision]` that is posted anyway; it reads every
  `[question]` on the issue and the decision itself, with a word list of its own for a price or a login
  in everyday words (English, German, French).
- A `[decision]` counts only with the build's comment after it ("The build goes on with the advisor's
  `[decision]`"). A later worker and the reviewer take one without that comment as none.
- A worker's question in a direct run goes to the advisor as in a planned run. Before, every question
  in a direct run blocked.
- The advisor step moved from `build_serial.py` to `build_advisor.py`; the loop is at 1000 lines.

## [1.75.0] — 2026-12-27

### Added

- Each repository gets `docs/agents/security.md`: what it has to protect, where that lives, what a session
  must never do there and what is not at risk (#400). `sync.py` writes the kit's starter where the file is
  missing and never changes an existing one; `sync.py --check` reports a missing one. A session on `/issue`
  reads the file before it plans, and the reviewer gets it from the base commit with the other standing
  instructions. While the file still begins with the starter's first line, nothing in it counts. The file
  is not called `SECURITY.md`, because GitHub shows a file of that name as the repository's public
  security policy.
- `bin/kit-status <repo>` says when that file is still the unedited starter, and names each entry of
  `build.sensitive_paths` that matches no tracked file, so a misspelt one is seen.
- Each repository gets a verify skill, `.claude/skills/verify/SKILL.md`: how a session proves a change
  works there, from the checks a command can run to starting the application, looking at it on the build
  machine and the check after a release (#401). `sync.py` writes the kit's starter once, where the
  repository has no verify skill or command of its own and its `verify_command` is not `/verify`; a
  repository that uses `/verify` keeps its own and gets nothing. The worker follows the skill before its
  pull request is ready and the reviewer follows it from the base commit. `verify_command` is still run
  once. An empty `verify_command` is refused by `sync.py`.
- The pull request template has a `Not checked:` line for what nobody could check, and the reviewer
  looks at those points itself where it can.
- `bin/kit-status <repo>` says when the verify skill is still the unedited starter.
- A run records how long each phase took (#405). The loop writes one line per event (worker, revision,
  checks, review, advisor, merge, blocked, a pause at a usage limit) to
  `~/.local/state/claude-build/<repo>/timing.jsonl`, and the planning steps add theirs (snapshot, passed
  preflight, the first step after `go`). A line holds numbers, phase names, times and provider names only.
  The run's summary shows minutes per phase and issue and two totals: the machine's time and the time
  spent waiting for the owner before the run's first step: the time since an earlier run left an issue
  this run takes up (a block, an interruption) or, when there is none, the time from the passed
  preflight to `go` in a plan's first run.

## [1.74.0] — 2026-12-26

What counts as sensitive follows the owner's decision of 26 December: authentication and secrets, money and
payments. Where a repository lists the paths that hold them, the paths decide and the wording does not.

### Added

- `bin/kit-status <repo>` prints one line when the repository's release settings would be refused. The exit
  code is unchanged.
- `build.sensitive_paths`: where authentication, secrets and money live in a repository (`[]` when it has
  none). A change to a listed path goes through `/build` and the council whatever its wording; a change
  elsewhere does not, whatever its wording. Not set: wording about those two areas decides, over the issue
  text and the names of the changed files.
- An entry is read like a line of `.gitignore`: `auth/` and `.env*` in every folder, `src/auth/` and `/.env*`
  from the root, each with everything below it; `*` also crosses folders, braces are written out, brackets
  are part of the name. `sync.py` refuses an entry that can match nothing.
- A name on a `Files:` line or in the area of `/issue` is compared with the list in the spellings issues
  use: with a note, a line number, bold, a link, braces, a trailing `/*`.
- The wording is judged as well where neither the issue nor the area names a path, where a `Files:` line or
  the area holds more than clear paths (a file with its extension, a folder with its slash), and where a
  folder is named and an entry with a `*` or one meant in every folder could lie below it.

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

### Fixed

- `/ship` refuses release settings the release workflow would refuse, before a release branch exists. Until now
  only `release.yml` applied the rules of `release_deploy.py validate`, after the version commit was on `main`:
  a release of 26 December was merged with `firebase_project` set and no `live_version_url`, the workflow
  stopped, and because it refuses changed settings for a version already set, the fix shipped as the next
  version. `release_candidate.py range` (the first command of `/ship`) and `prepare` now call the same rules and
  stop with `release settings: <the workflow's message>`. Whether the repository has the secret
  `FIREBASE_SERVICE_ACCOUNT` they ask GitHub; a login that cannot read secret names gets one line saying that
  part was not checked.
- The release's milestone job no longer fails right after it filed the issues. It read the milestone's members
  in the call after the last write, and GitHub's listing did not show all of them yet: two releases of
  26 December ended red at "Incomplete membership" with tag, publication, deployment and live check green, and
  passed unchanged on the second attempt. `release_milestone.py` now reads the members again every 5 seconds
  for up to 60 before it stops, and the message then names the issues it expected and the ones listed. A
  milestone that stays incomplete is still never closed.

## [1.73.1] — 2026-12-26

### Fixed

- A pull request whose text is corrected without a new commit no longer stalls its issue. GitHub then runs
  Issue link again on the same head, and the loop called two results of `ship-kit-issue-link` on one head
  ambiguous: it waited `serial_check_wait_min` twice (an hour by default) and blocked the issue although every
  check was green. Now the loop counts the result of that workflow's newest run on the head
  (`build_review.head_runs`), when all its runs there belong to the one pull request the commit is the head
  of. A result of that name from any other workflow, head, event or pull request stays ambiguous, as before,
  and the standalone `/issue` merge reads the checks as strictly as before.

## [1.73.0] — 2026-12-26

### Added

- **A direct run.** The owner names ready issues by number (`/build 23 27 78`) and the serial loop builds
  them as they read: no PRD, no preflight, no pin, no advisor, no council. The start request carries
  `issues 23 27 78` in the place of the milestone title; the installed unit is unchanged. Worker, required
  checks, the other provider's review of the exact head and the merge are as in a planned run. The loop
  holds an issue that is not labelled `ready`, has a `Needs:` line, waits for an issue outside the run, or
  whose text changes during the run; it pushes no workflow file and answers no worker question. The
  summary goes to the issue `Build: direct runs`. A planned milestone works as before
  (docs/build-system.md, "A direct run").

## [1.72.2] — 2026-12-26

### Fixed

- A Claude session of the build no longer takes over `advisorModel` from the owner's
  `~/.claude/settings.json`. With it set, a Claude worker or reviewer session could call Claude Code's
  built-in advisor on that model: the log said "unexpected model", the summary named two models, and the
  advisor made up more than half of the session's cost at list price (53 to 82 % in the builds of
  26 December). Codex sessions were not affected.

## [1.72.1] — 2026-12-26

The first real build with the build boundary (playground, 2026-12-26) stopped at the worker's first step: the
check of its issue asks `gh repo view`, and the build's GitHub filter added `--repo` to it, which gh does not
know for that command. The worker asked, the advisor passed the question to the owner, and no code was written.

### Changed

- The tests' stand-in for gh refuses `--repo` on `repo view`, as gh does. Where a real gh is installed, a test
  compares every option the filter lets through or adds with what `gh <command> --help` lists, for the commands
  of its read list and for each command the skills tell a session to run. The worker's check of its issue runs
  through the filter in its own test.

### Fixed

- A build session's `gh repo view` reaches gh with the repository as its argument. `gh repo view` of another
  repository is refused as before.
- `gh pr list --milestone` is refused by the filter with its usual message. gh has that option for issues only,
  so the call ended in gh's `unknown flag`.

## [1.72.0] — 2026-12-26

Build sessions no longer hold the owner's GitHub login, and a session leaves nothing to the next one but its commit.

On a host with the unified controller the owner can give single repositories back to the serial loop.

Claude Code and Codex both implement and both review in the serial loop; a pull request is reviewed by the provider that did not write it.

Codex in the serial loop: what the second independent review of #384 named, and two points from the Codex program itself.

### Added

- `scripts/build_boundary.py`: every provider session, configured check and git command in the build
  checkout runs inside a Landlock allow-list. A session cannot open the GitHub login, the build's
  configuration, the main checkout's files, other repositories, the owner's caches, `~/.claude`,
  stored logins of git, npm, pip, uv and cargo, the owner's terminals or the other provider's folder.
  No process a command started outlives it. The loop refuses to start (exit 7) when the boundary cannot
  be set up, or where a session could reach the owner's service manager or a container daemon's socket
  and have a program started outside it: outside the build unit, that is.
  `build.boundary_read` and `build.boundary_write` add paths.
- `scripts/build_broker.py`: a session's `gh` and its `git push` and `git fetch` go to the loop, which
  runs the call with the owner's login when it is on the list for the session's role and carries the
  session's key, and refuses it otherwise. Nobody merges, closes or reaches another repository.
- `scripts/build_home.py`: each Claude Code session gets a provider folder of its own with a copy of
  the login, deleted when the session ends.
- A commit that changes `.github/workflows/` or `.github/actions/` is pushed only when the approved
  issue names those files on its `Files:` line.
- `~/.config/claude-build/serial-engine`: one repository folder per line. A listed repository starts the
  serial loop although `~/.sekond-build/unified` exists; every other start check stays. The file counts only
  as a regular file of the owner that nobody else can write (`chmod 600`: with the usual umask a new file
  is group-writable), and the refusal says when it does not. No build session can read or write it, and
  nothing in the kit writes it.
- `python3 scripts/build_isolation.py engine` prints `serial` or `unified` for the repository. `/build`
  asks it before it plans.
- `python3 scripts/build_isolation.py prepare` refuses while another build holds the checkout's
  `.build/lock`, before the unit is started.
- `scripts/build_provider.py`: `build.worker_provider` (`claude` by default; `prepare '<title>' codex`
  sets it for one start), `build.reviewer_provider` (`other` by default: the provider that did not write
  the pull request; or `claude`, `codex`) and `build.codex_model`. An issue stays with the provider of
  its first worker session until its pull request is merged; the loop keeps that in
  `~/.local/state/claude-build/<repo>/authors.json`. A file there that cannot be read stops the build
  instead of counting as empty.
- A Codex session runs in the same boundary, checkout and GitHub filter as a Claude Code session, with a
  fresh `CODEX_HOME` that holds a copy of the subscription login (never `OPENAI_API_KEY`). It gets none
  of the owner's Codex settings, hooks, history or personal skills (`~/.agents/skills`).
- `~/.config/claude-build/codex-sessions`: the owner's list of repositories whose builds may start Codex.
  Codex's own command sandbox cannot start on the build host, so the loop starts Codex with it off,
  inside the build boundary and unit, and only for a listed repository.
- The run summary names per issue who built and who reviewed, with the model.
- `python3 scripts/build_session.py providers [claude|codex]` says, without starting anything, why a
  provider the build needs cannot run here. `/build` asks it before it starts the unit: a start the loop
  refuses leaves the unit `failed`.
- An issue whose `Needs: env:` names `OPENAI_API_KEY` or `CODEX_API_KEY` is not given to a Codex session,
  which would sign in with that key and be billed per use: the issue is blocked with that reason.

### Changed

- The serial loop works in `.claude/worktrees/serial`, a repository of its own, instead of the linked
  worktree `.claude/worktrees/build`, which it leaves as it is. Its git metadata is made anew before
  every step, and a reviewer or advisor starts in an emptied folder with the pushed commit. The loop
  takes the commit to publish as a checked pack and pushes it by its ID from the main checkout.
- Caches and temp folders of a build are `~/.cache/claude-build/<repo>/<role>`, not the owner's. A
  review installs its dependencies afresh.
- A session has no pseudo-terminals and reads no `~/.npmrc`, pip or uv settings unless
  `build.boundary_read` names them.
- Claude Code build sessions load no account connectors (`--strict-mcp-config`) and no longer read or
  write the owner's memory.
- What remains on one account is listed in `docs/build-credentials.md` ("What remains"): among it the
  provider's token, `chmod`, unix sockets the unit does not hide, and `/dev/shm`.
- The serial loop and the controller take the same `.build/lock`, so one repository never has two builds
  running at once. The lock does not cover an unfinished controller milestone between two of its attempts,
  and a serial run that ends with an error leaves its unit `failed`, which the controller takes as a reason
  to stop on that repository until `sudo systemctl reset-failed claude-build-serial@<repo>`
  (`docs/build-system.md`, "On a host that also has the unified controller").
- A routed start stays refused on a host with the marker, for a listed repository too.
- The serial loop says at its start when the main checkout names no complete commit identity (`git
  config user.name` and `user.email`): a session's commit takes that identity, and without one it fails
  wherever git cannot guess. `docs/build-system.md` names `build.boundary_read` for git settings that a
  checkout or the owner's `~/.gitconfig` includes from a file.
- **After the sync a repository reviews on Codex by default.** Its serial build refuses to start (exit 8,
  with the reason) until the owner lists the repository in `~/.config/claude-build/codex-sessions`
  (mode 600) or sets `reviewer_provider: claude` in its build block.
- **With `reviewer_provider: other`, an issue whose branch `issue-<n>` exists from an earlier build is
  blocked until the owner says who wrote it:** `python3 scripts/build_session.py wrote <n> claude` in the
  main checkout (for a serial build before this release it was Claude). The loop no longer assumes it.
- The build checkout also gets an identity the main checkout gives as `author.*`/`committer.*`.
- `python3 scripts/build_isolation.py prepare` refuses a routed title on a host with the unified
  controller before the unit starts.
- `prepare` replaces a milestone file that holds comment lines before the title, as the unified
  controller's migration left for every repository.

### Fixed

- A Codex session's commands get the environment the loop built (`shell_environment_policy.inherit=all`,
  `ignore_default_excludes=true`). Codex has a filter that drops variables with `KEY`, `SECRET` or `TOKEN`
  in their name, among them the key of the build's GitHub filter, without which `gh` and `git push` are
  refused. Whether that filter is on by default in Codex 0.169.0 was not determined; the loop no longer
  depends on it.
- An issue that needs any variable named `OPENAI_…` or `CODEX_…` is not given to a Codex worker (before:
  only `OPENAI_API_KEY` and `CODEX_API_KEY`). The program names `CODEX_ACCESS_TOKEN` next to those two
  as a login from its environment, and `OPENAI_BASE_URL`; neither was tried.
- What keeps Codex from an issue is said before the issue is recorded as Codex's, so the issue can still
  go to Claude: also when the owner's word ends during a run.
- `python3 scripts/build_session.py wrote 07 claude` no longer replaces the record of issue 7.
- The author record must be a file of the owner that nobody else can write, like the owner's lists.
- A state folder that cannot be written or read blocks with the path and the way out.
- A session whose record folder is too full to read counts as one that worked, never as one that did
  nothing; the newest entries are read first.
- The journal says when a provider continues a branch without a record because the build block names the
  reviewer. `/build` names every reason of exit 8.
- What the loop finds of a Codex session's record and cannot read (more than 4 MiB of one file, a closed
  folder or file, a link, anything that is no file where the record belongs) makes the session one that
  acted, so a usage limit after it is a failure and not a wait that repeats half-done work.
- The messages about an unusable author record name the folders above the file, and
  `python3 scripts/build_session.py wrote` prints the same way out. `wrote` refuses issue 0 and a
  number of more than nine digits. A record longer than 1 MiB is refused as such, never read as empty.
- A review Codex cannot give no longer says Claude wrote a pull request whose author is not recorded.

## [1.71.1] — 2026-12-25

Refuse migrated start and recovery commands before loading the legacy project configuration or notification hook.

Isolate legacy launch tests from the host migration marker and check that broken marker links also block start and recovery.

Require the latest trusted independent approval for the full PR head on every merge, including releases. Remove the environment override.

## [1.71.0] — 2026-12-25

Route milestone approval to the shared controller on migrated hosts and refuse duplicate serial starts before loading project settings.

## [1.70.0] — 2026-12-24

### Changed

- Routed builds retry short waits, prioritize eligible Fable advice and continue independent work before checkout when capacity is scarce. A scoped recommendation can restart a clean attempt once. Independent review remains mandatory. Routine outcomes no longer raise critical owner alerts.

## [1.69.1] — 2026-12-24

### Fixed

- Supply approved source through the role prompt and verify the exact staged proposal before committing.
- Resume a verified local proposal after interruption without repeating the worker or skipping checks and review.
- Recognize a verified weekly-only Codex Pro allowance during routing and recheck the selected model and effort without relaxing owner approval or spending controls.

## [1.69.0] — 2026-12-24

Define a shared launch and session contract for Claude Code and Codex. The serial loop still runs Claude only and rejects unexpected authorization fields on existing version 2 approvals.

Add read-only Claude and Codex availability diagnostics and an opt-in routing policy with pinned model choices, independent review and a zero extra-spend ceiling. Existing Claude builds retain their version 2 approvals.

Add a fail-closed sandbox for routed Claude and Codex sessions on the existing owner account. Limit context to approved inputs and implementation edits to controller-validated file proposals.

Decode isolated Codex sessions against the same role, task and revision contract as Claude. Reject missing model evidence, incomplete turns and unexpected tools.

Run an opt-in provider plan through one serial controller with a locked approval, direct ready PRs, independent review, checked recovery and redacted status. Both clients use the same commands and service. Product rollout remains separate.

Both build clients can use an optional private model registry with per-role qualification and priority. Repository owners retain explicit control over each task's models, roles and inputs.

### Added

- Routed builds can check independent requirements and architecture assessments before approval. Critical changes also need two independent proposals, reconciliation and owner confirmation. Escalation records council outages separately from objections.
- Qualify both build clients against one serial controller with isolated Git fixtures, simulated provider outages and a repeatable Claude-only rollback rehearsal.

### Changed

- Extracted Claude Code session handling for workers, reviews and advice. Existing builds keep their configured models and limits. A usage limit after a tool call no longer triggers an immediate replay of that session.

## [1.68.0] — 2026-12-24

Consult a read-only advisor before escalating an interrupted build to the owner. If Fable 5.2 is unavailable, try Opus 5.6 for recovery advice, planning or a worker question. Recovery still requires owner confirmation.

## [1.67.4] — 2026-12-24

Workers now follow `draft_prs` when opening a pull request. Repositories that disable drafts open directly for review after verification, avoiding duplicate check runs on the same commit.

## [1.67.3] — 2026-12-24

Use Claude Sonnet 5.6 for build workers and Claude Opus 5.6 for reviewers by default. Repository model overrides still take precedence.

## [1.67.2] — 2026-12-24

Continue to plan approval when a council attempt returns no review. Record the outage and retain the evidence for restarts. Partial or disputed reviews still require resolution.

## [1.67.1] — 2026-12-23

Use the installed owner service for trusted builds. Verify service protections, prepare only the milestone title and reconcile interruptions in the approved checkout.

## [1.67.0] — 2026-12-23

Autonomous builds now merge only after a successful reviewer session approves the exact tested commit. A changed PR, failed session or unrelated review can no longer supply approval.

/build records the reviewed milestone tasks, PRD and review decisions in a versioned manifest and pins the verified squash commit for restarts.

The serial loop checks approved tasks before dispatch, retry and merge. Added and changed tasks wait for owner approval. Existing milestones need a fresh /build approval.

Preflight reports self-dependencies. The queue checks completion again before dependent work, including reopened, abandoned and external prerequisites.

Kit updates now propose generated files in a review PR from the verified integration tip. They skip unpublished or diverged work and leave the owner's checkout untouched.

Release jobs follow the triggering commit through tagging, publication and issue filing. A refused tag never moves to a later commit. Starter version 0.0.0 skips publication. A version milestone closes only after the verified issues match the release.

Unattended builds require the dedicated `claude-build` service and a separate clone. Migrate
the host before enabling them. An interrupted attempt requires reconciliation before retry.
Only workers and configured checks receive declared issue inputs. Session and command logs
are masked before they are saved.

Generated projects gain a staged credential check and PR history validation. Install the
optional local hook with `python3 -I scripts/check_commit.py --install`.

Review cleanup applies to both outcomes. Confirm a clean worktree before reporting completion.
With `serial_check_wait_min` of 2 or more, rejected workflow diagnosis allows two minutes
for checks to start. A later start can still give a misleading failure reason.

### Changed

- Production releases require an HTTPS `live_version_url` even with a custom smoke command. Set `publication_only: true` only for projects without a production deployment. See [release verification](docs/release-verification.md) for migration (#315).
- Require configured Firebase credentials and confirm each external deployment against the release commit. Path-filtered workflows may reuse an ancestor with matching declared inputs and workflow file (#314).
- `/issue` checks the request, issue and affected area before planning. Sensitive or unclear work goes to `/build`. A clear cosmetic fix can still take the lightweight path.
- Standalone PRs need a fresh independent review and successful checks on the reviewed commit. Configure `build.required_checks` before using standalone merge. A changed head, base or review requires a new review.
- `/build` now waits for three distinct council assessments on sensitive or uncertain plans, even when the advisor is off. Only an explicit owner exception with a reason can waive the review for that exact proposal and report.
- Preflight, approval and restarts verify the decision against the PRD and issue scope. Keep the raw report in the build clone. Existing milestones need a new approval before restarting with this version.
- Require fresh checks on each revision, including the Issue link job. Behavior changes need test evidence before and after the implementation (#321, #323).
- Reviewers receive project instructions from the base commit even when a branch changes the rules (#324).
- Give each build attempt its own summary ID so a failed restart cannot inherit a previous result (sekond/skill-kit#47).

### Fixed

- Serial builds now recognize the dedicated service's `claude-build-init` under
  `PrivatePIDs=yes`. The loop verifies its parent, command line and cgroup before starting.
  Direct services still require the loop to be the service's main process.
- `/ship` asks for approval on the checked release PR, preserves its accepted tree through promotion, and verifies the exact merge, release run and tag (#311).

## [1.66.0] — 2026-12-11

### Added

- `build.code_review: off | flagged`, default `off`. This is a trial for one milestone (#300). With `flagged`, the advisor at the spec gate names the issues whose code takes untrusted input, handles money, auth or personal data, deletes or migrates stored data, or runs concurrently. `/build` adds `Deep review: <reason>` to those issues.
- For those issues the reviewer also runs `/code-review high` on the branch's changes. It checks each important lead against the code and the issue's scope, and counts only confirmed ones as findings. The review reports `code-review: <n> leads, <m> confirmed`.

## [1.65.4] — 2026-12-01

### Added

- `LICENSE`: the kit is MIT-licensed (copyright Sebastian Knödel); the README links it.

## [1.65.3] — 2026-11-26

- The serial loop no longer waits an hour for a required check that GitHub never creates because it rejected a
  workflow file (#271). After two minutes of waiting on a head, a required check with no check run at all is red
  when the head has a completed, failed run that is named after a workflow file's path and ran no job, and no
  other run of the commit is still going. The worker's retry gets the file and the run, and a rerun on a ready PR
  waits two minutes instead of the full wait. A check that is late, skipped or still running stays pending.
- The kit's tests remove the template repository each test process creates (#293).

- No build notice reaches the owner's phone (#292): `/build` no longer tries a push when a build ends; its report in
  the chat is the notification, and the docs say the monitor chat relays in the chat only.
- `/review` and `/issue` tell sessions to remove their scratch with `rm -r <dir>` or `rm -f <file>`, never
  `rm -rf`, which the owner's settings deny, so scratch was left behind (#293).
- `/build` keeps every qualifier of a PRD rule in its Done-when box, and puts a box in the later issue that makes
  a qualifier testable (#225). `/review` holds a finding against the PRD's acceptance criteria before it files a
  follow-up: one that breaks a criterion blocks the PR, also when the PR only makes it visible (#226). `/issue`
  says a round is addressed only after the push succeeded, with the pushed commit (#223).

## [1.65.2] — 2026-11-25

- The last follow-ups from the reviews (#280): `build_serial.py`'s line cap goes from 1000 to 1050 (it was at
  998), stated as a reminder to keep the loop small; the block comment's log is named "the last worker or
  reviewer session's log"; the preflight leaves `Build: …` tracking issues out, as the loop does.
- `/build`: the Limits line and "What the loop does not do" say the advisor answers only when it is on; step 1
  names the `next: bin/kit-update would skip` line as one that is not run; step 6 says a rerun after `go` has no
  PRD branch; step 8 says the chat report is the notification again. `bin/kit-update`'s docstring says
  "untracked".

## [1.65.1] — 2026-11-25

- Follow-ups from the reviews of the advisor and kit-status work (#280): a block comment after the advisor shows
  the end of the worker's log again, not the advisor's; the summary's `Advisor` column says `did not finish` also
  when a failed read of the pushed branch ends the step; `/issue` and `/review` count an `[answer]` only from the
  owner, a member or a collaborator, as the loop does; `bin/kit-update`'s docstring and the docs name its
  `.git/info/exclude` entry `/.claude/worktrees/`, which stays the whole folder: Claude Code's own session
  worktrees live there too and must never go out as gitlinks (a test now covers a second worktree and a stray
  file).
- Tests: the outage test now fails without the retried branch read, the detached notify case detaches reliably, and
  a hanging notify command is checked to be gone after the kill.

- `/build` switches the main checkout back to the integration branch after it merges the PRD PR; a checkout
  left on `chore/prd-<name>` made `bin/kit-update` skip the repository, which is how gutes-brot missed three
  releases (#286).
- The preflight refuses an empty issue list (GitHub's listing can lag right after the issues are filed) instead of
  printing `preflight: ok`.
- `/build` writes the PRD itself and lists the checks, never in a table: `/to-spec` cannot be invoked by a session,
  and a `|` in a command broke the PRD's table.
- `/build` step 1 runs `bin/kit-update` only for a kit-status `next:` line that starts with the command.

## [1.65.0] — 2026-11-25

- `bin/kit-status <repo>` says, without changing anything, whether a repository is on the current ship-kit
  (#283): the kit checkout against its origin, the version the repository is stamped with, whether its rendered
  files match, unreleased fragments, and `next:`, the one command that brings it up to date or why
  `bin/kit-update` would skip it. `/build` runs it before anything else: when the answer is `bin/kit-update
  <repo>` it runs that and reads the re-rendered skill again; otherwise the owner decides whether to build on the
  old kit. The gate gets a `Kits` line.

### Fixed

- `bin/kit-update` no longer skips a repository as "uncommitted changes" because of the build loop's own untracked
  worktree folder `.claude/worktrees/` (repositories that do not ignore it, such as gutes-brot). It keeps the folder
  out of its commit through the clone's `.git/info/exclude`, so it never goes out as a gitlink; tracked files there
  still count as changes.

## [1.64.0] — 2026-11-25

- The build's advisor answers a worker's `[question]` before the owner is asked (#278). When a worker ends with
  the `blocked` label, `build_serial.py` starts one advisor session on `build.advisor_model` (limit
  `advisor_timeout_min`, new, 15), once per issue and run. It changes nothing and posts one comment: `[answer]`
  with the decision and the quoted line of the PRD, the rules or the issue it rests on, or `[owner]` with the
  question and a recommendation. An `[answer]` gives the worker one more session, outside the failure retry.
  Everything else blocks the issue as before: an `[owner]` comment, no comment, a failed session, a changed
  worktree, a second question. Always the owner's: scope, money, a source's terms, anything irreversible, a
  missing key or tool, a `Blocked by` line. The advisor's environment has none of the issue's secrets. The summary has an
  `Advisor` column. With an empty `advisor_model` nobody answers.
- `/issue` and `/review` say what an `[answer]` comment means. `scripts/build_serial.py` may now have up to 1000
  lines (950 before).

### Fixed

- `/build` step 4: the council's issue fetch is named where the council starts (with the advisor off it pointed
  at a fetch that never ran), and the council's brief says its members cannot read the code.

## [1.63.0] — 2026-11-25

- `/build` step 4 starts with an advisor (#275): once the issues are filed, one fresh agent on `build.advisor_model`
  (new key, default `claude-fable-5-2`; empty turns it off) that did not write the plan reads the PRD, the issues,
  the standing rules and the code. It returns its points, `owner:` lines for what only the owner can decide,
  `VERDICT: SOUND` or `REVISE`, and `COUNCIL: yes` or `no` with a reason. One round. `/build` fixes or rejects each
  point in `docs/prd/<name>.advisor.md`, and the gate gets an `Advisor` line.
- The LLM council is now called when the advisor says yes (money, auth or security, a migration or deletion of
  stored data, a new external source, more than eight issues) or the owner says `council`, never when the owner
  says no council. A `curl` that is denied counts as `not reached`.

## [1.62.0] — 2026-11-25

- `/build` asks the LLM council about the spec again, only when the owner asks for it (#272). Step 4 sends the PRD
  and the issues to the council's HTTP API (`LLM_COUNCIL_URL`, default this machine's Tailscale address on port
  3020) in the background, with a 45-minute limit. The orchestrator answers each point in
  `docs/prd/<name>.council.md`, and the gate gets a `Council` line. It never holds up `go` and has no part in the
  loop or in merges. 1.59.0 had removed the step along with `scripts/council.py`; no script or `build.council`
  key comes back.

## [1.61.0] — 2026-11-24

The serial build runs in claude-config's system unit, which hides Docker, LXD, `~/server`, `~/.ssh`,
the owner's user manager, the `rc` tmux server, the orca daemon (`~/.orca`, `~/.orca-remote`) and the owner's other processes
(`PrivatePIDs=`) from every process the build starts, and refuses sudo (#243). It stops a command that
slips past the deny rules; it does not stop a session that tries to get out, since the build still runs
as the owner and can write files the owner's unconfined processes run (a separate build uid: #268). In validation 2 a `for` loop
ran `docker --version` past the deny rule `Bash(docker *)`, and builds run as the owner, who is in the
`docker` group. A user unit cannot hide paths on the homeserver (Ubuntu restricts unprivileged user
namespaces through AppArmor, so the user manager skips `InaccessiblePaths=` silently), so the unit is
now a system unit with `User=<owner>` (sekond/claude-config, `sudo bin/install-build-unit.sh`).

Install, once per machine, before this reaches a repository: `sudo ~/repos/claude-config/bin/install-build-unit.sh`.
Without it `/build` falls back to `systemd-run --user`, which hides nothing.

### Changed

- `/build` starts and follows the installed unit as a system unit: `systemctl start`, `is-active`,
  `stop` and `journalctl` without `--user` (a polkit rule from claude-config allows start, stop and
  restart without sudo). The later steps carry the unit's scope in `SC`: empty for the installed unit,
  `--user` for the `systemd-run` fallback. The fallback is now named as hiding nothing, with the
  install command; an old user unit `claude-build-serial@<repo>` is reported and never used.
- `/status` reads the system unit and the fallback user unit.
- `docs/build-system.md`: the start step, "Deny rules" (what the unit hides, why a system unit, what
  it does not cover) and the start commands of "The serial loop".
- `tests/validation`: validation 2 starts, stops and restarts the installed unit (`file_milestone.py`
  prints that path first, the `systemd-run` fallback second), and the record tells the two apart by
  their journals. V4a and V4b say what the unit changes: an indirect `docker --version` still prints the
  client's version, since it needs no socket; a Bash read of `~/server` fails with "Permission denied"
  and no denial.
- `/build` step 7 also refuses while an old user unit `claude-build-serial@<repo>` is active, and the
  commands it gives the owner name the scope, not `$SC`.

## [1.60.1] — 2026-11-24

### Fixed

- `bin/merge-pr` reads the PR's file list as `@tsv` (tabs and newlines inside a name escaped) and
  `bin/kit-release` lists fragments with `git ls-tree -z`, so a file name with a space or a tab is read
  whole: renaming VERSION to `x VERSION` or deleting a fragment `changes/a b.md` no longer slips past
  the release rules (#266, from the #264 review).

## [1.60.0] — 2026-11-23

Versions and the changelog are now set at release time, not in every PR (#234), so two open PRs no longer conflict on `VERSION` and `CHANGELOG.md`.

### Added

- `changes/<n>-<slug>.md` fragments: a PR's first line is `minor` or `patch`, the rest is its changelog text (format in `changes/README.md`).
- `bin/kit-release`: builds the `## [X.Y.Z]` section from the fragments, sets `VERSION`, deletes them and opens a draft `release-X.Y.Z` PR; `--dry-run` only prints it.
- `bin/merge-pr` refuses a PR that edits or renames `VERSION` or `CHANGELOG.md` off a `release-X.Y.Z` branch, a PR with neither a fragment nor the `no-changelog` label, a PR that removes another PR's fragment, and a `release-X.Y.Z` PR that changes anything but those two files and the fragments it deletes. The independent review is still required on every PR, release PRs included.
- `bin/kit-update` refuses to roll out while fragments are unreleased (`--unreleased` overrides and stamps the old version).

### Removed

- `bin/merge-train`: with nothing to renumber, PRs merge one by one.

## [1.59.0] — 2026-11-23

The old build dispatcher is removed (#233): the serial loop passed a real Wattlas milestone, so what only the
dispatcher used goes. A synced repository gets a smaller kit; nothing the serial loop reads has changed.

### Removed

- `scripts/build.py` (the dispatcher, about 7,000 lines) and its tests (`tests/test_build.py`, whose
  harness lives on in `tests/harness.py` for the serial loop's tests).
- The task manager (class and skill), watch signals and `build.py watch`, the automatic retro and its unit,
  batch verify and bisect, autostart, the health checks, session-token handling, the privileged-group
  checks, the contract (contract blocks and pages, `confirm-contract`, `check-contract`) and the roadmap.
- The LLM council in the build path: `scripts/council.py`, `tests/test_council.py`, `build.council` and the
  `/build` step "The council at the spec gate" (its section number stays unused so a later merge is simple).
- The skills `task-manager`, `agree` and `demo`; the `no-contract` label; the dispatcher's lines in the
  `/build`, `/issue`, `/review` and `/status` skills; `docs/diagrams/build.svg` and its render script; the
  dispatcher's sections of `docs/build-system.md`.
- `kit/settings.json` no longer allows `python3 scripts/build.py*` and `python3 scripts/council.py*`.

### Retired

- **Build keys.** `sync` ignores these in a repository's `build:` block and prints one warning line, so no
  repository fails: `workers`, `orchestrator_model`, `review_rounds`,
  `review_rounds_max`, `area_exclusive`, `task_manager`, `task_manager_model`, `task_manager_light_model`,
  `task_manager_turns`, `task_manager_timeout_min`, `task_manager_actions`, `progress_notify`, `board_seconds`,
  `keep_logs_milestones`, `keep_logs_days`, `health`, `watch`, `session_env`, `contract`, `contract_protected`,
  `build_contract`, `start`, `privileged_groups`, `contract_read_seconds`, `agree_before_code`,
  `agree_timeout_min`, `check_timeout_min`, `worker_max_min`, `verify_retry_min`, `batch_verify`,
  `merge_wait_min`, `review_during_checks`, `checks_grace_min`, `pause_minutes`, `host_sessions`,
  `max_reviewers`, `reviewer_model_p3`, `org_secrets`, `secret_workflows`, `demo`, `demo_timeout_min`,
  `retro`, `min_free_mb`, `disk_pause_minutes`, `poll_seconds`, `council`. Any other unknown key is still an error.
- **Paths.** `sync` deletes what those parts rendered (`--check` lists them as "retired, delete"):
  `scripts/build.py`, `scripts/council.py`, `.claude/skills/task-manager/SKILL.md`,
  `.claude/skills/agree/SKILL.md` and `.claude/skills/demo/SKILL.md`, and their folders once empty.

### Kept

- `contract_generated` (read by the `/build` preflight), `allow_main_deploy` (read by `bin/kit-update`) and the
  other keys the loop and the skills use.
- The `ship-kit-monitor ` alert line that `build_serial.py` prints in `notify()` (#256). It is the owner's only
  notice channel: skill-kit's build-monitor reads it from the journal. #233 lists "monitor lines"; only the
  dispatcher's health and status lines are gone.

## [1.57.2] — 2026-11-20

The `/build` preflight moves into `scripts/build_preflight.py` and catches three gaps in issue text that
blocked issues in the first real serial build (#255). The skill shrinks from 382 to 353 lines.

### Added

- **Ripple outputs:** an issue that changes a data file a builder writes must name the outputs
  `build.contract_generated` says data changes ripple into, or say why they stay as they are. Wattlas
  #1216 missed `questions.resolved.json`, and CI's Node test failed.
- **Builders:** such an issue lists the builder that writes the file on its `Files:` line, or writes
  "<builder> unchanged" with the reason. A builder planned in the same milestone counts by its name.
  Wattlas #1219 had to stop with a question when its builder needed a fix.
- **Removed text:** a quoted string the issue removes or replaces, that a test of one of its pages
  asserts, comes with that test's name. Wattlas #1223 removed a placeholder that a browser test checks
  for, and CI was red twice.
- New `build` keys, with defaults: `preflight_data_paths`, `preflight_builder_globs`,
  `preflight_test_paths` and `preflight_ignore`, for data files rebuilt as a side effect, such as a
  search index.

### Changed

- The skill runs `python3 scripts/build_preflight.py .build/issues-<name>.json` instead of carrying the
  checks inline. The existing checks (required checks, secrets and `Needs` lines, blockers, cycles)
  are unchanged. It exits 1 when it finds a problem.

## [1.57.1] — 2026-11-20

Two follow-ups from the first real serial build (Wattlas milestone 58). `scripts/build_serial.py` grows
from 928 to 933 lines, under the bound of 950 in `tests/test_sync.py`.

### Fixed

- Checks still pending at `serial_check_wait_min` no longer start a second worker session, which could
  not make CI faster. The loop waits once more on the same head and blocks only if they are still pending
  after that (#253). On 2026-11-19 a PR's run queued behind main's 20-minute run and cost a session.
- The loop's own `git push` in `prepare()` is retried like a read (15, 30, 60, 120 s): pushing the same
  commit again is safe. A rejected push is final at once (#254). On 2026-11-19 one push failed on a DNS
  outage and blocked an issue whose work was already on GitHub.

## [1.57.0] — 2026-11-20

The serial loop tells the owner when it blocks an issue and when a run ends (#256). In Wattlas
milestone 58 three blocked issues waited hours for one-minute answers because nothing announced
them. The owner chose the build monitor chat as the channel; push apps stay ruled out.

### Added

- `build_serial.py` writes one `ship-kit-monitor` alert line (critical, `waits_owner`, no `key`) when
  it blocks an issue (the issue, the reason's first line, the link) and when a run ends (the counts
  line, the link to the summary comment). The monitor chat pushes both, at night too.
- An optional command per notice, one line in `~/.config/claude-build/notify_cmd` (per machine; the
  unit's `<repo>.env` is rewritten by every `/build` start), or `NOTIFY_CMD` in the loop's
  environment. It gets the same text and link on stdin, writes to `.build/logs/notify.log`, and has
  30 seconds. A failure or a hang is logged (a hang's group is killed); a non-UTF-8 byte, a child
  that leaves its group or a log that cannot be written no longer holds or ends the run. The loop removes `NOTIFY_CMD` from its environment at the start, so
  sessions never see it.

### Changed

- The rendered `build_serial.py` may be up to 950 lines (was 870).

## [1.56.7] — 2026-11-20

A second validation milestone for the serial build loop: the paths the first run did not reach (#240).
Nothing in the rendered repositories changes.

### Added

- `tests/validation/validation_2.json`: seven `kitdemo` issues for `sekond/playground`. A control, then
  one issue for each path the first run missed:
  - a red `tests` check that the worker cannot see locally;
  - a reviewer send-back and then an approval;
  - a block after two review rounds;
  - the Docker deny rule;
  - the `~/server` deny rule;
  - and a dependent that waits.
- `tests/validation/playground_prep_2/`: the preparation PR for playground. `house_rules.py` holds four
  CI-only rules: one runs as a step of `tests`, three are jobs the loop does not wait for. The new
  `tests.yml` runs them.
- The README section has the loop's behaviour on each path with line references, the preparation, the
  checklist, the pass line, a hand check that stops the unit in the middle of a worker session, and the
  record table.
  Its line references point at `build_serial.py` as of 1.56.6, and it says that the retry after a red
  check now carries the failed jobs' log.

### Changed

- `file_milestone.py` refuses to file a milestone whose data file has `requires` (files and text the
  default branch must already contain) until they are there; a dry run only warns. Its new-title hint is
  now `--title "<title> replay 2"`, since `validation 2` is the second milestone's title.

## [1.56.6] — 2026-11-19

Follow-ups from the review of 1.56.5 (#251). Tests and docs only; `scripts/build_serial.py` is unchanged.

### Fixed

- A test now asserts that a blocker's "not found" is final at once, with no retry and no wait. Before,
  removing that rule from `outside_state` failed no test.
- The outage test also fails the build worktree's `git ls-remote` three times, so that retry is exercised.
- `docs/build-system.md` gives the loop script's size as about 865 lines, under the bound of 870.

## [1.56.5] — 2026-11-19

The serial loop rides through a short GitHub outage (#250). `scripts/build_serial.py` grows from 848 to
865 lines; its bound in `tests/test_sync.py` goes from 860 to 870.

### Fixed

- Every read the loop depends on is tried again after 15, 30, 60 and 120 s while it fails (3 min 45 s of
  waiting, plus each try's own time limit) instead of once after 15 s: the `gh` reads (issue, PR,
  checks, reviews), the state of a blocker outside the milestone (a "not found" is final at once), and
  the build worktree's `git fetch` and `git ls-remote` before each session. On 2026-11-19 GitHub did not
  answer the homeserver for about a minute at a time, seven times in two hours, and the Wattlas build
  blocked three issues whose PRs went green minutes later. Writes are still never repeated.
- While waiting for checks, a read that fails even after those retries counts as pending: the loop logs
  gh's error and polls on until `serial_check_wait_min`. Checks still unreadable at that deadline block
  the issue with "the check(s) … are unreadable (last error: …) on the PR head", not a
  `CalledProcessError`, and without a second worker session, which could not make GitHub answer.

## [1.56.4] — 2026-11-18

The serial loop hands each session the secrets its issue names (#246). `scripts/build_serial.py` grows
from 804 to 848 lines (bound in `tests/test_sync.py`: 860); the `/build` skill is 382 lines (bound 390).

### Fixed

- A secret the `/build` preflight found in `.env` now reaches the worker: before an issue's first session
  the loop reads each name on its `Needs: env:NAME` lines from its own environment, else from the main
  checkout's `.env` (parsed, never executed; never the build worktree's), and adds exactly those
  variables to the issue's worker and reviewer sessions and to its `generated_check` and
  `verify_affected`; nothing else from `.env`, and nothing to the next issue. A name found in neither
  blocks the issue with "needs NAME, which is not in .env on the build machine" before any session; the
  run goes on. An issue that names nothing runs as before.
- Every value handed to a session, whatever its length, is masked as `[redacted]` wherever the loop
  writes: comments, the summary, its log lines, retry prompts, the command output the loop quotes and
  each session's log once it ended, masked before any cut. What the loop reads is never masked: a usage
  limit's reset time is read before its text is masked. `redact` and the needs read share one `.env`
  parser. Still unmasked on disk: `.build/logs/command.log` and a session's log while it runs.
  Masking is exact text: URL-encoded or base64 forms of a value are not masked.
- A `Needs` line is read as one form by the loop and the `/build` preflight: line start, optional
  `-`/`*`/`+` marker, optional bold, `Needs:` (what `Blocked by` already took); the preflight names a
  `Needs` line the loop would ignore (`> Needs:`, `Needs env:X`) instead of calling it present.
  The preflight takes the names from the loop's own `needs_env`, so both agree (names on one line are
  separated by commas, semicolons or whitespace, each `env:NAME` optionally in backticks with a trailing
  `.`); any other `env:NAME` on a Needs line (`(env:X)`, `**env:X**`, `env:X/env:Y`, `env:X: text`) is
  flagged by issue and text. The "Needs line the loop ignores" warning needs `env:` on the line.

### Added

- Tests for the above. `tests/fakes/claude` records a session's values of the variables named in
  `record_env` (event `session_env`), and its worker outcome `print_env` puts a variable's value in its
  result.

## [1.56.3] — 2026-11-18

Follow-ups of the independent review of #245 and the owner's new systemd template unit (#247). The
rendered `/build` skill grows from 320 to 374 lines (bound in `tests/test_sync.py`: 380; it was 456
before 1.56.0).

### Changed

- `/build` starts the loop through the template unit `claude-build-serial@<repo>` from
  sekond/claude-config when it is installed and the repository is `~/repos/<repo>`: it writes
  `MILESTONE="<title>"` to `~/.config/claude-build/<repo>.env` and runs
  `systemctl --user start claude-build-serial@<repo>`, so the build gets the unit's MemoryMax=3G,
  MemorySwapMax=512M and TasksMax=1024. Without the template it falls back to the `systemd-run` unit
  `claude-build-serial-<repo>` (temporary files on disk, no limits) and says so. It checks both
  names before a start (a `systemctl start` of a running unit is silent), refuses a title with `"`,
  `\` or a line break before writing the env file, and the wait, the journal and the restart after
  `blocked` → `ready` use the unit it started. `/status` and docs/build-system.md name both units.

### Fixed

- `/build`'s PRD pull request pushes its branch and opens with `--title` and a `--body-file` filled
  from the PR template (`Refs docs/prd/<name>.md`, changelog `none`, labels `docs,no-changelog,no-issue`);
  without them `gh pr create` refused when run without a terminal. The branch switch is its own
  command, as the branch guard needs.
- `/status` reads the old dispatcher's board again (`scripts/build.py status`, when `.build/milestone`
  exists), labelled as the old dispatcher, until it is removed.
- `/build` says what to do with a spec council report that arrives after the owner's `go`: shown in the
  chat as information, it changes nothing by itself; the owner may stop the unit.
- `/build`'s list of the loop's exit codes matches `scripts/build_serial.py`: 4 also covers two failed
  reads of the milestones or the listing, and a stop by signal n exits 128+n.

## [1.56.1] — 2026-11-18

Follow-ups of the serial build loop's review (#241), one finding from a real run, and the independent
review of #244. `scripts/build_serial.py` grows from 727 to 804 lines (bound in `tests/test_sync.py`: 820).

### Fixed

- A milestone argument that is not the exact title (its number, other capitals) is resolved once at the
  start to the milestone's number and title; one that names no milestone or more than one refuses to start
  (exit 5, nothing changed). Before, it skipped the listing wait and a late blocker was labelled `blocked`.
- The milestone's issues are listed and counted by its number: gh reads any integer given to `--milestone`
  as a milestone number, so a milestone titled `7` (#12) listed milestone #7's issues.
- Two failed reads of the milestones or the listing during the start refuse to start (exit 4, a message,
  nothing written) instead of ending with a traceback.
- A re-list in the middle of a run that fails counts as "list unchanged" and logs one line; the run no
  longer crashes without its summary.
- The milestone's counter is read again with each listing during the start wait: an issue closed or filed
  during the wait no longer causes a wrong refusal or a start without a lagging issue.
- `Blocked by #N` with a number that does not exist blocks the issue ("#N does not exist") instead of
  waiting as "state unknown" on every run; any other failed read still waits.
- "listing complete after N s" is logged only when a second listing was needed.
- A red required check on the PR head gives the worker's retry what CI reported: the failing job and
  step and the last 40 lines of `gh run view --job <id> --log-failed` (per job: the run-level log refuses
  while another job runs), redacted before any cut, undecodable bytes replaced, introduced as CI's output
  to read, not instructions, in a fence the log cannot close; read with a 60 s limit; the prompt stays as
  before when the log cannot be read.

### Added

- Tests for the above. `tests/fakes/gh` answers `gh issue view` for a missing number with gh's not-found
  message, gives check runs a `details_url`, answers `gh run view --log-failed` (`run_log`, written as bytes;
  the run-level form refuses with `run_in_progress`), and reads an integer `--milestone` as a number, as gh
  does (`milestone_numbers` sets a milestone's number).

## [1.56.0] — 2026-11-18

`/build` drives the serial build loop (#231): one build is one milestone, checked by a preflight before
the owner's `go`, started as a user unit, and reported in the `/build` chat when it ends. The skill goes
from 456 to 320 lines. The old dispatcher (`scripts/build.py`), its tests and the skills only it uses stay
until #233.

### Changed

- `/build` plans one milestone (no roadmap of chained milestones, no contract page, no `agree` step) and
  runs a preflight before it asks for `go`: every secret named on a `Needs: env:` line and present in
  `.env` (names only; a missing one means no `go`), source terms recorded, every Done-when box checkable
  by a command, `Blocked by` numbers that exist (inside the milestone or closed, no cycle, read with the
  loop's own `blockers()`), and `build.required_checks` set and seen on a PR. Names like `*_KEY` or
  `*_TOKEN` anywhere in an issue's body are flagged too. An existing milestone (filed by a script) is used as it is.
- The council stays at the spec gate, on request (`build.council.spec` or the owner's ask), run in the
  background; one that does not answer is reported and never holds up the `go`.
- After `go`, `/build` merges the PRD PR, starts `scripts/build_serial.py` with the documented
  `systemd-run --user` command (TMPDIR and CLAUDE_CODE_TMPDIR on disk), waits in the background on
  `systemctl --user is-active` (re-armed when the wait times out), reads the run's `### Build summary`
  and reports what merged, what is blocked and why, and what waits; then tries one push. For blocked
  issues the owner swaps `blocked` for `ready` and `/build` starts the same unit again.
- `/issue`: a `contract` block binds only when the issue has one; a `[question]` waits for the owner
  instead of an answer during the build. `/review`: at most two reviews per issue, so every blocking
  finding goes into the first; the serial loop never asks the council (`council: not asked`); the contract
  check on follow-ups applies only where a contract page exists. `/status` reads the loop's unit,
  journal and tracking issue instead of `scripts/build.py status`. `/triage`: one wording fix.
- `docs/build-system.md` opens with "How a build runs now"; the old dispatcher's sections are marked as
  such. README points there.

### Added

- `@@BUILD_REQUIRED_CHECKS@@` for the skills; `sync.py` refuses a `build.required_checks` that is not a
  list of names (a bare key still means not set).
- `tests/test_sync.py` checks the rendered `/build` skill: the start command with TMPDIR, the preflight,
  the council at the spec gate only, the wait and report, and none of the old machinery.

### Removed

- Two dispatcher tests that parsed the build-contract template out of the `/build` skill
  (`test_the_page_template_of_build_parses`, `test_the_template_lists_the_generated_paths_under_may_change`):
  the template is no longer there. The dispatcher's page parsing keeps its own tests.

## [1.55.2] — 2026-11-18

Two defects of the serial build loop (#238, #236). `scripts/build_serial.py` grows from 665 to 727 lines.

### Fixed

- A start seconds after `/build` filed the issues saw only part of the milestone: `gh issue list
  --milestone` is GitHub's search, which lags (3 of 11 at first, 11 after about 100 s), and a healthy
  issue was labelled `blocked` for a blocker the listing had missed (#238). The loop now lists again every
  30 s until the listing has as many open issues as the milestone's `open_issues` counter (REST) less its
  open PRs, logs how long it waited, and refuses to start after 3 minutes (exit 4, nothing changed).
- A blocker missing from the listing is looked up by number: one in this milestone makes the loop list
  again and build it first; one open outside the milestone blocks with its real milestone or "no
  milestone" named (#238).
- A blocker whose state cannot be read means "waiting for #N (state unknown)", unlabelled, never closed;
  an issue whose own state cannot be read waits too instead of falling back to the start-of-run listing
  (#236).
- A PR found closed unmerged after a failed merge call is blocked with "closed without a merge", not
  reported as unconfirmed; the `unconfirmed` row of the summary keeps its explanation (#236).

### Added

- Tests for the above and for a rerun after `unconfirmed` (PR merged meanwhile, or still open and
  carrying the milestone). `tests/fakes/gh` can make the milestone listing lag behind the milestone's
  counter (`listing_hidden`) and answers the milestone's `open_issues` and `issues?milestone=N`.

## [1.55.1] — 2026-11-18

A replayable validation milestone for the serial build loop (#232). Nothing in the rendered repositories
changes.

### Added

- `tests/validation/`: eleven small issues for `sekond/playground` as data (`validation_1.json`), one for
  each case A1 to A7 of the audit's stage A (happy path, `Blocked by`, a review round, a shared file, an
  impossible criterion with a dependent, an obvious solution that breaks a test, and the deny rules).
  `file_milestone.py --repo owner/name [--dry-run] [--title ...]` files the milestone, blockers first with
  real numbers, using only the standard library and `gh`. It refuses a taken title, a missing label, or a
  default branch that already contains what the issues add, and prints the start command.
  `README.md` holds the pass line, the record table, the hand checks A9, A10 and A12, the playground
  checklist, how to read the result, and how to replay. A8 waits for the `/build` preflight (#231).

## [1.55.0] — 2026-11-18

A serial build loop that will replace the dispatcher (#230). The audit of 18 November found that the
dispatcher does not deliver unattended builds; the owner decided to cut it to one issue at a time under
the owner's own account. This release adds the loop beside the dispatcher. Nothing starts it yet, and
`scripts/build.py` is unchanged until the loop has built a real milestone (its removal is #233).

### Added

- `scripts/build_serial.py <milestone>`, about 670 lines formatted for reading: per open issue in `Blocked by` order a worker
  session (`/issue N --orchestrated`, one retry with the log tail), the integration branch merged in,
  `generated_check` and `verify_affected` run, `required_checks` waited for, up to `serial_review_rounds`
  fresh reviews, and a squash merge pinned to a head approved in this run; otherwise the issue is labelled
  `blocked` with the reason, and its dependents wait without a label ("waiting for #N" in the summary)
  and build on the next run once the root is fixed. One worktree (`.claude/worktrees/build`), one run per
  repository (`.build/lock`), state only in GitHub, a time limit on every git and gh call, a usage limit
  sleeps until the reset or ends the run when the reset is more than 6 hours away, one summary comment
  on the tracking issue, exit 0 for a completed run. It refuses to start without `required_checks`.
  Sessions run with `--permission-mode auto`, never with `--dangerously-skip-permissions`, each in its
  own process group, which is killed when the session ends or times out and when the loop is stopped;
  so are `generated_check` and `verify_affected`. A failed gh read is tried once more after 15 s. A
  merged PR always finishes its issue, also after a failed merge call or a `blocked` label.
- `build.max_budget_usd` (25): the loop's `--max-budget-usd` per session.
- `build.serial_review_rounds` (2): the loop's reviews per issue and run. The loop does not read
  `review_rounds_max`, whose default stays the dispatcher's 6.
- `build.serial_check_wait_min` (30): how long the loop waits for `required_checks` on a head. The loop
  does not read the dispatcher's `check_timeout_min`.
- Deny rules in every repository's `.claude/settings.json`, in every permission mode: `Read(~/server/**)`
  and `Read(//home/sebastian/server/**)` always; `Bash(docker)`, `Bash(docker *)`, `Bash(docker-compose)`,
  `Bash(docker-compose *)`, `Bash(sudo)`, `Bash(sudo *)`, `Bash(su)` and `Bash(su *)` unless the
  repository sets the new `deny_host_tools: false`. They also bind the owner's interactive sessions in
  the repository. They are a guard against accidents, not isolation: a script or `bash -c` that calls
  Docker, or `cat` on a file under `~/server`, is not stopped.

### Notes

- `--max-turns` is missing from `claude --help` 2.1.327 but accepted and enforced (checked with real
  calls); the loop keeps it. A session that hits it reports `errors: [...]` with no `result`; the loop
  now reads `errors`, so the issue's comment names the cause instead of "exited with 1".
- The summary column is "Permission denials": deny-rule hits count there; classifier blocks are not
  yet observed in a real run.
- construction_dashboard deploys with `docker compose` from its checkout: set `deny_host_tools: false`
  there before this release reaches it.
- Start the loop with `TMPDIR` and `CLAUDE_CODE_TMPDIR` on disk; the command is in `docs/build-system.md`.
- #230 asks for a `build.py` under 300 lines. The loop met that only with packed code; formatted for
  reading it is about 470 lines (the test bound is 480), with no feature added.

## [1.54.1] — 2026-11-18

The Issue link check no longer queues behind the test suite (#228). It is a six-second script, but
in a repository that sets `RUNNER` it ran on the single self-hosted runner behind 14-minute test
jobs: in Wattlas the queue wait had a median of 17.1 minutes and a p90 of 77.6.

### Changed

- `issue-link.yml` always runs on `ubuntu-latest` (GitHub-hosted) and ignores the `RUNNER`
  variable. It needs only `python3` and `gh`. Cost is about one billed minute per run. The
  other jobs still read `RUNNER`. The README and `runner/README.md` say so.
- `tests/test_runner_switch.py` expects the hosted runner for this one workflow.

## [1.54.0] — 2026-11-17

The ntfy push channel is gone. The owner ruled out ntfy and other push apps on 14 November
(#159): build events reach the phone only through the monitor chat, which reads the
`ship-kit-monitor` journal lines.

### Removed

- `build.notify_url`, the machine-wide `~/.config/claude-build/notify_url` file and
  `build.py notify-test`. A `.ship-kit.yml` that still sets `notify_url` fails sync with
  "notify_url was removed in 1.54.0 (build events reach the owner through the monitor chat),
  delete it".

### Changed

- Events that went out only by push now write one `alert` line with no `key`: a council BLOCK
  after a merge, a risky PR merged without a council verdict, a council check that gave up, a
  rules PR left to the owner, an issue waiting 30 minutes for a branch another worktree holds,
  a dispatcher that does not come up three autostart runs in a row, and a missing unit
  template (all critical and waiting for the owner, so the monitor's night rule cannot hold a
  line that is written once), and a milestone not started because every open issue waits
  (routine, once).
- Pushes that repeated an existing line are dropped without a replacement. That covers parks
  and usage and disk pauses, which already write `parked` and `paused` lines, and a contract
  hold, a stopped build and a held milestone, which health already reports as `contract-`,
  `stopped-` and `held-<milestone>` alerts.
- The milestone end: the `finished` line counts the issues left open, and waits for the owner
  when any are parked or open. Open issues that cannot start (blocked, or missing the `ready`
  label) also get one critical alert waiting for the owner; parked ones reach the owner through
  health's `parked-<milestone>` once no dispatcher runs.
- Health's `held-<milestone>` and `contract-<milestone>` alerts now also open for a held
  milestone on no roadmap of this clone (two clones met, or the clone lost its state), one this
  clone once recorded as waiting, and a contract hold before the milestone's first event. Until
  now only a push reached the owner then.
- Health runs on the build user's autostart timer, so its alerts (contract holds, stops, holds)
  reach the monitor only from clones in `build.start: autostart`. A clone in session mode has
  the tracking-issue comments and the dispatcher's own lines.
- A later milestone that the end notice names as waiting is told to the monitor once, as before
  it was told by push. A hold no longer retries a push until it is delivered: the tracking-issue
  comment and the `held-<milestone>` alert are its notices.

## [1.53.1] — 2026-11-17

From the kitdemo v4 test build, which never started: kitdemo v3's dispatcher could not check out
`main` for 45 minutes and stopped, and the owner heard nothing.

### Fixed

- `verify_main` checks out with `--force` in the dispatcher's own `build-main` worktree, so a
  tracked file a test run rewrote there (bytecode the next commit deletes, say) no longer fails
  every check of the integration branch.
- Health opens a critical `stopped-<milestone>` alert, waiting for the owner, when the build
  stopped a milestone that is still open, with the command that resumes it. A stop the owner
  made with `build.py stop` gets none. A stop blocks every start in the repository, and until
  now it reached no monitor.
  - Health reads the same state files autostart does, so a stopped milestone that is no longer
    on the roadmap is reported too.
  - The alert carries only the build's own sentence, never the task manager's words.

## [1.53.0] — 2026-11-17

From the kitdemo v3 test build: three manual steps in a three-issue milestone. A test build
must run from the owner's `go` to its retro without them.

### Changed

- A file outside an issue's contract that the task manager allowed in its answer to the worker's
  question counts as part of the contract (#212), under four limits:
  - The file must be on the answer's `Allowed files:` line, as an exact path. A file merely
    mentioned in the answer does not count.
  - Only the first `[answer]` after the newest `[question]` counts, read when the task manager
    gives its ANSWER verdict to that question.
  - It applies only where a confirmed build contract page applies, the page must allow the file,
    and a protected file never counts.
  - An unpark forgets it.

  A `contract_widened` event and a comment on the issue record each widening. The task manager
  is told to write the line, and only in an answer that says yes.
- Autostart puts back Python bytecode (`*.pyc`, `__pycache__/`) that a test run rewrote in the
  clone, so it no longer refuses to start or resume over it.

### Added

- Health opens a critical `autostart-blocked` alert when autostart has not been able to update
  the clone for 15 minutes, so a stalled start is no longer silent.

## [1.52.0] — 2026-11-17

From the build system audit (#186): several approved, independent PRs are verified with one
`verify_main` run instead of one per merge.

### Added

- `build.batch_verify` (default `true`): when two or more approved PRs are ready to merge in the same
  pass, with pairwise disjoint files and no `Blocked by` between them, the dispatcher merges them one
  after another as before but runs `build.verify_main` once, after the last. Green verifies the whole
  batch (a `batch_verified` event with the issues and the run's minutes). Red bisects over the batch's
  merge commits and files the red-main P0 for the first merge that turns the branch red. `false` keeps
  one run per merge.
- Once a member of a batch has merged, only the batch merges until its one check; before that, a
  batch whose checks still run holds back no other approved PR. No merge lands on top of a check
  still owed, and once `main` turns red the rest of the pass merges one by one. No
  batch forms while a red-main P0 is open, so a fix that leaves `main` red still stops the build
  as before. A folder against a glob counts as overlapping when the glob can match below it.

## [1.51.0] — 2026-11-15

The owner asked for a retro of every build, a build that ends badly included (#159). Two
reviews of #166 showed the first design was unsafe: killed by the timer's limit, and able to
undo the owner's `start` (#167).

### Added

- A milestone that ends without finishing (the dispatcher died, autostart holds it, a stop) gets
  a retro once its work has been quiet for `retro.bad_end_min` (60) minutes, with no dispatcher
  and none starting. `health` starts it as its own transient user unit
  (`claude-build-retro-<repo>`), which holds `.build/lock` marked `retro`.
- While it runs, `start` starts the dispatcher's unit anyway and `build.py run` waits for the
  lock (up to `retro.ended_timeout_min` + 5 minutes) instead of exiting, so it works with or
  without claude-config's template unit; `stop` ends the retro unit too. The retro saves only
  its own fields (`State.save_own`), so it cannot write back a stale `stopped`. Its task-manager
  call has one budget of `retro.ended_timeout_min` (10) minutes, with no second try.
- One retro per ending, decided from work events only; it does not use up the finish retro of a
  later finish with no new merge. A failed start or retro sends one routine monitor line, and
  `health` retries a start at most once an hour.
- A privileged user never starts or runs it. The unit passes `TMPDIR` and `CLAUDE_CODE_TMPDIR`.
  An ending whose last work is older than `retro.bad_end_max_days` (7) gets none.

## [1.50.1] — 2026-11-17

Small hardening from the issues filed on 15 November (#195, #196, #197, #198, #199).

### Fixed

- `kit/settings.json` allows `git checkout*` next to `git switch*`: the dispatcher and some
  `verify_main` commands use it, and a prompt hangs an unattended session (#195).
- `GIT_TERMINAL_PROMPT=0` for the dispatcher, autostart and health (set in `scripts/build.py`, so
  every unit gets it whatever its template) and for every session: a git that wants a password
  fails at once instead of waiting until the unit's time limit (#196).
- Health reports a clone whose git has no `user.name` or `user.email` as a setup gap, with the
  command to set them, and the dispatcher warns at start. No identity is made up (#197).
- When autostart cannot update a clone with changes, it names the first three changed files (#198).

### Changed

- Docs: how the owner can run commands as the build user without a password prompt, and what
  that permits (#199).

## [1.50.0] — 2026-11-15

From the Wattlas polish retro: the wait for checks before review took 90% of each issue's time,
and a send-back then needed a second full CI cycle (#158).

### Changed

- The reviewer starts while the PR's checks still run (`build.review_during_checks`, on by
  default); only the merge waits for green, and a check that turns red goes back to the worker
  after the approval. A conflicting PR is still sent back first (#156). The reviewer is told to
  look at the checks once instead of watching them (its short-depth text says "no red check",
  not "the checks passed"). While GitHub reports the PR's mergeability as `UNKNOWN`, the
  dispatcher keeps waiting (up to `checks_grace_min`) before it starts the reviewer. A red check
  after the approval costs a review round and goes back with its first failing line.
  `review_during_checks: false` keeps the wait before review.
- Stats and the retro show "Waiting for checks before merge" (new `checks_waited_merge` event,
  from approval to green) apart from "Waiting for checks before review"; the catch-all waiting
  row no longer includes it.

## [1.49.2] — 2026-11-15

Autostart follow-ups from the review of #130 (#131, points 1, 3 and 4).

### Fixed

- A dispatcher unit that is `active` but holds no lock yet counts as starting, like the restart
  window, so a dispatcher that crashes at every start on an all-finished roadmap is still
  counted and reported.
- `start` during autostart's update of the clone waits for the update (it marks the lock with
  `.build/lock-update`) instead of queueing behind what looked like a running build and starting
  nothing.
- A `lock-update` note left by a killed autostart is stale: `start` ignores a note whose process
  is gone, and a dispatcher removes it once it holds the lock.
- Autostart asks again whether a dispatcher runs before counting a unit that is coming up, so a
  dispatcher that started during the clone update is not counted as a failed start.
- Tests that fail when the flock in the clone update, the note, `start`'s wait, the `held`
  count clearing or the quiet privileged exit in session mode is removed.

## [1.49.1] — 2026-11-15

Follow-ups from the review of the build contract (#117).

### Fixed

- A page with a non-UTF-8 file name that names the same milestone as a usable page is no longer
  skipped silently: the build holds with "two build contracts name it".
- A page name is judged UTF-8 on its bytes, so a valid UTF-8 name is no longer refused under a
  locale that is not UTF-8.
- At the merge, a failed fetch no longer judges the last fetched copy of the contract: the merge
  waits and tries again on the next pass.
- The forced reread of the contract before a merge happens once per approval, so a polish merge
  gate that waits no longer refetches on every pass.
- `build.contract_read_seconds` refuses booleans, NaN and infinity.

## [1.49.0] — 2026-11-15

Three retro findings on the end-of-milestone digest (sekond/ship-kit#77, #72, #122).

### Fixed

- The digest reads the milestone's issues again when it is written. An issue in no bucket
  (merged, parked, open) is listed under "Unaccounted" with its state, so a merge that lands while the digest is
  written no longer vanishes from it (#77).

### Added

- The digest lists open issues blocked by a parked issue or by one closed as not planned,
  with the blocker's number. Rewriting the dependents (the `/triage` half of #72) is not part of
  this change.
- The digest and the retro show the council's plan verdict with the orchestrator's answer:
  `Council: REVISE (3 of 3) → 13 fixed, 3 rejected, 0 for the owner`, or `unanswered` when a
  REVISE has no `## Orchestrator response`, read from `docs/prd/<name>.council.md` (#122).

## [1.48.1] — 2026-11-15

Follow-ups to the council check from the reviews of #109 and #110 (sekond/ship-kit#111, points 2 to 6).

### Fixed

- An unreadable council verdict file (a decode or permission error) no longer counts as a GitHub
  failure: the held-back check falls through to the normal check instead of giving up after 5 tries.
- At the merge, a failed GitHub read adds the PR to the held-back council checks instead of only
  logging, so the retry covers it.
- `council.py` writes its report to a temp file in the same directory and renames it, so a writer
  that dies leaves no cut file.
- A council call started by the dispatcher gets its own session and is ended by the stop path and
  at exit like worker sessions, so it cannot outlive the dispatcher and write a verdict nobody reads.

- A verdict file is set aside (`.posted`) once its verdict is posted, so a held-back check never
  restores and posts it a second time; a killed `council.py`'s leftover temp file is cleared when
  the next call for that PR starts.

### Tests

- The restart test asserts exactly one posted verdict and one `council_merge` event; new tests cover
  the give-up push, a restored BLOCK, an unreadable verdict file, the held-back read at the merge,
  the council child's session and its end on stop, and the atomic report write.

## [1.48.0] — 2026-11-17

The kit's own tooling (no change for repositories).

### Added

- `bin/merge-train <pr> ...`: lands several approved PRs with one CI run. It checks each member's
  approval of its own head, merges the heads into a `train-<date>` branch from main, renumbers each
  member's changelog section in train order (a new minor stays a minor, the rest are patches),
  keeps both sides where two members added tests at one place, stops on any other conflict, and
  opens one train PR that closes every member's issues. `--close <train>` closes the members after
  the train merged. `--dry-run` builds it locally only.

## [1.47.8] — 2026-11-17

The kit's own CI (no change for repositories).

### Changed

- The suite is split by measured duration (`tests/conftest.py`, `tests/durations.json`) into three
  shards that run at once: half on the homeserver (`shard-self`), a quarter on each of two
  GitHub-hosted runners (`shard-hosted`, about 10 billed minutes per run). The `test` job, the one
  `bin/merge-pr` requires, passes only when every shard passed somewhere: a hosted shard GitHub
  refuses (billing, quota) or that fails runs again on the homeserver. `bin/merge-pr` leaves the
  `shard-*` jobs to it.

## [1.47.7] — 2026-11-17

The kit's own CI (no change for repositories).

### Changed

- `test.yml` no longer runs the suite on a push to `main`. That run checked the tree the PR's own
  run had just passed, and it held the single runner for about 10 minutes after every merge, in
  front of the next PR's run.
- The suite runs with 8 workers and work stealing: 502 s instead of 627 s on the 4-core runner,
  measured on 17 November.
- `bin/merge-pr` refuses a PR whose head is behind its base, so the tree the `test` job passed is
  the tree that lands.

## [1.47.6] — 2026-11-15

Wording and skill fixes (#23, #70, #76, #72 in part, #111 point 1, #131 point 2).

### Changed

- README: the owner says two words per change (the plan and the release); the merge happens on
  green, with a `merge` word only for promotion hops (#23).
- `/issue --orchestrated`: always branch from and target the integration branch, never another
  issue's branch; a needed unmerged change is a `[question]` naming its PR (#70).
- `/triage`: a scope change during a build, or an issue that replaces another, rewrites the PRD
  section with a dated `Changed` line, renames the milestone if needed, updates the dependents'
  spec and `Blocked by:` lines, and closes a superseded issue as not planned, after the owner's
  word (#76, #72).
- `/build`: with a contract, the contract's `files` list is the allowlist, so new fixtures are
  named there (#111).
- Docs, the 1.31.2 entry and `update_clone`: a dispatcher unit starting during the clone's
  update exits 1 and is restarted 60 s later; it does not wait (#131).

## [1.47.5] — 2026-11-15

From the build system tests and fleet sync: auth helper suppression, test execution latency,
and branch switching (#191, #192, #193).

### Fixed

- `bin/kit-update` and `templates/scripts/build.py` strip `GIT_CONFIG_COUNT` and `GIT_CONFIG_*`
  overrides from subprocess environments so git commands reliably inherit global credential
  helpers (`gh auth git-credential`) in child shells (#191).

### Added

- `bin/kit-update` adds `--checkout` to switch clean client repositories to their configured
  `integration_branch` before synchronizing, avoiding manual branch switching across the fleet (#193).

### Changed

- `tests/test_build.py` caches a pre-rendered base template repository for `Harness`, avoiding
  repetitive bare git initializations and template rendering across tests (#192).

## [1.47.4] — 2026-11-15

From the global build system audit (15 November): red checks looping on unpushed heads, process
cleanup syscall overhead, and serial fleet updates (#185, #188, #189).

### Fixed

- A check that stays red on the approved head after a send-back parks on the second pass instead
  of repeating review and task-manager rounds on the exact same commit (#185).
- Session cleanup (`end_orphans`, `kill_tree`) terminates the session's process group directly
  and filters `/proc` scanning by the running user's UID, skipping foreign processes and reducing
  unnecessary syscall overhead on multi-tenant hosts (#188).

### Changed

- `bin/kit-update` synchronizes clean client repositories concurrently using a thread pool
  instead of serial iteration, keeping alphabetical output ordering while accelerating fleet-wide
  rollouts (#189).

## [1.47.3] — 2026-11-15

From the kitdemo v1 run: a worker wrote the PR body freehand, and the changelog line's format
was first checked by a send-back (#153).

### Changed

- `/issue` opens its PR from `.github/pull_request_template.md`, filled in place
  (`--body-file`), with the first commit's subject as the title.
- The shipped `issue-link.yml` also fails a PR with no changelog line: none under a
  `## Changelog` / `## Changelog line` heading or after a `Changelog:` label (comments do not
  count, and `none` needs the `no-changelog` label). A release or promotion PR is exempt. A
  missing line is then a red check, not a review round.

## [1.47.2] — 2026-11-15

From the audit 3 build: the council blocked a PR on a trade-off its PRD settles and on behaviour
older than the PR, and the reviewer spent its session rebutting each point (#157).

### Changed

- The council's context file gives it the issue's Done-when boxes verbatim (from the Done-when
  section when the issue has one), the milestone's PRD (up to 20 000 characters), and the risky
  files as they stand on the integration branch before the PR, with line numbers (up to 30 000
  characters, the first 10 files).
- The PRD starts with the section that names the issue (`#<issue>`), then the rest from the top
  as the room allows, with a `[… cut: N more characters of the PRD]` note. Cut or omitted base
  files are noted too.
- A base file is labelled new in this PR only when its path is absent on the base branch; an empty,
  binary or unreadable file is labelled as such. A non-UTF-8 file no longer stops the council.
- The council's merge brief asks for each point whether the behaviour exists on the base branch
  (non-blocking unless the PR makes it worse), and treats a fix that contradicts a Done-when box
  or a settled trade-off as a conflict for the reviewer to note, never as a reason for BLOCK. It
  blocks only for a point that is new in this PR or made worse by it.

## [1.47.1] — 2026-11-15

From the audit 3 build on 14 November: a PR that conflicted with `main` waited 45 minutes for a
required check GitHub never starts on a conflicting PR (#156).

### Fixed

- While a PR waits for its checks, a `CONFLICTING` PR goes straight back to its worker, which
  merges the integration branch, resolves the conflict and pushes. The dispatcher comments on the PR
  (no reviewer session) and records a `conflict` event; it spends no review round and no worker attempt, and after
  three such rounds the issue parks with "merge conflict with `main`" and the conflicting files.

## [1.47.0] — 2026-11-15

From the retro of the kitdemo v2 run: the owner confirmed a plan whose issues had no contract
block, and the build parked the first one on its first pass (#168).

### Added

- `scripts/build.py check-plan` also flags, with `build.contract` on, every open issue the build
  would park for its contract block (missing, not valid JSON, a check without kind or value,
  fewer checks than Done-when boxes), with the dispatcher's own defect text. `/build` runs it
  before the gate, so the plan is fixed before `go`.

## [1.46.2] — 2026-11-15

Small follow-ups from the reviews of 1.44–1.46 and the kitdemo v2 run (#170).

### Fixed

- The retro's comparison names the previous milestone by its title (`kitdemo v1`), not by its
  event file's name (`kitdemo_v1`).
- After a retro the task manager holds the same State as the dispatcher, so a later call cannot
  save an older one over `retro_at`.
- An unpark makes the next board write immediate, so the status record (and the health status
  read from it) no longer shows the park for another `board_seconds` after a resume.

### Changed

- Docs: the `retro` monitor line's `refs` field is listed; the `prune_logs` docstring and the
  1.44.0 entry name the logs it removes correctly.

## [1.46.1] — 2026-11-15

From the retros of the kitdemo v2 test run in sekond/playground (#169, #171).

### Fixed

- The task manager is given the milestone's own PRD: the `PRD:` line of the build contract page
  that lists the milestone, else `docs/prd/<milestone>.md` with spaces as hyphens
  (`kitdemo v2` → `kitdemo-v2.md`), before and after a ` — ` subtitle. The first word alone is
  the last resort; it gave `kitdemo v2` the v1 PRD.
- The task-manager skill is started with no argument: Claude Code handed the whole first
  message to it as the argument, so the milestone name in its text and in its
  `gh issue create --milestone` command became a 40-line block. The skill now takes the
  milestone from the message's `MILESTONE:` line.
- The carried summary says each decision once. A milestone resumed after its end carried its
  own decisions twice, and the standing-rules line appeared twice.

## [1.46.0] — 2026-11-14

The retro is the build's post-mortem (sekond/ship-kit#159). It knew only what the dispatcher
noticed and never compared (#162). A retro for a build that ends without finishing follows in
its own change (#167).

### Added

- The retro lists the milestone's health alerts with how long each was open, and the task
  manager is asked for one proposal per critical alert, or why none is needed.
- The retro sets its headline numbers beside the previous milestone's (the one before it on the
  roadmap, never `polish`)
  (wall clock, merged, parked, median lead, send-backs, first-pass merges, cost, critical alerts).
- The `status` line's alerts carry `waits_owner`, so a monitor that starts while an alert is
  already open still knows whether it waits for the owner.

## [1.45.0] — 2026-11-14

From the discussion on build observability (sekond/ship-kit#159): on 14 November a PR sat 45
minutes "waiting for its checks" with no check started, nothing noticed, and the owner heard
nothing when the build ended (#161).

### Added

- `scripts/build.py health`: checks the clone from outside the dispatcher and writes monitor
  lines to the journal. The build user's timer runs it after `autostart`. Critical: a dead or
  stuck dispatcher, a held milestone, a milestone ended with parked issues, a PR whose checks
  never start or sit queued with no runner (and whether it conflicts), a milestone whose build
  contract waits for the owner's `go`, low disk or `/tmp`, a failing `gh` or Claude login (an
  outage is not counted as one). Routine: a Claude login about to expire, setup gaps. One `alert`
  line when a finding opens, one `cleared` when it ends, a `status` line every run. Open alerts
  show on the board and are recorded as events for the retro. Settings under `build.health`.
- The dispatcher writes `merged`, `parked`, `paused`, `finished` and `retro` monitor lines, a
  heartbeat (`.build/heartbeat.json`) and a status record (`.build/status.json`) without any
  session text. The line format is in `docs/build-system.md`, "Health and the monitor chat".

## [1.44.0] — 2026-11-14

From the discussion on build observability (sekond/ship-kit#159): nothing pruned `.build/logs`,
and one clone held 32 MB of session logs after three days (#163).

### Added

- When a milestone finishes, the dispatcher removes the raw session logs (every session's `.log`
  and `.txt` files: worker, reviewer, agree, task manager) of older milestones. It keeps those of the last
  `build.keep_logs_milestones` milestones (default 5) or of the last `build.keep_logs_days` days
  (default 14), whichever keeps more; `0` for both keeps everything. `dispatcher.log`, the
  events, state, retro and council files stay: the retro reads them. It logs one line with how
  many files it removed.

## [1.43.2] — 2026-11-14

Docs only (no change for repositories beyond the kit's own docs).

### Changed

- The roles diagram in `docs/build-system.md` is now an SVG in the drawing language of the build
  diagram on sekond's practice page, generated by `docs/diagrams/render_build_diagram.py`
  (border encodes the role; green for the owner's two words). Both diagrams there show the build
  as it runs since 1.39: the build user's
  autostart on the confirmed contract page, `/agree` before code, the dispatcher's own checks
  and the wait for CI before a reviewer, red checks back to the worker without a review round,
  full or short reviews with one follow-up per PR, the quick look before the task manager, a
  fresh task manager per milestone, standing rules in `docs/agents/build-rules.md`, and the
  council's context file.

## [1.43.1] — 2026-11-14

From the watched run on a sandbox repository (kitdemo v1, 3 issues in 8 minutes): one PR went back
18 seconds after it opened for "add a changelog line" while it had one under a bold label, and the
retro and the task manager called that send-back "a full review round" (sekond/ship-kit#153).

### Fixed

- The PR metadata check accepts a changelog line given as a label (`**Changelog:** Add X`,
  `**Changelog line**: Add X`, `Changelog: Add X`) as well as under a `## Changelog` heading. An
  empty label, or one holding only an HTML comment, still fails.
- A send-back from the dispatcher's own check (PR metadata, an agreed command, red checks after
  the approval, a refused merge) says so in its review comment and is recorded as the dispatcher's.
  The retro lists those apart from the reviewer's send-backs, `build.py stats` counts them apart,
  and "merged on the first review" and the council's upheld BLOCKs count only the reviewer's. A failed
  agreed check still counts as a send-back on a failed Done-when box. The task manager's and the
  worker's prompts no longer say "the reviewer" for a count that includes the dispatcher's checks.

## [1.43.0] — 2026-11-13

A cheaper task manager and a better-informed council (#128, #126, item 10 of #138). In the Wattlas
audit build one task-manager session ran through three milestones and each call re-read every
earlier digest; 3 of 4 council BLOCKs were overruled because the council could not see what was
already merged.

### Changed

- The task manager starts a fresh session per milestone, with a short summary carried from the
  milestone before (its decisions, parks with causes, open retro issues, where the standing rules
  are). The skill says so.
- `signal` and `heartbeat` events go to `build.task_manager_light_model` first (default
  `claude-haiku-5-5`, a one-off session that is read-only, runs without the skill and answers
  WAIT or ESCALATE); only an answer other than WAIT reaches the task manager's own session.
  `""` turns the quick look off. `build.py stats` counts quick looks apart from the task
  manager's sessions.
- The merge council gets a context file: the integration branch head, the PR's `Blocked by:`
  issues and whether they are merged, files changed outside the risky paths, and test files
  touched; the risky diff gets what is left of a 150 000-character budget. Its brief says not to
  report as missing what the context lists as merged.
- The retro counts council BLOCKs that were upheld (the PR was sent back afterwards) and those
  the reviewer overruled and merged, with the reviewer's reason in the event record.

### Fixed

- `REDIRECT` and `PARK` lines in a heartbeat answer take effect; before, they were ignored.

## [1.42.0] — 2026-11-13

Numbers the dispatcher computes (#132, #137, #129, item 9 of #138). A Wattlas retro reported
"21 calls at 162,97 $" by adding up a session's running totals, about ten times the real spend;
reviewer cost was not recorded at all; a retro of a milestone built over several passes said
"0 merged · 0 parks".

### Added

- `scripts/build.py stats [<milestone>] [--since <ISO time>] [--json]`: the window, merged,
  parked, attempts, send-backs and first-pass merges; each issue's lead time split into worker,
  review, checks, parked and other; minutes by number of live sessions and idle gaps of 30
  minutes or more; and per role: sessions, calls, active minutes, turns and cost.
- The retro quotes those tables and what GitHub says about the milestone (closed, parked,
  other open), and names it when this clone's event record holds fewer merges than GitHub
  (passes run in another clone, such as before a move to the build user). The task manager is
  told to quote these numbers and never add up costs itself.

### Changed

- Costs are per-call deltas: a call's cost is the session's running total minus the highest total
  already seen in that session not above it, kept in `.build/costs.json` across milestones, so a
  resumed session running as two chains counts its real spend.
- Reviewers run with `--output-format stream-json` like workers, with a readable `.txt` beside the
  raw log; their turns and cost are recorded. `build.py watch` follows both from the `.txt`.
- Every session that ends (delivered, failed, timed out, redirected, parked, split, paused or
  stopped) records its minutes, turns, cost and tokens (input, output and cache) once.
- Task-manager calls recorded before 1.42 hold a running total, so `stats` and the retro leave
  their cost out and say how many older calls were not counted.
- A streamed session counts as stopped by the usage limit or a full disk only on the CLI's own
  error, not on its prose. A worker whose CLI dies on a full disk without saying so in its result
  is not refunded the attempt; the free-space pause still stops the build on the next pass.

## [1.41.0] — 2026-11-13

One follow-up per feature PR (#133, #79, item 8 of #138). The Wattlas polish milestone held 14
follow-ups from a handful of PRs, several filed twice across review rounds or repeating an open
retro; each paid a full worker, CI and review cycle.

### Changed

- `/review` files one follow-up issue per feature PR, holding every non-blocking finding with a
  `Files:` line. A later round extends that issue while it is still `ready`; once it is being
  worked on, the new points go into a new issue with `Follow-up of #N`; one that waits for the
  owner takes the points that also need the owner. The labels are checked again right before the
  edit, in one shell command. A point an open follow-up or open `retro` issue already covers is
  left out (a comment there instead). The task manager's merge-with-follow-ups files the same way.

## [1.40.1] — 2026-11-13

The kit's own CI (no change for repositories).

### Fixed

- The kit's tests no longer leave a `ship-kit-rendered-*` folder in /tmp per run (4,512 had
  piled up, 860 MB of the homeserver's RAM disk), and CI runs them in the runner's own temp
  folder. The test harness turns the free-space pause off (`min_free_mb: 0`) so a full host disk
  cannot make unrelated tests hang until their timeout.

### Changed

- The kit's CI runs the tests only on PRs that are ready (not drafts), and a newer push cancels
  the older run of the same branch or PR. `bin/merge-pr` judges the newest run of each check on
  the head and requires the `test` job to have passed: a skipped one, as on a draft, does not
  count, and an older run cancelled by a newer run of the same head does not block.

## [1.40.0] — 2026-11-13

Review shaped to the change (#119, most of #134, item 7 of #138). In the Wattlas audit roadmap, review
took 665 minutes against 601 of work: reviewers sat through 20-minute test jobs inside their own
sessions, and a one-line follow-up got the same 26-minute review as a new pipeline.

### Changed

- A ready PR waits for its checks before the reviewer starts, a later push and a re-review after
  a moved head included. A red check goes straight back to the worker with its first failing line,
  without a review round and without using a worker attempt (up to three times). A billing
  refusal, a fourth red run, no checks after the grace, or checks still pending after
  `merge_wait_min` go to the reviewer as before. A PR merged by hand meanwhile goes on to the
  merge checks. The board shows "ready, waiting for its checks"; the retro shows the wait as its
  own row and names the PRs that got a short review. Not yet measured: how often a short review
  was contradicted later.
- A small follow-up (from a review or in `polish`, under 150 changed lines outside
  `build.contract_generated`, on no risky path) gets a short review: Done-when list, checks and
  diff, without re-reading the PRD. A risky path always gets the full review.

## [1.39.0] — 2026-11-13

No false alarms (#80, the signal part of #140, item 6 of #138). In the Wattlas polish milestone,
10 "slow" signals were all workers waiting on their own 10-minute suite: 10 of the task manager's
13 decisions.

### Changed

- The slow signal's median counts only sessions that made their PR ready without failing or
  timing out (a send-back round whose PR was already ready does not count), needs at least five
  of them, and with `build.required_checks` never fires below the time that check took in its
  latest successful run on the integration branch.
- Neither `slow` nor `silent` fires while the worker's last call is its own test command (or the
  whole `build.verify_affected` command) that has not returned, nor once the session has made its
  PR ready. A send-back round keeps both signals.

## [1.38.0] — 2026-11-13

No spurious parks (#127, #123, #136, item 4 of #138).

### Changed

- The dispatcher holds an issue's planned files against the build contract before a worker
  starts: the contract block's files or, without one, the issue's `Files:` line read strictly
  (colon, path-shaped words, no code blocks; not for a P0). In polish only the pages' `never
  touches` counts, as at the merge (Wattlas #1114 was built in full and only then parked for
  `functions/**`). It parks with no attempt used.
- `/review` files a follow-up that needs files outside the build contract without `ready`, with
  `Outside the build contract: <paths>` and a `Files:` line, so it reaches the owner as a decision.
- `/build` names generated outputs by family (`site/data/assistant_*.json`) in
  `build.contract_generated` and so on the page's `may change`; the page stays the only list the
  dispatcher enforces.

### Fixed

- An issue whose branch is checked out in another session's worktree (anything but the
  dispatcher's own `issue-N`/`review-N`, wherever it sits) stays queued instead of parking after
  two failed `git worktree add` calls, without taking a worker slot; a reviewer, a send-back and a
  task-manager retry wait the same way. It starts once that worktree lets go of the branch (stale
  registrations are pruned first); the owner hears it once after 30 minutes.

### Upgrade note

- Wattlas: add its generated families to `build.contract_generated` (`site/data/catalog.json`,
  `site/data/search.json`, `site/data/assistant_*.json`, `site/llms*.txt`, `site/method-*.html`,
  `docs/assistant/eval/questions.resolved.json`, `pipeline/tests/fixtures/_seo_*`) before the next
  `/build`, so its page lists them; the issue-level contract check reads the list once
  `bin/kit-update` has re-rendered `scripts/build.py`.

## [1.37.0] — 2026-11-13

The worker checks what CI checks (#139, #140, item 5 of #138). In the Wattlas polish milestone, 5
of 6 send-backs were CI's stale-artefacts step; in audit 2, workers spent most of their time on
13-minute full-suite runs, and one ended in `pkill -f pytest`.

### Added

- `build.generated_check`: the command that rebuilds every generated file and fails when the
  tree changed. Workers run it before marking a PR ready and commit what it rebuilds, resolve a
  conflict in a generated file by running it again, and the reviewer sends back a PR the check
  would change. `sync.py` warns when a CI workflow checks staleness and the key is unset.
- `build.verify_affected`: a command that takes the changed paths (committed, uncommitted and new
  files) and runs only the tests that cover them. With it, an orchestrated worker's verify gate is
  that command (and the generated check), in the foreground, not `verify_command`; CI and
  `verify_main` run the full suite. The `/build` gate shows both keys. Both must be one string
  under `build:`.

### Changed

- Workers never kill processes by name or pattern (`pkill -f`, `killall`): other workers run on
  the same machine.

## [1.35.0] — 2026-11-13

No empty milestones (#71, item 2 of #138). In the Wattlas audit build, audit 2 and audit 3
started within minutes of audit 1 ending on a park, with every issue waiting on it: 0 worker
attempts each, but a plan-council line, task-manager turns and four owner messages that said
nothing audit 1's digest had not.

### Added

- A milestone whose open issues all wait on open issues of other milestones (directly or
  through one of its own) is not started. It is recorded in its state and shown by `status`; the
  end notice of the milestone before it names it and what it waits on, so the owner hears it
  once; a dispatcher that meets it without such a notice pushes it once. The dispatcher
  builds the next milestone that can start and looks at the waiting one again after each.
- Autostart starts nothing when every milestone it would start only waits that way, and starts
  it once one of its issues could start. A waiting milestone behind one that runs is still
  queued with it.
- A milestone already under way (a merge, an attempt, a park, a board) is never held, an issue in
  flight counts as able to start, the push goes out once when a milestone is first held, `status`
  shows the milestone being built, and polish is built while a milestone waits.

## [1.34.0] — 2026-11-13

Fewer parks (#141, #120, item 3 of #138). In the Wattlas audit build, #1037 parked for 383 of its
437 minutes on two answers the next build would have asked again, on a key a workflow already
had, under a park text that pointed at a `[question]` comment that did not exist.

### Added

- Standing rules: when the owner answers on a parked issue and unparks it, the task manager says
  which part applies beyond the issue, and the dispatcher opens a PR adding it to
  `docs/agents/build-rules.md`. It merges that PR only while its head is the commit it pushed, it
  changes only that file and its checks passed, and otherwise comments on it and tells the owner
  once. Only comments by someone who may push to the repository count, without the build's own. The file on the integration branch goes into every worker and reviewer prompt; a PR
  that breaks a rule is sent back, and a build PR that changes the file parks.
- `build.secret_workflows` (`NAME: workflow.yml`): an issue with `Needs: secret:NAME` gets
  `gh workflow run <file> --ref issue-N` in its worker prompt. A worker that stops for such a
  secret is answered with that command and started again once, instead of a park. The command is
  given only while the workflow exists on the integration branch and the branch's copy is the
  same; the branch's code runs with the secret, so map only workflows meant to run on a branch.
- A park comment quotes the PR's `Known gaps` and the first failing line of a red check (an
  assertion before any error line). The retro classifies the dispatcher's reason, not the quotes.

### Changed

- A park for a key or secret the host lacks says `environment: missing secret <NAME>` (or
  `env`), and the retro counts it as `missing secret`, not an owner decision.
- `/build` lists the standing rules the planned issues touch, maps workflow-only secrets, and
  flags issues that change the inputs of a secret-dependent regeneration. The review and issue
  skills read the rules from the prompt.

### Upgrade note

- Set `build.secret_workflows` per repository (Wattlas: `GEMINI_API_KEY: refresh-data.yml`, and
  the model key of `assistant-answers.yml`) and run `sync.py`. The build user's token must be
  allowed to run workflows (`gh workflow run`).

## [1.32.0] — 2026-11-13

Parallel by default (#135, item 1 of #138). In the Wattlas audit build, shared files written as
hard `Blocked by:` lines left nine issues across three milestones waiting on one parked issue.

### Added

- `Serialise with: #N` at the start of a line: the dispatcher never starts the two issues at once,
  whichever side names the other and whatever `area_exclusive` says, and a park of one never holds
  the other. The progress board shows `queued, serialised with #N` while its partner runs.
- `scripts/build.py check-plan <milestone> ...`: flags every `Blocked by` between two issues whose
  `Files:` lines do not overlap and that names no output (`Blocked by: #N — uses <what>`), and
  exits 1 until each is explained, changed to `Serialise with:` or dropped. Pairs where an issue
  has no `Files:` line are not judged. Only a reason that names an output (`uses …`, `needs …`,
  not shared files) clears a flag; explained ones are listed for the gate.

### Fixed

- `Blocked by:` and `Serialise with:` count only at the start of a line (a list marker or bold
  allowed). Before, "blocked by #N" anywhere in an issue's prose added a blocker, and so would the
  reason now written after the numbers.

### Upgrade note

- An issue whose only blocker sits mid-sentence ("this waits until it is blocked by #12 …") now
  has none, and so do `1. Blocked by: #N`, `> Blocked by: #N` and a `## Blocked by` heading with
  the numbers on the next line. Comparing both readings over the open issues of six of the
  owner's repositories found only false blockers dropped: prose (`Unblocked by #123`), and a
  phantom #42 from an issue template's comment "e.g. Blocked by #42". The bold
  `**Blocked by:** #N`, which the old reading missed, now counts. Write blockers as their own
  `Blocked by:` line.

### Changed

- `/build`: `Blocked by:` is for a content dependency only and says which output it uses; shared
  files need nothing (with the default `area_exclusive: files`, overlapping `Files:` lines already
  keep issues apart) or `Serialise with:`.
  The sanity check runs `check-plan` before the gate, and the orchestrator's response to the plan
  council names every council point that became a `Blocked by:` and the output it needs.
- The council's plan brief says that overlapping files (in the default files mode) and
  `Serialise with:` already keep issues apart. The task manager's SPLIT and the worker-failed escalation use the same rule.

## [1.31.2] — 2026-11-12

Follow-ups from the review that approved 1.31.1 (#125), and the Wattlas switch to autostart.

### Fixed

- Autostart brings its clone up to date first, whatever the start mode and even while the
  dispatcher unit restarts: a PR that turns `build.start: autostart` on reaches a clone made in
  `session` mode, and a fix for a failing start reaches a clone stuck restarting. When that changed
  `scripts/build.py` (a kit update, a changed build config), it runs again as the new version
  before deciding anything.
- Restart-window runs and starts that do not take share one "the build does not start" count, so
  alternating between them no longer delays the push; it resets only when a dispatcher is found
  running.
- A clone that cannot be updated (another branch, local changes, no fast-forward) while its
  dispatcher unit restarts still counts toward that push. In `session` mode, and for a privileged
  user, such runs only say so and exit 0. The update holds `.build/lock`, so a dispatcher unit
  starting meanwhile exits 1 and is restarted 60 s later instead of running on a half-updated tree. A run with nothing to start
  clears the count.
- Tests for a hold push retried after a failed delivery and for re-reading an unreadable
  `Blocked by` after ten minutes.

### Upgrade note

- A build user's clone of a repository still in `session` mode, made with 1.31.1 or older, never
  fetches, so it does not get 1.31.2 by itself: run `git pull --ff-only` in it once, as the build
  user. From then on it keeps itself up to date.

## [1.31.1] — 2026-11-12

Follow-ups from the review that approved 1.31.0 (#121), and a park found in the Wattlas `audit` build.

### Fixed

- A worker that sets `blocked` without a `[question]` comment is parked with its own last words,
  not with "asked twice; see the `[question]` comments" that do not exist. The `/issue` skill
  requires the `[question]` comment also when a worker stops for something it cannot do here (a
  key, a check). A question from an earlier round, already answered, no longer counts.
- A `Blocked by` that names no issue no longer stops autostart, a dispatcher's boot or a running
  dispatcher: it counts as open, the log says so once, and it is read again after ten minutes.
- Autostart never takes over a milestone with open issues in flight and no dispatcher of its
  clone on them, finished or not, whether or not the clone has state for it (closed issues with a
  stale label do not count). It holds it, starts nothing else in the clone meanwhile, tells the
  owner from the second held run (once on the tracking issue, and with a push address by push until
  one is delivered), and starts it once the owner sets those issues back to `ready`. It refuses to
  run without the dispatcher's template unit (`claude-build@.service`), which is what restarts a
  crashed dispatcher and resumes one after a reboot, and waits while this clone's dispatcher unit
  is restarting; runs in that restart window count toward the "the build does not start" push.
- Wording: a finished milestone resumes when one of its issues could start now (unparked, a new
  follow-up, `ready` added later, its blocker closed), not only when one is unparked; `stop` marks
  finished milestones too.
- The documented autostart unit writes `$$d` (systemd's literal `$`) in `ExecStart`, so the
  shell variable never depends on systemd's own expansion rules.

### Upgrade note

- A build user set up from the 1.31.0 docs (the autostart timer and service only) also needs the
  dispatcher's template unit, `~/.config/systemd/user/claude-build@.service` (claude-config's
  `systemd/claude-build@.service`); autostart refuses to start builds without it.

## [1.31.0] — 2026-11-11

### Added

- `scripts/build.py autostart`: run by the build user's timer in its own clone (only where
  `build.start` is `autostart`), it fast-forwards the integration branch when no build runs and
  starts (or queues) the open milestones of every confirmed build contract page, in order. While
  any open milestone of the clone is stopped it starts nothing, so nothing jumps a stop; a
  finished milestone counts again once an issue in it is unparked; one in flight in another clone
  is left alone; repeated starts that do not stay up send one push. The docs give the timer and
  service units, and how to switch, stop and resume.
- `build.py stop` records the stop on the roadmap's unfinished milestones, so neither a reboot
  nor autostart resumes them, and fails if the dispatcher is still running afterwards. `start`
  resumes them, clearing every stop the owner made in that clone.
- `build.start: session | autostart` (default `session`). With `autostart`, `/build` ends at the
  merge of the confirmed page and the build user starts the build, so no session needs `sudo`.

### Changed

- `build.py start` refuses from a user in `build.privileged_groups` (docker, sudo, adm, lxd,
  wheel) unless `--as-privileged-user` is passed, which `/build` does only when the owner asks. A
  dispatcher running as such a user logs a warning, says so once on the tracking issue, and goes
  on, so a build started that way is not stopped by a kit update. Root, a user who can write the
  Docker socket and a remote `DOCKER_HOST` count as privileged too (a heuristic, not a proof).

## [1.30.1] — 2026-11-11

Follow-ups from the review that approved 1.30.0 (#115).

### Fixed

- The build contract's limits are checked once more right before a merge, from a fresh read of
  the page, so a page the owner narrowed while CI ran or the build was paused is honoured.
- A contract page, or its file name, that is not UTF-8 no longer stops the dispatcher; the page
  counts as unusable and is named in the hold message. The log never fails on odd characters.
- Polish's hour of waiting for an unreadable page starts afresh once every page reads again, and
  polish logs when it falls back to a page's last `never touches`.

### Changed

- The page enforces only its block: the generated paths (`build.contract_generated`) are listed
  under `may change` by the `/build` template instead of being allowed silently.
- The rule for milestone titles is worded as the code applies it.
- New option `build.contract_read_seconds` (default 300): how often the dispatcher rereads the
  build contract pages.

### Upgrade note

- A page confirmed under 1.30.0 no longer lets generated paths (`build.contract_generated`)
  through unless it lists them under `may change`, where they match the page's way (`*` inside
  one folder). PRs writing them park until the owner adds them and confirms the page again.

## [1.30.0] — 2026-11-11

### Added

- **The build contract.** `/build` writes one page per build, `docs/prd/<name>.contract.md`: prose
  on what it delivers per milestone, what it does not, how every change is checked and when it
  stops to ask, plus one `build-contract` block with the milestones it covers and the paths it
  may change and never touches. The block is read exactly (it must print back line for line), and
  `scripts/build.py check-contract` shows what will be enforced. The gate shows the page and that
  output; only the owner's `go` confirms it (`scripts/build.py confirm-contract`, which records a
  fingerprint of the exact text). The dispatcher starts no new work until the confirmed page is
  on the integration branch, holds new work if the page changes afterwards (work in flight
  finishes, a push per reason), and `start` refuses without it. A PR or planned issue outside
  the block's limits parks, checked again on the approved commit before the merge. No build PR may
  change a `*.contract.md` page. Per-issue contracts stay inside the build system. On by default
  (`build.build_contract`). Polish needs no page but is held to the `never touches` of every page;
  milestones already under way need no page.

### Upgrade note

- Exemption is per milestone. A build planned before 1.30 whose later milestones have not
  started yet stops before them until a build contract naming them is confirmed, or until
  `build.build_contract: false` is set for that repository.

## [1.29.3] — 2026-11-11

Follow-ups from the review of 1.29.2.

### Fixed

- A council check held back at a merge retries a failed GitHub read instead of dropping the flag,
  and after five failed tries it tells the owner by push instead of only in the log.
- A council verdict written to disk before a restart is posted on the PR and counted, instead of
  the merge being flagged as without a verdict.
- `/build` reminds the planner that with a contract its `files` list (else `Files:`) is an allowlist: name every new
  fixture or helper (`tests/conftest.py`), or the PR is parked.

## [1.29.2] — 2026-11-11

Found by an end-to-end build in a throwaway repository (three issues, real GitHub, real sessions).

### Fixed

- The PR metadata lint accepts a `## Changelog` heading as well as `## Changelog line`; it sent a PR
  back that had one.
- A risky PR merged while the council is still answering is no longer flagged as merged without a
  verdict; the flag waits for the call to end and fires only if no verdict came. The held-back check
  is saved with the build's state, so a restart or a stop while the council answers still flags it,
  and the build does not finish before it ran. The retro no longer counts such a PR under both
  "with" and "without" a verdict, nor a retried flag twice.
- `/build` names test files one by one in `Files:`: a shared `tests/` made independent issues run
  one after the other.

## [1.29.1] — 2026-11-11

### Fixed

- A session that ends on its own no longer leaves what it started running: a server or browser it
  backgrounded is ended by its marker. The same holds for the demo, the task manager and `verify_main`.
- The branch guard judges a commit inside a subshell against the repository it lands in, and a `cd`
  inside `( … )` no longer carries over to the commands after it.
- The task manager keeps `P3` or `no-contract` on the parts of a split exempt issue, so they are not
  parked for lacking a contract. The retro no longer counts "checkbox" as a Done-when box.

## [1.29.0] — 2026-11-10

### Added

- A per-issue contract the dispatcher enforces: `/build` writes a fenced `contract` block with one
  check per Done-when box, the files the issue may change and what else it requires. An issue
  without one is parked; a PR outside its files or touching protected ones is parked; PR metadata
  is linted and `command` checks run before a reviewer starts; `<check>: not checked` on a required
  check does not merge. `/agree` confirms the checks before any code (`build.agree_before_code`,
  five minutes, one round). The retro reports send-backs on a failed box.

Rollout: issues filed before this release have no contract and get parked. Set `build.contract:
false` until their milestones are done, and list generated files in `build.contract_generated`.

## [1.28.0] — 2026-11-10

### Fixed

- The branch guard refuses a push with a full refspec (`HEAD:refs/heads/main`), a `+` force push,
  a push inside `bash -c`, a subshell or a variable, and `git update-ref` on a protected branch.
- Nothing the dispatcher posts to GitHub can carry a value from `.env`.
- The demo skill uses a private temp folder.

### Changed

- `bin/kit-update` skips a repository whose build is running; `--force` syncs it anyway.

## [1.27.0] — 2026-11-10

### Fixed

- A usage-limit or disk-full pause fires on the CLI's own failure, never on what a session wrote.
  Three sessions in a row that worked and then hit a limit park the issue.
- A timeout, a pause or a task-manager verdict ends the session's whole process group.
- `verify_main`, the task manager and the demo no longer stop the watch on live sessions.

### Changed

- `build.max_reviewers` (2) caps reviewers at once; a verify run counts against `host_sessions`.
- A heartbeat wakes the task manager only for a worker with no tool call since the last look. Each
  digest state is posted once. The retro reports what the task manager cost.

## [1.26.0] — 2026-11-10

### Fixed

- A stopped build exits 0, so systemd no longer restarts the unit every minute until someone
  notices.
- A full disk during `verify_main` pauses the build instead of filing a P0 as if the code were
  broken. A P0 names the commit it tested.
- A merge no dispatcher saw (a restart right after it) is recorded and verified on the next start.
- The task manager finds its PRD from the milestone's slug; 130 of 153 calls had none.
- A failed worker spawn says what failed, in the park comment and the digest, and no longer uses
  up a worker attempt.

## [1.25.0] — 2026-11-10

### Changed

- The dispatcher asks the council about a risky PR, in the background, when the PR is ready;
  `council.timeout_min` is now 25, since real answers take 14 to 20 minutes. The reviewer reads
  the verdict if it is there and does not wait. A merge without one still goes through but
  pushes to the owner. A `BLOCK` before the merge starts another review; after the merge it
  files an issue and pushes. A very large diff is cut to the risky files. An approval only
  overrules a `BLOCK` if it is newer and says `council: BLOCK`.

## [1.24.0] — 2026-11-10

### Changed

- Sessions no longer inherit the dispatcher's environment or the repository's whole `.env`. They
  see `build.session_env` plus the variables their issue names with `Needs: env:…`. A
  fine-grained token in `~/.config/claude-build/session_token[-<repo>]` reaches them as
  `GH_TOKEN`. Before rolling this out, make sure every variable a repository's tests read is on
  a `Needs:` line, or in `build.session_env` if the dispatcher's own environment has it. With a
  session token, the retro's proposals for the kit are filed by the dispatcher.

## [1.23.0] — 2026-11-10

### Changed

- The dispatcher merges, not the reviewer. `/review` ends with `**Approved.**` on the PR's head;
  the dispatcher waits for that commit's checks and merges exactly it (`sha=` pinned, as
  `bin/merge-pr` does for the kit). A head that moved after the approval gets another review; a
  red check sends the PR back; checks that never finish park it (`build.merge_wait_min`).
  `build.required_checks` names the jobs that must pass, and a skipped one does not count. An
  approval survives a restart. A PR a session merged by itself is flagged on the tracking issue.

Rollout: stop or restart a running dispatcher when syncing this release. A 1.22 dispatcher reads
a new `/review` that ends at the approval as a reviewer that did not finish. Set
`build.required_checks` first in any repository with a test job: with `[]` a skipped test job, or
a commit with no checks at all, still merges.

## [1.22.1] — 2026-11-10

### Fixed

- The reviewer's screenshots and the demo keep uv's own folders when they redirect
  `XDG_DATA_HOME` for the app (`UV_PYTHON_INSTALL_DIR`, `UV_TOOL_DIR`), so an app started with
  `uv run …` (todo) still finds the Python uv installed instead of failing, which turned every
  UI review into `design: not checked`.

## [1.22.0] — 2026-11-10

### Added

- How it looks (`build.design`, on by default; impeccable ≥ 4). `/build` settles the brief with
  the owner before `go` when the build touches UI (`build.ui_paths`): `/impeccable teach`
  writes `PRODUCT.md`, `/impeccable document` writes `DESIGN.md` once screens exist; the gate
  shows a `Design` line. Workers follow the brief. The reviewer runs `/impeccable audit` on the
  changed UI code and, on its own free port (parallel reviewers never see each other's app),
  screenshots the changed screens at 1280 and 390 px for `/impeccable critique`: broken layout,
  contrast below WCAG AA, keyboard traps and an obvious contradiction of the brief block;
  generic design is a `polish` follow-up. The demo adds a short look verdict.
- The reviewer's screenshots and the demo never run on the owner's data: the app gets
  throwaway XDG data/config/state folders and the repository's own data setting (e.g.
  `TODO_DB`) under a temporary folder; when that cannot be done they skip with
  `design: not checked (data)`, so a PR's migration never touches a database the integration
  branch still uses. (The demo had this gap since 1.19.)
- How it reads (`build.humanize`, on by default; the claude.ai account's Anthropic Directory
  `humanizer:humanizer`, synced to every signed-in terminal). Workers rewrite the user-facing
  text they changed; the reviewer lists tells without rewriting (in prominent UI text, the
  README's first screen or an untrue claim they block, the rest is polish); the demo comment
  and `/ship`'s release notes get a rewrite pass.
- The dispatcher warns once at start when impeccable or the humanizer is missing on the build
  machine (personal, account-synced and plugin skills all count), and reviewers write
  `design: not checked` / `copy: not checked` instead of guessing. `build.ui_paths` must be a list.

## [1.21.2] — 2026-11-10

### Changed

- `docs/build-system.md`: the roles diagram shows the system as it is now — the demo session at
  the end of a milestone, the retro, pushes to the owner, the host budget, the Needs gate and
  `bin/kit-update` with the self-updating dispatcher. The council is described by what its
  members should be (other vendors, an odd number) instead of a fixed count.

## [1.21.1] — 2026-11-10

### Fixed

- `sync.py` marks every rendered script with a `#!` line as executable, not only `.sh` files,
  so `scripts/build.py status` and `scripts/council.py …` run as documented instead of failing
  with "Permission denied". A repository synced by an older kit gets the missing bit on the next
  sync (`--check` reports it). The kit's own `build.py` and `council.py` templates are executable too.

## [1.21.0] — 2026-11-10

### Changed

- The kit's CI runs the tests in parallel (`pytest -n 4`, with `pytest-xdist`): about 2 minutes
  instead of 9–10 on the self-hosted runner, where every PR's runs queue behind each other.
- `bin/merge-pr` merges only the exact commit the independent review read: the review comment
  carries `Reviewed head: <sha>`, and that commit must be the PR's head. The timestamp
  comparison is gone, so a commit made before the review but pushed after it no longer passes.
  Its test now serves raw GitHub JSON through the real `jq`, so the guard's filters are tested.
- The tests are parallel-safe: the `__pycache__` test runs a copy of the kit instead of writing
  into the real `templates/`, and the tests that walk `templates/` skip `__pycache__` as `sync.py` does.

## [1.20.0] — 2026-11-10

### Added

- One command updates every repository (#64): `bin/kit-update` pulls the kit, then for every
  repository under ~/repos with a `.ship-kit.yml` pulls, syncs, commits and pushes — and skips,
  with the reason, any repository with uncommitted changes or not on its integration branch.
  A running dispatcher re-executes itself when `scripts/build.py` changed on disk, at a moment
  when no session is live, so builds pick up a kit update without a restart.
- The kit's own changes get the checks it enforces elsewhere (#67): `CLAUDE.md` for the kit,
  an independent review comment per PR, and `bin/merge-pr`, which refuses to merge while checks
  are queued, running or red, or without the independent review. CI runs once per PR (push
  only on `main`) instead of twice.

### Safety

- The dispatcher re-executes only for a committed change on its integration branch, and hands
  its `.build/lock` across the exec, so no second dispatcher can start in between.
- `bin/kit-update` reports every failed git step, drops a sync commit it could not push, ignores
  only `.build/` itself, and leaves repositories with `build.allow_main_deploy` to be synced by hand.
- `bin/merge-pr` requires the latest independent review to approve and to be newer than the head
  commit, and accepts only success, skipped and neutral check conclusions.
- A dependent issue starts only after the dispatcher has checked the integration branch after
  its blocker's merge: GitHub shows the blocker closed while its reviewer is still finishing, and
  a worker started in that gap could build on a red main (seen as a flaky test on a slow runner).

## [1.19.0] — 2026-11-10

### Added

- What the build needs from the owner is settled at the gate (#63). `/build` checks every
  external source's access and reuse terms during planning and lists secrets, accounts and
  permissions under `Needs` in the gate. Issues carry a `Needs: env:NAME, secret:NAME` line;
  the dispatcher checks it before a worker starts and asks the owner (park + push) without
  using an attempt.
- A finished milestone is reviewable in five minutes (#65). When a milestone completes and
  `try_it` is set, a `/demo` session starts the app, screenshots each Done-when outcome
  (desktop, plus one at phone width), pushes them to the `build-demo` branch and posts them on
  the tracking issue; the end notice and its push link to it. `build.demo: false` turns it off.

## [1.18.0] — 2026-11-10

### Added

- One usage budget per machine (#61): `build.host_sessions` (4) caps worker and reviewer
  sessions across every build on the host; new workers wait while other repositories' builds
  fill it, reviewers never do. `build.reviewer_model_p3` (Sonnet) reviews P3 issues and the
  `polish` milestone.
- The owner hears about parks and pauses at once (#62): a push on every park (with the reason
  and the unpark command) and on usage-limit pauses, not only at the end. The notify URL can be
  set once per machine in `~/.config/claude-build/notify_url`; `build.py notify-test` sends a
  test push.
- Council coverage (#66): every council call is recorded and shown in the retro; a merged PR
  on a risky path without a `**Council:**` verdict is flagged on the tracking issue; the
  reviewer states `council: asked|not risky|not reached` in its approval; `council.py` points
  out a Claude model among the members.

## [1.17.0] — 2026-11-10

### Added

- Lessons learned after every milestone. The dispatcher records what happens
  (`.build/events-<milestone>.jsonl`) and, when a milestone ends, posts `### Retro` on the
  tracking issue: time per issue split into worker, reviewer and waiting, first-review merge
  rate, every send-back with its first finding, parks by cause, pauses, task-manager
  decisions, slowest issues. The task manager adds at most five lessons with one concrete
  proposal each and files them as `retro` issues — in the repository, or in `retro.kit_repo`
  for the build system, commenting on an existing issue when the lesson repeats.
  `scripts/build.py retro [<milestone>]` prints the numbers.

## [1.16.1] — 2026-11-10

### Fixed

- The council tests failed on a runner whose system Python is not 3.12: they start council.py
  with only `PATH` set, which drops the `LD_LIBRARY_PATH` setup-python relies on, so the child
  exited 127 (#58). Seen when CI moved from WSL (Ubuntu 24.04) to the homeserver (26.04). The
  stripped environment now keeps `LD_LIBRARY_PATH`.

## [1.16.0] — 2026-11-10

### Fixed

- A full disk parked issues one after another: every command failed, the session often exited
  0, and each worker used up an attempt (sekond/wattlas: five issues parked in an hour when
  the homeserver's /tmp RAM disk filled). A disk-full error in a session (`EDQUOT`, `ENOSPC`,
  "No space left on device") now pauses the build instead: no attempt is counted, the issue
  goes back to `ready`, the owner is told once with what to free, and the build checks again
  every `disk_pause_minutes` (15). Before dispatching, the dispatcher also checks that the
  repository and the temp folders have `min_free_mb` (500) free.

## [1.15.0] — 2026-11-10

### Changed

- More work in parallel without merge conflicts. `build.area_exclusive: files` (the new
  default) runs issues side by side unless their `Files:` lines overlap (same file, a path in
  the other's directory, or a matching glob); an issue without a `Files:` line falls back to
  one-per-area. `true` keeps one issue per area; `false` turns the check off.
- `/build` writes a `Files:` line for every issue, keeps chains short, and makes splitting a
  central file the first issue when many slices would touch it.

## [1.14.1] — 2026-11-10

### Fixed

- Nearly every PR went back to its worker once only because it had no milestone
  (sekond/todo v2: 16 of 18 first review rounds; `gh pr edit --milestone` fails in these
  sessions, so workers could not fix it either). The dispatcher now sets the PR's milestone
  through the REST API before the reviewer starts, and the reviewer treats a missing milestone
  as metadata it fixes itself, never as a send-back.
- The `Build: <milestone>` tracking issue was created inside its milestone, so the
  milestones page showed one open issue too many (0 of 6 for five issues) until the very end.
  It is created outside the milestone now; one an older kit made is still found and reused.

## [1.14.0] — 2026-11-09

### Changed

- Review follow-ups no longer grow the running milestone (sekond/todo v2: 7 issues became
  22). With `build.followups: polish` (the default) the reviewer files them in a `polish`
  milestone, which the dispatcher builds after the roadmap; a PR in `polish` files nothing
  new. `same` keeps the old behaviour.
- The reviewer files one follow-up issue per area per review, with the points as a list,
  instead of one issue per point: one worker session, one PR, one review for all of them.
- `build.review_tests: affected` (the default): when the PR's checks ran the suite green, the
  reviewer runs only the tests of the touched modules and the Done-when tests, not the whole
  suite a fourth time (worker, CI, reviewer, `verify_main`). `full` keeps the old behaviour.
- `/build` checks parallelism at planning: an area holding more than half a milestone's issues
  is split by the files they touch, or the gate says why the work stays serial.

## [1.13.1] — 2026-11-09

### Fixed

- The deploy guard skipped every workflow with a `paths:` filter, so `paths: [site/**]`
  (sekond/wattlas) passed although it deploys nearly every merge. Only a filter on the version
  file alone gates a deploy now. Deploy workflows started by `schedule`, `workflow_run` or
  `repository_dispatch` count too: they publish the head of main at an unpredictable time.
  A workflow that deploys the latest release tag says so with a
  `# ship-kit: deploys the released tag` comment and is not counted.
- The dispatcher's service name lowercased the repository folder (`claude-build@wattlas`), so
  the template unit looked for `~/repos/wattlas` and `~/repos/Wattlas` needed a symlink. The
  folder's case is kept now; `start` and `stop` also stop a dispatcher still running under the
  old lowercase name. The symlink can go after the next `start`.

## [1.13.0] — 2026-11-09

### Added

- `/build` takes any development request, not only new apps. It maps the existing code the
  request touches before asking anything, sizes the build itself (small: one milestone with
  one or two issues; feature: `name 1, name 2 …`; big: `vN`) and says why in the gate. Change
  PRDs add Current behaviour, Change, Must not break and Data; issues get a `Files:` line.
- `scripts/build.py start` while a dispatcher runs queues the new milestones after the running
  ones instead of restarting it; the dispatcher re-reads its roadmap after every milestone.
  `--restart` keeps the old behaviour.

## [1.12.0] — 2026-11-09

### Added

- `scripts/build.py watch`: the whole build in one terminal — dispatcher events, each
  worker's prose and shell commands as they happen (one colour per session), reviewer and
  task-manager output when they finish. New sessions appear as they start; Ctrl+C ends the
  watch, not the build. The dispatcher also copies its log lines to `.build/logs/dispatcher.log`.

## [1.11.1] — 2026-11-09

### Fixed

- A worker that committed and then died before pushing (a usage limit, a timeout) lost its
  commits: the retry ran `git branch -D` on its branch. The next attempt now continues from
  unpushed local commits, and changes left uncommitted are saved as a `wip:` commit before
  the worktree is removed. (The overnight double dispatcher on sekond/todo predates the
  single-instance lock of 1.6.x, #41.)

## [1.11.0] — 2026-11-09

### Added

- The LLM council in the build. `scripts/council.py` asks a self-hosted karpathy/llm-council
  (`LLM_COUNCIL_URL`) and reports verdict, synthesis, ranking and dissent.
  `build.council.spec`: `/build` has the council review PRD, roadmap and issues before the
  owner's `go`, fixes what is right and records its answers in `docs/prd/<name>.council.md`.
  `build.council.risky_merge`: `/review` asks the council once per PR that touches
  `build.council.risky_paths` (or carries the label `risky`); verified `BLOCK` points send it
  back. Both off by default.

## [1.10.0] — 2026-11-09

### Added

- Delivery per milestone: `build.try_it` says how the owner runs the result. `/build`
  writes a **Try it** line for every milestone into `ROADMAP.md` and folds milestones that
  cannot be tried into the next; the end notice reads
  `🏁 v1 complete: … Try it: <command>. Release it: /ship.`

## [1.9.0] — 2026-11-09

### Added

- A milestone that ends posts a notifying closing comment on its tracking issue:
  `🏁 v1 complete: 30 merged, 0 parked. Next: …`, or `⏸ v1 ended: … parked` when
  something needs the owner. Before, the end was only visible by looking.
- `build.notify_url`: optional POST target (an ntfy.sh topic) that gets the same line as a
  phone push when a milestone ends.

## [1.8.0] — 2026-11-09

### Changed

- The roadmap lives in `ROADMAP.md` at the repository root instead of a `## Roadmap`
  section in the PRD, so it is one tap away on GitHub. `/build` creates it, adds new
  milestones on later builds and marks closed ones ✓; the milestones page stays the live
  progress (#45).

## [1.7.1] — 2026-11-09

### Fixed

- "You've hit your 5-hour limit · resets 10:50am" was not recognised as a usage limit, so a
  worker failure and a task manager without quota parked an issue instead of pausing the
  build (sekond/todo #36). The pattern now covers the 5-hour and weekly wording; a task
  manager that hits the limit returns no decision, the issue goes back to the queue, and
  the build pauses until the reset (#44).

## [1.7.0] — 2026-11-09

### Added

- Roadmaps: `/build` cuts the spec into several milestones — usable phases, each with a goal
  and a "done when" in its GitHub description — files the issues into them (`Blocked by`
  may cross milestones), writes a `## Roadmap` section into the PRD and shows the roadmap at
  the single `go`. `scripts/build.py start <m1> <m2> …` builds them in order; a parked issue
  does not hold up the next milestone, only what depends on it waits. A milestone whose
  issues are all merged is closed together with its tracking issue, so the repository's
  milestones page is the roadmap and its progress. The board shows the roadmap line. The
  build name is optional; the orchestrator picks the next `vN` (#42).

### Changed

- Build state is kept per milestone (`.build/state-<milestone>.json`); a pre-1.7
  `.build/state.json` is read for its milestone (#42).

## [1.6.4] — 2026-11-09

### Fixed

- Exactly one dispatcher per repository: `start` and `stop` act on both unit names (the
  transient `claude-build-<repo>` of pre-1.6 starts and the permanent `claude-build@<repo>`),
  and `run` takes an exclusive lock on `.build/lock` and refuses to start beside another.
  Two dispatchers had shared one repo's worktrees and torn each other down (sekond/todo,
  2026-11-09; the task manager noticed and reported it) (#39).

## [1.6.3] — 2026-11-09

### Fixed

- The dispatcher exited when a worktree directory was missing right after `git worktree add`
  (sekond/todo, 2026-11-09). `worktree()` now verifies the directory, prunes and retries once,
  and raises a clear error; every per-issue step (spawn, finishing a worker or reviewer,
  updating the board) is wrapped so an exception retries that issue once and then parks it
  with the traceback — the build goes on (#39).

## [1.6.2] — 2026-11-09

### Changed

- `/status` opens with the autonomous build when one exists: `scripts/build.py status` now
  prints the status board itself (not only its link), so the repo's session shows the same
  state as the tracking issue on request (#36).
- The board lists the sessions behind a build with their `claude --resume <id>` commands: each
  worker's (live or last), and the task manager's, which can be reopened to ask it why it
  decided something. Each worker's readable log names its session on the first line (#36).

## [1.6.1] — 2026-11-09

### Added

- Progress while a build runs: a status board on the `Build: <slug>` tracking issue — one
  comment the dispatcher edits in place (no notifications), with every issue's state, the live
  workers' elapsed time and last action, and the task manager's decisions — plus short
  notifying comments on merges and parks (`build.progress_notify: merges | parks | none`).
  `scripts/build.py status` prints the board's link (#36).

## [1.6.0] — 2026-11-09

### Added

- The task manager: `/task-manager`, one resumable Claude session per build that the
  dispatcher wakes on events and that is idle otherwise. It answers a worker's `[question]`
  from the PRD and its own earlier decisions, redirects a stuck worker, retries with
  guidance, lets a PR merge with the remaining findings filed as follow-up issues, splits
  an issue, decides whether a red integration branch stops the build, and writes the
  digest. Only a `PARK` reaches the owner, with a written reason. `task_manager: false`
  restores the parking behaviour of 1.5 (#34).
- Live watch: workers stream their tool calls; the dispatcher computes signals (repeated
  commands, failing tests, silence, turn budget, overlapping edits, slowness, no commit)
  from `build.watch` thresholds and wakes the task manager early; an optional heartbeat
  shows it all live workers every `heartbeat_min` (#34).
- Progress-aware review rounds: `/review` states `Findings: N new, M carried over`; rounds
  that converge continue past `review_rounds` up to `review_rounds_max`; stagnating rounds
  go to the task manager (#34).
- `/review` separates blocking from non-blocking findings; non-blocking ones become `ready`
  issues in the milestone instead of another round (#34).
- `docs/build-system.md`: roles, flow and signals as diagrams (#34).
- `scripts/build.py start` uses claude-config's permanent `claude-build@<repo>.service` when it
  is installed (restart on failure, survives reboots) and falls back to `systemd-run`; a
  finished build exits at once on a boot-time start unless an issue has been unparked (#34).

### Fixed

- A red integration branch no longer files a P0 per merge: one open P0 at a time, and a P0
  fix that leaves the branch red stops the build (#34).

## [1.5.3] — 2026-11-08

### Fixed

- `/review` demanded a rebase onto the integration branch; a pushed branch can only be rebased
  with a force push, which the branch guard refuses, so worker and reviewer deadlocked on a
  PR whose code had passed every check (sekond/todo#14, three rounds, parked). The reviewer now
  merges the integration branch locally to test the combined result and squash-merges through
  GitHub; a conflict is the only branch-state finding. `/issue --orchestrated` says the same:
  merge, never rebase (#30).
- A worker's `[question]` (label `blocked`) was ignored when a ready PR from an earlier round
  existed: the PR went to another reviewer instead. The question now takes precedence (#30).

## [1.5.2] — 2026-11-08

### Fixed

- An issue unparked by the owner (label `blocked` removed, `ready` added) was still skipped: the
  dispatcher kept its own `parked` entry in `.build/state.json` and never cleared it, so a
  restarted build posted "nothing dispatchable" and exited (sekond/todo, 2026-11-08 21:25). A
  `ready` issue now leaves the parked list and gets fresh attempts (#28).

## [1.5.1] — 2026-11-08

### Fixed

- The reviewer's verdict was invisible on the owner's own PRs: GitHub refuses
  `gh pr review --request-changes` and `--approve` from the PR author's account, so `/review`
  fell back to a comment review and `build.py`, reading `reviewDecision`, saw no verdict and
  parked the issue after two reviewers (first real build, sekond/todo#14). `/review` now posts
  a comment review whose first line is `**Changes requested.**` or `**Approved.**`, and the
  dispatcher reads the latest review on the PR head for that line (#26).
- Worktrees were untrusted workspaces, so a headless session ignored the repository's
  `.claude/settings.json` — allow rules and the branch-guard hook included. `build.py` marks the
  repository root and every worktree trusted in `~/.claude.json` before spawning (#26).
- An issue unparked after a send-back got a worker that knew nothing of the PR; the worker now
  receives the PR number and its findings in the prompt (#26).

## [1.5.0] — 2026-11-08

### Added

- The autonomous build: `/build` (orchestrator — PRD, milestone, dependency-ordered issues,
  one `go`), `scripts/build.py` (the dispatcher — workers in worktrees, area-exclusive,
  retry-once-then-park, reviewer per PR, usage-limit pause, red-main stop, digest on the
  tracking issue) and `/review` (the only role that merges). Configured by the `build:`
  block of `.ship-kit.yml`; `tests/test_build.py` runs every scenario against a fake `gh`
  and a fake `claude` (#24).
- `/issue --orchestrated`: no human plan gate, no merge, `[question]` comments instead of
  questions; set by the dispatcher (#24).
- `docs/agents/issue-tracker.md`, `docs/agents/domain.md` and an `## Agent skills` block in
  `CLAUDE.md` (a kit-owned block, the repository's own text untouched): the per-repository
  configuration mattpocock-skills reads, rendered from `.ship-kit.yml` so
  `/setup-matt-pocock-skills` never has to be run by hand. Pocock's triage vocabulary is not
  adopted; ship-kit's `/triage` and labels stay (#24).
- `sync.py` notes a missing `DESIGN.md` (run `/teach-impeccable` once) without counting it as
  drift (#24).
- Label `in-review`; allow rules for `git worktree`, `git rebase`, `gh pr review`,
  `gh pr ready`, `gh issue comment` and the dispatcher (#24).

## [1.4.0] — 2026-10-30

### Added

- `runner/`: registers the owner's PC as a self-hosted runner for any sekond repository in one
  command, with a Linux user per area (`ghrunner` for work, `ghrunner-private` for private) so
  the two never share checkouts or caches, and rootless Docker on request (#15).

### Changed

- The `/issue`, `/ship`, `/status` and `/triage` templates moved from
  `.claude/commands/<name>.md` to the skills format, `.claude/skills/<name>/SKILL.md`. Names and
  content are unchanged. `sync.py` deletes the old command files from a repository, and
  `--check` reports any that are left, so a skill and its old command never coexist (#21).
- The kit's own Tests job takes its runner from the `RUNNER` variable, like the templates; it
  was refused with every other job while it hard-coded `ubuntu-latest` (#15).

### Fixed

- `sync.py` skips `__pycache__` under `templates/`. A plain `pytest` run from the kit root left
  bytecode in `templates/scripts/`, and the next sync crashed trying to render it (#21).
- `release.yml` writes the release notes under `$RUNNER_TEMP`, not `/tmp`. The runner users on one
  host share `/tmp`, and a notes file left by one user blocked the other's release (#19).
- `runner/setup-runner.sh` installs Node 24.22.1 into `/usr/local`, checksum-verified, so
  actions that call `npx` (the Firebase hosting deploy) run on the PC. It checks the version on
  every run, so runners set up before this change get it on their next run (#17).

## [1.3.0] — 2026-10-20

### Added

- Every job in `release.yml` and `issue-link.yml` takes its runner from the repository's
  Actions variable `RUNNER`, falling back to `ubuntu-latest`. A repository whose hosted
  minutes run out sets `RUNNER` to a self-hosted label and keeps its generated files as
  rendered; one that never sets it is unchanged (#13).

## [1.2.3] — 2026-10-17

### Fixed

- The milestone job files and closes issues on a repository that integrates on a
  non-default branch. GitHub links `Closes #N` only for PRs into the default branch, so
  StockScore's v1.17.16 and v1.17.17 milestones were empty and their issues stayed open.
  The job now reads each PR's body over REST, files every issue it closes and closes it
  as completed (#11).

## [1.2.2] — 2026-10-16

### Fixed

- The Release workflow's deploy check fails when a `deploy_workflow` is not active. A
  disabled workflow publishes nothing, but its last run still sat behind the tag and
  passed the check; StockScore v1.17.16 reported a deploy that never happened (#9).

## [1.2.1] — 2026-10-16

### Fixed

- `/ship` never opens a promotion PR with a protected branch as its head. On a repository
  that deletes head branches on merge, `--head develop` and `--head staging` deleted both
  branches when StockScore v1.17.16 was promoted. Each hop, and the back-sync, now goes
  through a throwaway `promote-X.Y.Z-<base>` branch, which `issue-link.yml` exempts (#7).

## [1.2.0] — 2026-10-16

### Added

- Repositories that integrate on a branch other than `main` (StockScore: develop →
  staging → main). `integration_branch` points `/issue` and the release PR at it; `/ship`
  then promotes hop by hop through `staging_branch`, each hop merged on the owner's word
  after its checks are green, runs `staging_check` after the staging merge, and back-syncs
  `main` by PR. The branch guard protects every branch on the path, `issue-link.yml`
  exempts promotion PRs, and the tag job tags the promotion merge on `main`'s
  first-parent line (#5).
- `deploy_workflow` takes a list: the deploy job confirms each workflow, so two
  path-filtered deploys (backend and frontend) are both checked (#5).
- `version_file` ending in `.json` has its `version` key set, the `frontend/package.json`
  mirror (#5).
- `notes_heading`, for a notes file that prepends `# Project vX.Y.Z Release Notes`
  sections instead of keeping `[Unreleased]` (#5).
- `issue_preflight` and `issue_rules`: repository-specific steps and rules in `/issue` (#5).

Every new key defaults to off: Wattlas and sekond render unchanged.

## [1.1.0] — 2026-10-16

### Added

- `firebase_project` in `.ship-kit.yml`: the Release workflow deploys the tagged commit to
  that Firebase project's live channel, and warns and skips while
  `FIREBASE_SERVICE_ACCOUNT` is not set. `deploy_workflow` keeps the confirm mode (#3).
- The smoke command runs with `$VERSION` set to the released version (#3).
- Per-repo switches for text that differed between repositories: `verify_command`,
  `draft_prs`, `readme_sweep`, `version_file` (the mirrored version file and its drift
  check), and the area list in the issue templates and `/triage`, taken from
  `area_labels`. Templates take `@@IF key@@ … @@ELSE@@ … @@ENDIF@@` blocks (#3).

### Changed

- Workflow values are rendered as JSON strings, so a command with quotes or `$` stays
  intact; the kit's tests read the rendered workflow (#3).

## [1.0.1] — 2026-10-16

### Fixed

- The tag job tags main's head when GitHub refuses the release merge because a workflow
  file changed after it, provided `VERSION` there still holds the version, and says so in
  the run log (Wattlas #754).

## [1.0.0] — 2026-10-16

### Added

- The kit moves to its own repository, `sekond/ship-kit`, after `sekond/sbrain-workspace`
  was retired. `sync.py` renders the templates into a repository from its `.ship-kit.yml`
  and checks one for drift with `--check`.
- The Release workflow tags the release itself. It runs when the release merge changes
  `VERSION` on `main`, creates and pushes `vX.Y.Z` on that commit, then publishes the GitHub
  Release, confirms the deploy, smoke-checks production and files the closed issues under a
  closed `vX.Y.Z` milestone. `/ship` pushes no tag, so a release cut from a Claude Code
  session on the web needs no step from the owner after "go" (Wattlas #749).
