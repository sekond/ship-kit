# The autonomous build

Claude Code remains the default. The opt-in [routed controller](routed-controller.md)
uses the [provider contract](build-contract.md) and requires a separate owner policy.

## How a build runs now

Since 1.56.0 the serial loop (`scripts/build_serial.py`, section "The serial loop" below) builds under
the owner's own account. `/build <request or issue numbers>` chooses the lane itself, by risk and size
(#402), and says it in one line with the reason before anything starts: `Lane: <lane>, because <reason>`.

| Lane | When | What runs |
|---|---|---|
| Direct | one to three `ready` issues, each with a `Files:` line, nothing sensitive, no decision left open, no `Needs:` line, no workflow file | worker, checks, review by the other provider, merge |
| Planned | more than three issues, or one of the limits above | PRD, issues, preflight, advisor, the owner's `go`, then the loop |
| Sensitive | any issue touches what is sensitive here (below) | planned, plus the council |

- **One function decides** ([build_risk.py](../templates/scripts/build_risk.py), `lane`). Size is the number
  of issues. Risk is each issue's `Files:` lines against `build.sensitive_paths` and a label that names
  one of the two subjects, by the one call the plan's council screen makes too (`touched`), so an issue is
  sensitive for the lane exactly where it is for the plan's gate (the gate also asks for the council for
  more than eight issues, on the advisor's word and, without a list, for the PRD's wording). Sensitive is judged first, over
  all the issues, so one sensitive issue decides for the request. `/build` gets the line from
  `python3 -B scripts/standalone_review.py lane <numbers>`.
- **The owner's word raises the lane** (`--asked planned`, `--asked sensitive`) and lowers none: not a
  sensitive change, and not a planned one to a direct run. For named issues whose lane is planned, `/build`
  says the reason, starts nothing, edits no issue and, unless the owner asked for a plan, asks whether to
  plan a milestone; an issue that is
  planned for a missing `Files:` line becomes direct when the owner adds the line. A request that is
  planned from the start gets `Lane: planned` at once; after its issues exist the command runs with
  `--asked planned` (`--asked sensitive` when the owner asked for the council), so that three small issues
  of a plan are never announced as a direct run and only `sensitive` can still change the lane. Issues
  named by number whose lane is `planned` start nothing: with the owner's word for a plan the session
  goes on with step 1, without it the session asks. A workflow or action
  file counts however the issue names it: the file, its folder (`.github/`) or a glob that can match a
  file below `.github/workflows/` or `.github/actions/`, whatever its ending (#429). So `**/*.sh` and
  `*.py` are no direct run either, and the lane line then says "names files by a pattern that can match a
  workflow file". A word with a `*` at both ends is such a glob when it stands in backticks
  (`` `*deploy*` ``); without them GitHub shows it in italics, and it is read as the emphasised word.
  Brackets are part of a name, so `.github/workflow[s]/a.yml` is not held. The loop's own check before
  the push refuses the file itself: a direct run pushes no workflow or action file at all.
- **A small request in words** is filed as one `ready` issue and started on the same message when its lane
  is direct: the request is the `go`, and the lane line names the issue.
- **The loop enforces the sensitive lane twice.** A direct run does not start when one of the named issues
  is sensitive, also when the owner names its number (exit 5, nothing changed; a named issue that is
  already closed is not judged). Where the repository keeps no list the wording of the whole issue decides
  there, an input's name on a `Needs:` line included (`API_TOKEN`). And a branch is not pushed
  when it changes a path on `build.sensitive_paths` while its issue's title and text name nothing sensitive, in a direct
  run and in a planned one: the session is told why with its refused push, and the issue blocks. That
  second check runs only where the repository keeps the list; without one a file's name is no reliable
  sign, and the reviewer judges the change. It runs with each push: a branch that was pushed before
  (an open pull request a restart only reviews and merges) is not judged again.
- **A repository without the list is judged by words**, and that is heavier than it reads: an issue that
  says "price", "session", "token" or "role" anywhere is sensitive, so a direct run on it does not start.
  A repository gets its direct runs with `build.sensitive_paths` set, `[]` where nothing is sensitive.
- **`/issue`** stays the entry for one change by hand, with a separate reviewer before merge. Its screen,
  its route and its check of the changed files before the merge judge by the same call as the lane
  (`judged`); its own limits stay: one or two issues, a test job among the required checks, and no
  `Files:` line needed, because the owner names the area.

**What is sensitive (#399).** Authentication and secrets, money and payments, by the owner's decision of
2026-12-26. A repository lists where those live in `build.sensitive_paths` (`[]` when it has none): a
change to a listed path is sensitive whatever its wording, and a change elsewhere is not, whatever its
wording. Sensitive work goes through `/build` and the council.

- **An entry** is read like a line of `.gitignore`. A name without a slash (`.env*`, `Dockerfile`, `auth/`)
  is meant in every folder; an entry with a slash (`src/auth/`, `/Dockerfile`, `/.env*`) starts at the
  repository's root. It covers the file or folder it names and everything below. `*` is any text, also
  across folders, `**/` is any folders or none, `?` is one character, and braces are written out
  (`src/{auth,pay}/`). Brackets are part of the name (`app/[id]/`). Not supported: `!`, braces inside
  braces, `..`, a backslash; `sync.py` refuses those and an empty name, because such an entry matches nothing.
- **The paths judged.** For `/issue`: the issue's `Files:` lines and the `--area` at entry, then at merge
  the files the pull request changed, by name. For a plan: each issue's `Files:` lines, so a plan's answer
  is as good as those lines. Only a line that carries its paths behind `Files:` is read, as in the preflight.
- **How a name is read.** Quotes, bold, brackets around the whole name, a markdown link, a line number
  (`a.py:12`, `a.py#L10`) and a note in brackets behind it are set aside (a path, a glob and braces inside
  the note are still compared); a name with `+` or `-` in front or `-` behind is compared as it stands and
  without the sign (`+page.server.ts` is a name, `+src/a.ts` a line of a diff); braces are written out
  (`lib/{de,fr}.json`); `src/styles/*` and `public/img/**` are the folder. A word that can be a path is
  compared with the list, also a bare `Dockerfile` or `functions`. A name without any folder (`mw.ts`) may
  be a file somewhere below, so it also counts when an entry with a folder ends in that name (`/src/mw.ts`,
  `src/*.ts`); a root file such as `README.md` stays clear unless a listed file has its name, and `./mw.ts`
  says the root (`/mw.ts` does not: a slash in front is set aside). The same holds for a folder: `lib/` is
  held with the entry `src/lib/`. A name with a folder `..`, `...` or `@` in it (`../src/mw.ts`,
  `.../mw.ts`, `@/src/mw.ts`, `lib/../src/mw.ts`) does not say where the file lies: it is compared by what
  follows that folder, and the wording is read as well.
- **What is not compared** on a `Files:` line. A name with a blank in it (`docs/my file.md`) and more than
  the rest of `.../a/b.ts` (the folders in between are not guessed): both leave the naming unclear, so the
  wording is read. A name without a folder against a folder entry (`fees.py` with the entry `payments/`),
  and in a note whatever does not read as a path, a glob or braces: its plain lowercase words (`(new)`,
  `(see below)`) and a name with a blank (`(docs/my file.md)`, read as two words). These stay clear, and
  nothing is read for them. Nor is a name that starts in a folder above the repository's own told from one
  inside it (`repo/src/mw.ts`). The `/issue` merge compares the files that really changed and catches all of these; a
  plan has no later check, so its `Files:` lines name files from the root.
- **A folder** is sensitive when it is on the list itself (`lib/webhooks/` with the entry `**/webhooks/**`)
  or, named with its slash, when a listed path lies below it (`src/` with the entry `src/auth/`). Whether
  an entry with a `*`, or one meant in every folder, lies below it cannot be told from the name: the
  wording is judged then. Write `/.env*` where the file is only at the root, and name files in an issue
  where you can.
- **A glob** in an issue (`src/mid*.ts`) is sensitive when its folder is on the list, when a listed path
  begins as it does, or when it equals an entry or names a file an entry covers (`functions/*.ts` with the
  entry `*.ts`; its `*` may stand for nothing, so `.env*` meets `/.env`). Where it begins with a `*`, or
  meets a `*` in an entry, that cannot always be told: the
  wording is judged then. At merge a file's real name is compared as it is, also with a `*` or `?` in it.
- **When the wording counts as well.** Clearly a path is a file with its extension or a folder with its
  slash. Where neither the issue nor the area names a path, where a `Files:` line or the area holds anything
  else (`src/auth`, `Dockerfile`, prose, a URL, a glob such as `site/*.html`), or where a folder cannot be
  told (above), the text is searched for the two areas too. With a clear area and no `Files:` line, `/issue`
  goes by the area: the merge judges the files that really changed.
- **Without the key** a repository is judged by wording: the issue text, a plan's title and PRD, and the
  names of the changed files. With a list, a plan's title and PRD are not read.
- **A label** that names one of the two areas (the kit's own `security` is one) keeps an issue out of
  `/issue` and out of a direct run, with or without a list, and since #402 sends its milestone to the
  council as well: the preflight's snapshot records the labels that name one of the two areas (and no
  other, so flow labels stay live), and the plan's screen reads them by the same call. The check of what
  a branch changed does not count a label: one can be put on after the approval. An area label counts
  like any other: one named `checkout`, `session` or `design-tokens` makes every issue of its area
  sensitive, with a list and with `[]`, so name areas after what they are, not after these words.
- **What no longer calls the council.** What a plan is about, unless it is sensitive: stored data, a new
  source, an open question, or simply work that is not cosmetic. More than eight issues and the advisor's
  `COUNCIL: yes` still do.
- **A decision left open** in the request, the issue, its comments, its labels or the pull request's title
  and text keeps a change out of `/issue`. The lane of `/build` reads an issue and its labels by a list of
  its own (#433): only the words for a decision nobody took make it `planned` (undecided, tbd, to be
  decided, to be determined, to be defined, open question, unclear, ambiguous, uncertain). "Unknown", "sensitive" and "high risk", which
  `/issue` also counts, describe an ordinary error case as well, as in "an unknown family prints an
  error", and in a direct run a worker's question has the advisor. A label of one of those three names
  asks for no plan either; `/issue` in turn does not know "to be decided", "to be determined", "to be defined" and "open question".

**The repository's own statement (#400).** `docs/agents/security.md` says in four short parts what this
repository has to protect: what is worth protecting, where it lives (the same paths go into
`build.sensitive_paths`), what a session must never do here, and what is not at risk. The owner writes it.

- **Where it comes from.** `sync.py` writes the kit's starter (`starters/docs/agents/security.md`) into a
  repository that has no such file, and never reads or changes an existing one: a second sync leaves it
  byte-identical, also after the kit's starter text changed. `sync.py --check` reports a missing one as
  `missing, written once: <path>`, so `bin/kit-update` puts it into its next sync PR.
- **The starter's mark.** A starter begins with the line `<!-- ship-kit starter: … -->`. While the file still
  begins with it, nothing in it counts: the loop leaves it out of the reviewer's instructions, and
  `bin/kit-status <repo>` says in one line that the file is still the starter. Fill in the four parts, then
  delete that line.
- **Who reads it.** A session on `/issue`, standalone or as a build worker, before it plans. The reviewer
  of the serial loop and of a standalone `/issue` gets it with the other standing instructions from the
  base commit, so a pull request cannot change what it is judged by; it checks a change to a path the file names, or to one on `build.sensitive_paths`,
  against it, and sends back a pull request that changes the file itself unless its issue asks for that.
- **The name.** Not `SECURITY.md`: GitHub shows a file of that name in the root, `docs/` or `.github/` as
  the repository's public security policy, which this is not.
- **A list entry that matches no tracked file.** `bin/kit-status <repo>` names each such entry of
  `build.sensitive_paths`, because it may be misspelt. An entry for files that are never committed
  (`.env*`) is named too and is right as it stands: it still meets an issue that names such a file and a
  pull request that adds one.
- **Filling it in.** The four parts go together with `build.sensitive_paths` in `.ship-kit.yml`, and `/issue`
  merges no pull request that changes that file: the owner merges this one, or it goes through `/build`.
  In a repository without a list the file's own name counts as wording about security, so `/issue`
  refuses a change to it as well.
- **A regular file.** A link or a folder at the path is left alone by `sync.py`, but the reviewer's
  instructions cannot be read then, so no review starts, and `bin/kit-update` refuses a linked managed
  path. `bin/kit-status <repo>` says so in one line.
- **Limits.** Only the reviewer's instruction keeps a pull request from changing the file, as for
  `docs/agents/build-rules.md`; nothing in the loop stops one. The planning session of `/build` and the
  build's advisor do not read the file yet. The routed controller hands its reviewer a fixed set of
  guidance files that does not hold this one.

**The verify skill (#401).** `.claude/skills/verify/SKILL.md` says how a session proves a change works in
this repository, beyond what a command can check: the checks to run, how to start the application, how to
look at it on the build machine, what to check after a release, and how to report what was not checked. The
repository owns the file, and a worker that had to find out how to start or look at the application adds
what worked to it in its pull request.

- **Where it comes from.** `sync.py` writes the kit's starter once, with the mechanism of #400, where
  the repository has neither `.claude/skills/verify/` nor `.claude/commands/verify.md` and its
  `verify_command` is not `/verify`. Where `verify_command` is `/verify` (the kit's default), the
  repository's own command or skill of that name is the verify skill: the kit writes nothing, and the
  rendered skills run that command and nothing beside it. `sync.py` refuses an empty `verify_command`.
- **The command is run once.** The starter's first part is `verify_command` as it was when the file was
  written. The rendered issue skill names the current one and says that the skill's first part is that
  run, so a later change of `verify_command` in `.ship-kit.yml` counts without an edit of the skill.
  With `build.verify_affected`, an orchestrated worker runs the affected tests instead of that part.
- **Who follows it.** The worker on `/issue`, before it marks its pull request ready: the parts on the
  checks, on starting the application and on looking at it. The part on the time after a release is no
  part of a pull request's verification. The reviewer takes the skill from the base commit and follows
  its parts on starting and looking at the application on the head it reviews; whether it runs
  `verify_command` itself is decided by `build.review_tests` as before. All of this holds where
  `verify_command` is not `/verify`. A repository with `/verify` keeps what it had: its review skill says
  nothing about a verify skill, and with `build.review_tests: full` its reviewer runs `/verify` from the
  checkout it reviews, which is the pull request's copy.
- **Not checked.** The pull request's `## Verification` section lists what nobody could check, one
  `Not checked:` line each, or `Not checked: nothing`. A skill that is still the starter gets one line
  for all its open parts. The reviewer checks those points where it can and names the rest. The
  metadata check does not require the line.
- **A pull request that changes the skill.** The reviewer goes by the base's version and judges the
  change like any other: an addition about starting or looking at the application is in scope of any
  issue, a dropped or weakened check is sent back unless the issue asks for it. The skill is not among
  the files that send a standalone `/issue` to `/build`, so it can be kept current cheaply. The
  reviewer's own rules for starting an application (a free port, throwaway data, never the owner's
  data) hold whatever the skill says.
- **Still the starter.** `bin/kit-status <repo>` says in one line when the skill still carries the
  starter's mark (after its frontmatter). Its first and last part work as they stand.
- **Limits.** Nothing checks that a filled-in skill is true: it is as good as its last edit. The release
  does not read the "After a release" part yet (#403). The reviewer's session loads the skills of the
  checkout it reviews, so the pull request's copy of the verify skill is on its list; only the review
  skill's instruction makes it go by the base's.

0. **The kit first (#283, #307).** Run `~/repos/ship-kit/bin/kit-status <repo>` from the build machine.
   It checks the kit against origin, compares the rendered files and reports unreleased fragments.
   A path in a worktree means its main checkout. Exit 0 means current, 1 needs attention and 2 means
   verification failed. Offline (`--no-fetch`) only compares against the local kit.
   When `next:` starts with a backticked `bin/kit-update <repo>` command, run it once and check status
   again. Read the updated skill again only on exit 0. Otherwise show the result and let the owner
   decide whether to build on the old kit. Record that decision on the gate's `Kits` line.

   For the first upgrade from a version before #307, fast-forward the clean ship-kit checkout
   on the build machine separately before invoking the updater, `/dev` or `/build`. A running
   copy of the old updater keeps executing its old code even if it pulls the new version.

   The updater skips dirty, deploying or busy repositories and requires the integration branch
   to track its counterpart on origin at exactly the live remote commit. Reconcile local or remote
   changes by hand, including any behind checkout. The retired `--checkout` flag never switches branches.
   Use `--dry-run` with a current kit to preview. Execution repeats the checks, renders in a detached
   worktree and publishes only generated changes to `chore/ship-kit-<version>-<integration branch>`.
   Untracked `.claude/worktrees/` stays local. Review the sync PR and its checks before merging it.
   Fast-forward the clean integration checkout and rerun status. Pending review means the files
   are still stale. A retry leaves an existing branch alone, even if opening its PR failed. Inspect
   that branch and open or finish its PR manually, or remove it once confirmed obsolete. A failed
   push requires no reset or rebase. Release pending kit fragments before proposing routine updates.
1. **Plan, in the owner's `/build` session.** Map the existing code, write the PRD
   (`docs/prd/<name>.md`, with the terms of every external source recorded), create one
   milestone and its issues: Done-when boxes that each name a command, one area label, a
   `Needs: env:NAME` line per secret, `Blocked by #N` only for real content dependencies.
2. **Standing rules.** If `docs/agents/build-rules.md` exists (the owner's earlier answers that apply
   beyond one issue, edited by hand), `/build` reads it and builds what applies into the issues; a
   reviewer sends back a PR that breaks a rule or changes the file. The loop pastes it into no prompt.
3. **Preflight.** Before it asks for `go`, `/build` checks per issue: every secret named and present
   in the repository's `.env` (names only; a missing one means no `go`); source terms recorded;
   every Done-when box checkable by a command; `Blocked by` numbers that exist, inside the milestone
   or explicitly completed, with no cycle. `build.required_checks` names a check that runs on PRs.
   `scripts/build_preflight.py` also checks three gaps that blocked issues in the first real build
   (#255): an issue that changes a data file a builder writes names the `contract_generated`
   outputs, and lists that builder on `Files:` or says "<builder> unchanged"; a quoted string it
   removes or replaces, that a test of one of its pages asserts, comes with that test's name.
   `build.preflight_ignore` skips data files rebuilt as a side effect.

   **The advisor and the council (step 4 of `/build`).** Once the issues are filed, one fresh agent on
   `build.advisor_model` (default `claude-fable-5-2`; empty turns it off) that did not write the plan
   reads the PRD, the issues, the standing rules and the code. It returns its points, `owner:` lines for
   what only the owner can decide, `VERDICT: SOUND` or `REVISE`, and `COUNCIL: yes` or `no` with a
   reason. If Fable 5.2 is unavailable without an assessment, use a fresh Opus 5.6 advisor once.
   Keep the first substantive verdict. Custom models and the off setting stay in effect.
   Record the assessment in `docs/prd/<name>.advisor.md`. Preflight also screens
   the approved scope itself, even if the advisor is unavailable. Sensitive work (see above) and
   more than eight issues require a council attempt; so does the advisor's `COUNCIL: yes`.
   The owner may request it for any plan.

   After snapshot, run `python3 scripts/build_preflight.py consult <N> <name> <proposal>` once.
   It contacts `LLM_COUNCIL_URL` or the local Tailscale endpoint. When no assessment comes back
   because of a timeout, transport outage, empty response or the explicit all-models-down result,
   proceed to freeze without a council note or waiver. The manifest records `unavailable`, the reason
   and hashes of the request and outcome. Tell the owner before asking for approval. Keep the request
   and report or failure receipt under `.build`. A late reply or a changed proposal invalidates approval.

   Partial, malformed and disputed assessments still require resolution. With a response, require
   three distinct assessments on that proposal and resolve all objections before
   accepting `go`. The owner may instead explicitly waive council review with a reason
   tied to the exact proposal and report. Record that decision in `docs/prd/<name>.council.md`.
   Confirm the statement with the owner in the approval session. The kit validates the
   recorded evidence and cannot independently authenticate the person who wrote it.
   A pending request blocks approval. Keep the local council JSON with the build clone.
   Missing or changed evidence requires restoration or a new decision.
4. **`go`.** `/build` merges the PRD PR (pushed and opened with a title
   and a filled PR template, no terminal needed), switches the main checkout back to the integration branch (a
   checkout left on `chore/prd-<name>` makes `bin/kit-update` skip the repository, #286) and starts the loop as a systemd unit, the exact
   milestone title as one argument. Check the owner system service before approval and immediately before launch.
   Use only the installed system unit. See owner service and recovery below.
5. **The loop.** One issue at a time, blockers first: worker, integration branch merged in, generated
   files and affected tests, CI (`required_checks`), up to two fresh reviews, squash-merge pinned to
   the approved head. Failed work gets a `blocked` label. Scope changes and incomplete prerequisites wait.
   At the end one `### Build summary` comment on the `Build: <milestone>` tracking issue.

   Secrets: before an issue's first session the loop reads each name on its `Needs: env:NAME` lines
   (several per line, separated by commas, semicolons or spaces)
   from its own environment, else from the main checkout's `.env` (the repository root, never the
   build worktree; `KEY=value` lines, `export`, quotes and `#` comments, parsed, never executed). A
   name found in neither blocks the issue with "needs NAME, which is not in .env on the build machine"
   before any session is spent; the run goes on. Only the worker and configured checks receive declared inputs.
   Reviews and advice use the runtime environment only. See [credential boundaries](build-credentials.md)
   for the allowlist, same-account file access and masked logs. URL-encoded or base64 forms of a value are not masked.
   Private temporary capture is unmasked on disk until the session ends.
6. **The report.** `/build` stays as the build's chat: a background wait on
   `systemctl is-active <unit>`, re-armed when the wait itself times out; then it reads the
   summary and reports what merged, what is blocked and why, what waits. The report in the chat is the
   notification: nothing is pushed to the owner's phone (the owner's decision of 2026-11-26, #292).
7. **Blocked issues.** The owner fixes or answers on the issue, swaps `blocked` for `ready`, and
   says so; `/build` starts the same unit again, and the loop continues from GitHub's state.

The loop's limits: a worker's `[question]` goes to the advisor once per issue and run, and what it neither
answers nor decides blocks the issue (section "The serial loop", Advisor);
follow-ups a reviewer files are not built in the same run; at most two review rounds; a red
required check gets one worker retry. Follow a running build with `journalctl -u claude-build-serial@<repo> -f`
and `.build/current-run.json` in the owner checkout. Treat inaccessible or mismatched run evidence as unconfirmed.

**Notices (#256).** The loop tells the owner when it blocks an issue (the issue, the reason's first
line, the link) and when a run ends (the summary's counts line, the link to the summary comment).
Each is one `ship-kit-monitor` line in the unit's journal: an `alert`, `critical`, with `waits_owner`
and no `key`, which the build monitor chat (`/sekond-code:build-monitor`, which reads the owner's
`claude-build*` units) relays in that chat. Nothing is pushed to the owner's phone (#292, which replaces the phone channel of #159),
and a machine's `notify_cmd` must not push there either.
A machine may also run a command for each notice: one line in `~/.config/claude-build/notify_cmd`
(in the owner's home),
or `NOTIFY_CMD` in the loop's own environment, which wins. The loop runs it with the text and the
link on stdin, its output to `.build/logs/notify.log`, for at most 30 seconds; a failing or hanging
command is logged and its process group killed, and it never stops the run. The loop reads the
hook once at the start and takes `NOTIFY_CMD` out of its environment, so no worker or reviewer
session sees it. GitHub mentions do not work for this: a loop may post as
the owner, and GitHub does not notify anyone of their own comments.

From anywhere, `/dev <repo> <request>` (skill-kit) finds the repository, prepares it if needed and runs
`/build` there. For existing code `/build` maps the touched modules first and writes a change PRD
(current behaviour, change, must not break, data). The owner says two words, both off the critical
path: `go` on the spec, `go` on `/ship`. Everything between them runs without a human, and what
cannot be settled without one is blocked with a reason instead of a question.

## Roles

Five roles and one script. Only the loop merges, and only a commit the reviewer approved whose
required checks passed on it.

| Role | Runs | Owns | Never |
|---|---|---|---|
| Owner | twice | `go` on the spec, `go` on `/ship`, unblocking | approving plans, merging |
| Orchestrator | at the start, in the owner's `/build` session | PRD, decomposition into issues with `Blocked by` and one area label each, the preflight | code |
| Advisor | once before the gate (a fresh agent in `/build`), and once per issue that asks (a session the loop starts), on `advisor_model` | challenging the plan; whether the council is called; with `code_review: flagged`, which issues get a deep review; a worker's `[question]`: an answer with the line it rests on, or its own decision where nothing written settles it | editing anything, scope, money, authentication and secrets, a sensitive issue, source terms, anything irreversible |
| Loop (`build_serial.py`) | from `go` until the milestone is done, as a user service | order, worktree, timeouts, the merge of an approved head whose checks are green, the summary | judgement |
| Worker | per issue, in the build checkout, on Claude Code or Codex | one issue to a ready PR; `[question]` instead of guessing | merging, other issues, rebasing |
| Reviewer | per ready PR, fresh, on the provider that did not write it | verify the Done-when boxes and tests; `**Approved.**` or `**Changes requested.**` with findings; non-blocking findings as follow-ups | editing code, merging |

## How it looks and how it reads

Tests prove a feature works; they do not catch a generic, template-looking screen or text that
reads as generated. Two skills from outside the kit do that (`build.design` and `build.humanize`).

| | Design (impeccable) | Copy (the account's `humanizer:humanizer`) |
|---|---|---|
| Before `go` | `/build` writes `PRODUCT.md` with the owner via `/impeccable teach` (and `DESIGN.md` via `/impeccable document` when screens exist) when the build touches UI | none |
| Worker | follows `PRODUCT.md` and `DESIGN.md`; the impeccable hooks run on its UI edits | rewrites the user-facing text it changed before the PR |
| Reviewer | `/impeccable audit` on the changed UI code; screenshots at 1280 and 390 px on its own port, `/impeccable critique` on them | review mode on the user-facing text in the diff |

A broken layout, unreadable contrast, a keyboard trap, or a tell in prominent UI text (or an
untrue claim) blocks the merge; everything else, including generic design, becomes a follow-up. When a
skill is missing on the build machine, the reviewer writes `design: not checked` or `copy: not checked`
instead of guessing.

## The serial loop (build_serial.py)

### A direct run: issues the owner names

For one to three issues a worker can start from as they are, the plan is the issue. The owner names
them (`/build 23 27 78`), and that message is the `go`: no PRD, no preflight, no freeze, no pin, no
advisor before the start and no council; a worker's `[question]` still goes to the advisor (#404). `/build` checks that each is open and labelled `ready` and starts the same
unit with `issues 23 27 78` in the place of the milestone title
(`python3 scripts/build_isolation.py prepare 'issues 23 27 78' [claude|codex]`). Never give a
milestone a title of that form: the loop reads it as a direct run, and nothing refuses the title
when the milestone is planned.

What the loop does differently in a direct run:

- It reads each named issue by its number and takes it as it reads at the start. A number that names
  no issue, or the build's own tracking issue, refuses the start (exit 5); one that cannot be read as
  an issue, a merged pull request's number included, exit 4. A named issue that is sensitive refuses
  the start as well (exit 5, #402). An open pull request's number is held as not labelled `ready`, or refuses the start (exit 5) when its title or text reads as sensitive. A named issue that is already closed is left alone.
- It holds, without a label or a comment, an issue that is not labelled `ready` (or `in-progress` or
  `in-review` from an interrupted run), one with a `Needs:` line (a direct run hands no input to a
  session), one that waits for an open issue the run does not build, and one whose title, text,
  blockers or inputs change during the run. The summary says which and why.
- A workflow file is never pushed, whatever a `Files:` line says: the issue is blocked.
- The reviewer is told that the issue is the plan. Everything else is as in a planned run: a fresh
  reviewer of the other provider on the exact head, required checks, at most two review rounds, the
  merge of the approved head, and no session may edit the issues the run builds.
- The summary goes to the issue `Build: direct runs`, one comment per run.

More issues than three, work that needs a decision first, an input or a workflow change get a
planned milestone as below, and what is sensitive gets one with the council: `/build` says which lane
it is before it starts (the table under "How a build runs now"), and the loop starts no direct run on a
sensitive issue.

### Approving a milestone and restarting it

The handoff stays in the build machine's main clone. Use the same milestone title with either
service. During planning, run `python3 scripts/build_preflight.py snapshot <N> <name>` with the
numeric milestone and PRD name. Two paginated GitHub REST reads must agree with the milestone
counter, including PRs. The snapshot in `.build/issues-<name>.json` excludes PRs and tracking
issues. Compare the numbers with the tasks filed. Repeat after consultation or any correction.

`python3 scripts/build_preflight.py freeze <N> <name>` compares the snapshot with GitHub again,
checks it and prints the ordered tasks for the owner's gate. Commit `docs/prd/milestone-<N>.scope.json`
with the PRD and any advisor and council responses. Version 2 binds risk and council decisions to the proposal and records the repository, milestone
number and title, PRD name, document SHA-256 digests, explicitly reopened tasks and a sorted task
list. Each entry binds its number, title, entire body digest (including acceptance text and deep
review decisions), dependencies and input names. Keep secret values out of the issues, PRD and
reviews. The manifest contains no input values. Flow labels stay live.

Show the owner the PR head SHA with that list. On `go`, after checks, run the same script with
`verify <N> <name> <SHA>`. It checks live issues, files and the reviewed commit. Stop on any
change and repeat preflight and approval. Squash only with `--match-head-commit <SHA>`. After
fast-forwarding the integration checkout, `pin <N> <name> <SHA> <PR>` checks the PR's merged
head, base and squash commit against the approved files and saves the squash SHA in
`refs/ship-kit/approved/<N>`. The original head need not be an ancestor of the squash.

Version 1 approvals require fresh preflight and approval. The service resolves that local Git ref on every start. A later integration edit cannot replace
the approval. Missing or invalid approval stops the start with exit 4. In a new clone, on a legacy
milestone, or after a deliberate scope change, use `/build` with the existing PRD and milestone.
Review the remaining open tasks and repeat steps 5–7, including a new owner `go`. If approval
files were merely lost, restore the reviewed files and pin from the original verified merge
before resuming. Never point the ref at the latest branch tip by default.

### Execution

`scripts/build_serial.py <milestone>` builds one milestone, one issue at a time, under the installed
owner service. It is rendered into every repository; `/build` starts it ("How a build runs now" above).
It is about 1000 lines, formatted for reading
(short lines, about 120 characters at most, no packed one-liners); `tests/test_sync.py` keeps it under 1050: the cap is a reminder to keep the loop small, raised from 1000 to
1050 at 998 lines with the advisor step (#280), which has lived in `build_advisor.py` since #404; a change that needs more removes something first.

- **Attempt identity.** After locking, the loop creates a fresh `.build/current-run.json`
  with a random ID and systemd invocation ID before the first GitHub read. The summary
  includes that run ID. A failed retry leaves no matching summary. Check the latest
  service invocation, tracking issue and ID before reporting completion.
- **Start.** It refuses to start (exit 2, no issues changed) when `required_checks` is empty: a head
  merges only when every named check passed on it, so a commit with no checks never merges. One run
  per repository: a second start while `.build/lock` is held exits 3 at once ("another build is
  running") and changes nothing. The milestone argument is resolved once to the milestone's number and
  title (REST): its exact title, else its number, else its title in other capitals (so with milestone
  #12 titled `7` and a milestone #7, `7` means #12 and `12` means #12); one that names no milestone or
  more than one refuses to start (exit 5, nothing changed). The loop lists and counts the milestone's
  issues by its number, because gh reads any integer given to `--milestone` as a number; the title names
  the tracking issue and appears in the logs and the summary. `gh issue list --milestone` is
  GitHub's search, which lags behind issues filed seconds before (3 of 11 at first, all 11 after about
  100 s): the loop lists again every 30 s until the listing shows as many open issues as the milestone's
  own `open_issues` counter (REST, read again with each listing), less the milestone's open PRs, which
  that counter includes, and logs how long it waited when it needed a second listing. After 3 minutes
  (`LISTING_WAIT`) it refuses to start (exit 4, nothing changed), as it does when a read of the
  milestones or the listing fails after its retries during the start.
- **Order.** Approved tasks only, blockers first (`Blocked by #N`), then by number. Each
  issue's state and labels are read again just before its turn, so an issue closed or labelled
  `blocked` by hand during the run gets no session. An issue whose PR is already merged (by an
  earlier run, late by GitHub, or by the owner by hand) is finished first: no flow label, closed,
  counted as merged, `blocked` label or not. Any other issue labelled `blocked` is skipped and
  reported as blocked. One whose blocker is blocked or waiting is skipped without a label or comment
  and listed as "waiting for #N"; after the owner fixes the root and starts the loop again, it builds
  with no relabelling. One re-list can recover a missing approved task. Additions are reported and
  deferred. The loop compares each issue and its milestone with the manifest before granting inputs,
  at each session (including retries), before local verification and before requesting a merge.
  It checks the approved files in the main checkout and build worktree. A moved, missing or edited
  task waits for restoration or reapproval. Independent tasks can still run.
- **Prerequisites.** Before dispatch the loop follows the approved dependency chain through completed
  tasks, checking each blocker once per pass, including external issues.
  Only `CLOSED` with `stateReason=COMPLETED` satisfies it. A merged PR left open by an interrupted
  run is reconciled first. Before closing an issue after a merge or recovery, the loop rechecks
  its scope and state. If that read fails, restart to finish it. Abandoned, reopened, unreadable
  and uncertain closures leave dependents
  waiting. Missing numbers, open external blockers and cycles (including self-dependencies)
  block the issue with the offending number. Complete the prerequisite and restart, changing a
  `blocked` label to `ready` if needed. If the dependency is obsolete, revise the blocker line and
  obtain new owner approval. For follow-up work after a merged PR use a new approved issue.
- **Build checkout.** One, `.claude/worktrees/serial`: a repository of its own that borrows the main
  checkout's objects, put on `issue-N` as on origin (a new branch starts at the integration branch).
  Of the main checkout's own git settings it gets the commit identity (`user.name`, `user.email`, and
  `author.*`/`committer.*` where an identity is given that way) and nothing else: no hooks, filters or other local settings. Settings that the main checkout or the owner's
  `~/.gitconfig` includes from a file (`include.path`) must be readable for a session: name such a file
  in `build.boundary_read`, or every checkout fails with git's "Permission denied".
  Its git metadata is made anew before every step, and before a review the folder is emptied first, so
  a reviewer gets the pushed commit and nothing else an earlier session left. Before a worker resumes
  a branch, the loop merges integration into it so earlier drafts receive the approved files. A
  conflict blocks the task before the session starts. The main checkout is never checked out or
  pulled. Every process a session started is ended with it; the loop does not start where a session
  could have one started elsewhere (the owner's service manager or a container daemon, see
  [build-credentials.md](build-credentials.md)). `.claude/worktrees/build`, the linked
  worktree of older kits and of the routed controller, is not touched.
- **The reviewer of a standalone change (#412).** The loop's rule holds for `standalone_review.py merge` too:
  the provider that did not write the change reviews it, unless `build.reviewer_provider` names one. The
  session that ran `/issue` says which program it is (`--author claude` or `--author codex`); the script
  cannot find that out, so the word is the session's own.
  - **Claude reviews** in the session that runs the merge, as before: `claude -p "/review <n>"`, the marker,
    the receipt, the merge of the exact head.
  - **Codex reviews in the build.** A Codex session runs with its own command sandbox off, which the owner
    allows inside the build's unit and nowhere else ([build-credentials.md](build-credentials.md)), so the
    merge starts none. It records the author where the loop keeps its record (`build_session.py wrote`, run
    in the main checkout), merges nothing and prints `Not merged here: Codex reviews … start /build <n>`,
    with the place to start it from: the main checkout, on the integration branch (`/issue` leaves the
    checkout on `issue-N`, and the build runs the scripts of the checkout it starts in). The direct run
    then starts no worker session: the checks, Codex's review, the merge. `/build <n>` says `Lane: direct`
    for such an issue also when it is labelled `in-progress` or has no `Files:` line: a ready pull request
    with a recorded author needs no worker, so the lane's question whether one can start does not arise.
  - **Only what the direct run goes on with is handed over.** The merge and the lane ask the loop's own
    question (`build_scope.refused`): the issue is not sensitive by the lane's reading, not labelled
    `blocked`, carries a flow label, has no `Needs:` line and no blocker that is not closed as completed
    (one that cannot be read counts as not done), and its title does not begin with `Build: `; the pull
    request changes no workflow or action file (a direct run pushes none) and no listed sensitive path the
    issue does not name, and its text closes this issue and no other (`build_review.closes`, the rule
    of the loop's review). Otherwise Claude reviews in the session, as before #412, and one line says
    why. The lane also asks about the earlier name of a file the pull request renamed. It asks all
    of this only before it calls a `planned` issue `direct` because of its ready pull request: an
    issue that is `direct` by its own text (a `Files:` line, the label `ready`) is called that
    whatever its pull request holds, and the run then stops with the reason. The loop judges the
    head it finds as it judges its own push (`screened` in `build_serial.py`): a commit that came
    after the hand-over and changes a workflow file, or a listed sensitive path the issue does not
    name, blocks the issue before any review.
  - **What the hand-over does not ask (#446).** States of the branch that the loop finds only when it
    prepares the pull request: a conflict with the integration branch, when that branch moved
    after the pull request was written, a failing
    `build.generated_check` or `build.verify_affected`. Such a pull request is handed over, and the
    direct run blocks the issue with its reason. On a system without `os.O_NOFOLLOW` (Windows) the
    owner's Codex list is not read: with a Codex login there the merge stops instead of naming
    Claude, which fails closed.
  - **Codex cannot review on this machine** (no subscription login, the repository is not on the owner's
    list `~/.config/claude-build/codex-sessions`, `build.codex_model` is empty, or the build does not run
    here): one line names Claude and the reason, and Claude reviews.
  - **Two authors.** When the build's record names another author than `--author`, the merge stops and
    offers no `/build <n>`: the loop goes by its record and would have one of the two writers review. The
    owner decides: with `reviewer_provider: claude` in the build block Claude reviews in the session,
    because a build block that names Claude does not ask who wrote the change. Where Codex can review
    on the machine, naming `codex` does not get past the stop: the hand-over to the build records the
    author and asks the same record. Where it cannot, Claude reviews with either name. A record
    that cannot be relied on stops the merge as it stops the loop.
  - **Not on this path:** a pull request that changes `scripts/standalone_review.py`, any
    `scripts/build_*.py`, the review skill or `.ship-kit.yml`. The build that takes a handed-over pull
    request runs those scripts.
- **After a standalone merge (#417).** `standalone_review.py merge` removes `in-progress` from the issue
  (the loop takes it off its own issues when it closes them) and deletes the remote branch `issue-N` when
  it still points at the reviewed head. The loop deletes no branch; there a merged branch goes only where
  the repository removes merged branches itself. A branch that moved stays. A failure of either is one
  line; the merge stands.
- **Review and CI for both routes.** The serial loop and standalone helper require every
  named job plus the Issue link `ship-kit-issue-link` job on the current head. Reserve that
  name for the metadata workflow. If a repository requires the old `check` name for
  Issue link, migrate its branch rules and remove the old name from `build.required_checks`.
  Keep at least one real test job. The planning PR and release PRs also need the metadata job. Missing, skipped or neutral
  mandatory jobs cannot pass. All other reported checks must complete without failure,
  with skipped and neutral results allowed for optional jobs. Incomplete API listings
  stop the merge. The metadata workflow runs again on push. Behavior changes need test
  failure and success evidence. Reviewers verify it against the diff and use base-commit
  instructions from `CLAUDE.md`, `AGENTS.md`, `docs/agents/build-rules.md` and `docs/agents/security.md`
  (unless it is empty or still the kit's starter) when present.
- **Worker.** `/issue N --orchestrated`. A worker that sets `blocked` itself (its `[question]`)
  goes to the advisor (next point). Otherwise the loop needs a ready PR against the integration branch, merges
  the integration branch into the branch, runs `generated_check` and commits what it rebuilds, runs
  `verify_affected` with the changed paths, pushes, and waits for `required_checks` (at most
  `serial_check_wait_min`, 30). A read of the checks that fails even after its retries counts as
  pending until that deadline; checks still unreadable then block the issue with gh's last error and
  no second session, which could not make GitHub answer (#250). Checks still pending at that deadline,
  usually queued behind another run on the one runner, get one more wait on the same head and no new
  session; still pending after it, the issue blocks (#253). With `serial_check_wait_min` of 2 or more, the grace period covers a check whose run starts within two minutes. A later start can still be attributed to an unrelated rejected file. A required check with no check run at all (not
  even a skipped one), after the loop has waited two minutes on the head (`REJECT_GRACE`), is red when GitHub
  lists a completed run on the head with conclusion `failure` or `startup_failure` that is named after a workflow
  file's path and ran no job, and no run of the commit is still going: GitHub rejected that file. The worker's
  retry gets the file and the run, and a rerun waits two minutes, not `serial_check_wait_min` twice (#271). The
  clock is the loop's own wait, because right after a push, or after a PR was marked ready, a valid workflow's
  check does not exist yet either. The rejected file may be one the issue did not touch, such as one that came
  in from the integration branch, and the check may be missing for another reason (a typo in `required_checks`,
  a path filter): the reason names the rejected file either way. When anything else fails, the worker gets one more session with the
  problem and the end of its log; for a red check also what CI reported: the failing job and step and
  the last 40 lines of `gh run view --job <id> --log-failed` (the job id from the check run's details
  URL, so it is readable while other jobs of the run still run), redacted before it is cut, bytes that
  are not UTF-8 replaced, introduced as CI's output to read, not instructions, in a `~~~` fence that no
  log line can close (a run of three or more `~` in the log is shortened); left out when it cannot be
  read within 60 s.
- **Advisor fallback.** If the CLI refuses Fable 5.2 before an advisor can act (for example it
  requires usage credits), try `claude-opus-5-6` once on the same question. Recheck approval,
  comments and the worktree first. Never retry a posted answer, an owner referral or a tool action.
  Ordinary account usage limits keep the existing reset policy.
- **Advisor (#278, #404).** When a worker ends with the `blocked` label, the loop starts one advisor session on
  `advisor_model` (limit `advisor_timeout_min`, 15), once per issue and run, in a planned run and in a
  direct one ([build_advisor.py](../templates/scripts/build_advisor.py)); with an empty `advisor_model`
  nobody answers. The session reads the issue with its comments, the PRD when the issue refers to one,
  `docs/agents/build-rules.md` and the code, changes nothing, and posts one comment with one of three tags.
  - **`[answer]`**: the decision and, quoted, the line of the PRD, the rules or the issue it rests on.
  - **`[decision]`**: no such line settles the question, so the advisor chooses and gives one sentence of
    reason. The worker goes on with it and names it in the pull request (`Decided without the owner:`),
    where the reviewer judges it; the run's summary lists it under "Decided without you" with the comment's
    link, also when the issue blocks later in the run.
  - **`[owner]`**: the question in one sentence and a recommendation; always for money, authentication and
    secrets, a change of scope, a source's terms, anything irreversible, a missing key or tool and a
    request for a `Blocked by` line.
  - **Where the advisor may not decide.** The loop does not offer `[decision]`, and does not count one that
    is posted anyway, when the issue is sensitive (its `Files:` lines against `build.sensitive_paths`, or
    the two word signals where the plan's screen uses them: the same call as the plan's), when a
    `[question]` comment on the issue names money or authentication and secrets, when a `[decision]` does,
    when the session posted more than one `[decision]`, when the issue cannot be read, and when the worker
    left no `[question]` comment. Every `[question]` on the issue by an owner, member or collaborator is
    screened, also an earlier one that was settled since; a `[question]` by anyone else is no question of
    the worker's and is not read. The words are the plan's signals ("session", "token", "price") and a
    wider list of the advisor's own for a price or a login in everyday words, in English, German and
    French ("cost", "fee", "5 EUR", "5EUR", "be free", "credit card", "VAT", "account", "log on", "OTP",
    "logged in", "private key", "Preis", "prix", "coûte"; `WORDS` and `AMOUNT` in `build_advisor.py`).
    Both are broad on purpose: such a question waits for the owner, as every question did before. A few
    everyday uses are let through ("free text", "be free before start", "take into account", "the total
    must account for", "the log on the server", "logging on Windows", "turn the log off"). A list of words
    is a net under the prompt's rule and catches no paraphrase it does not know. "Is the first export
    free?" and "Should we make the export free?" pass, because "free" alone would hold every question about
    a free port or a free slot; "log on when the page opens?" passes without a person before it; so do
    "sign on" and a currency written into a name (`VATRate`). The same list reads the advisor's
    `[decision]`: a harmless one that says "the port must be free." or "name the column account_id" does
    not count and waits for the owner, which is the safe side.
  - **The build's comment makes a decision count.** After a `[decision]` that counts, the loop posts "The
    build goes on with the advisor's `[decision]`" with the comment's link, and only then does the worker
    go on. The issue and review skills take a `[decision]` without that comment after it (from an owner,
    member or collaborator, with the link of that very `[decision]`) as none: one the
    loop refused, one from a session that failed, timed out, changed the worktree or also posted
    `[owner]`, and one from a run that was stopped before the loop judged it. When that comment cannot be
    posted, the issue blocks. When the call fails, the loop reads the issue once more: GitHub can take a
    comment while its answer is lost in a timeout, and a comment that stands there counts (#427). A comment
    GitHub shows only after that one read is not seen: the issue then blocks under it, as before.
  - **What the loop reads.** It judges nothing in an `[answer]`. It reads the tags of the comments that
    appeared during the session (by comment id) from an owner, member or collaborator of the repository;
    anyone else's comment does not count (nor would a bot's or an app token's, should the build ever post
    as one; today it posts as the owner). `[owner]` beats the other tags, and a `[decision]` beside an
    `[answer]` is a decision. An `[answer]` or a counted `[decision]` from a session that ended without an
    error puts the issue back on `in-progress` and gives the worker one more session, which is not the
    failure retry and still carries what the worker was told before it asked (a reviewer's findings, a
    failed check). Everything else blocks the issue with the reason: an `[owner]` comment, a `[decision]`
    that does not count, no tagged comment, a failed or timed-out session (whatever it posted), a
    session that changed the worktree (the commit, the uncommitted files and the pushed `issue-N` branch,
    compared before and after, the branch read with the loop's retries; a file git ignores is not seen), a
    `blocked` label that cannot be taken off after the answer, and a second question after an answer or a
    decision.
  - **Limits.** The loop cannot see whether the worker named the decision in the pull request; the
    reviewer's instructions make a missing line a finding. A `[decision]` that does not count stays on
    the issue as a comment, without the build's comment after it. The screen reads the issue's `Files:`
    lines, its labels and its questions, not what the worker has pushed: an issue that names a harmless file
    while its branch changes a sensitive one is open to a decision. With `build.sensitive_paths` set that
    branch is not pushed (#402); without the list the reviewer judges the change. The list of decisions lives in the run: a run that is killed after a decision
    posts no summary, and the next run does not list it; the build's comment on the issue and the pull
    request's `Decided without the owner:` line still name it. A decision is not undone when the owner
    disagrees after the merge: the summary is where the owner reads it. The advisor's environment has
    none of the issue's `Needs: env:` variables, whether they come from `.env` or from the loop's own
    environment (the main checkout's `.env` stays readable on disk, as it is for a worker). A usage limit
    during it is handled like any session's; when it ends the run, the column says `did not finish`. The
    loop cannot see whether the owner later overrules an answer: the summary's `Advisor` column says what
    the advisor did, per issue that asked. Stopped by a signal during the advisor, the issue keeps the
    worker's `blocked` label and its `[question]`, without a comment from the loop; the next run reports
    it as labelled `blocked`. The column says `did not finish` when a usage limit or a failed read of the
    pushed branch ends the step; a block comment after the advisor shows the end of the worker's log, not
    the advisor's.
- **Review.** Before each `/review PR`, the loop records the ready PR number, base branch and
  commit, tested head, existing review IDs across every page and authenticated GitHub account ID.
  The checkout must be clean at that head and contain the base commit. The reviewer posts a
  COMMENT review with explicit `commit_id`, first line exactly `**Approved.**` or
  `**Changes requested.**`, and the session's unique marker on the last line. Its successful
  CLI result must return `Review ID: <id>` for the one new submitted review by that account.
  An error, timeout, missing or ambiguous verdict, or changed checkout consumes a round.
  A send-back returns the findings to the worker. Before another review the loop repeats
  preparation and checks, up to `serial_review_rounds` (default 2) reviews per issue and run.
  After waiting for required checks the loop verifies the same approval, PR, base and checkout
  again. A new run always requires fresh approval.
- **Merge.** An approved head whose required checks passed is squash-merged pinned to that commit
  (`PUT pulls/N/merge`, `sha=<head>`); checks still pending are not passed. A PR against another
  base than the integration branch is never merged: the issue is blocked with that reason. After the
  merge the issue loses its flow label and is closed by the loop (GitHub closes it only on the
  default branch); nothing after the merge can block it. When the merge call fails or times out, the loop re-reads the PR (again after 15 s if it
  is not merged yet): a merged PR is finished, a PR still open blocks the issue with "the merge call
  failed: <message>", a PR closed unmerged blocks it with "closed without a merge", and a PR it
  cannot read leaves the issue on its label as "unconfirmed" (its dependents wait) for the next run
  to finish. A rerun that finds the PR already merged does the same
  as a merge. Anything else labels the issue `blocked` with one comment: the reason and the end
  of the last worker or reviewer session's log, values from `.env` redacted.
- **Time limits.** Every git and gh call has one: 120 s, 600 s for a fetch, the worktree creation and
  a push. A timeout is that step's failure, with the command named. A gh read the loop depends on
  (issue, PR, checks, reviews, a blocker outside the milestone), and the build worktree's `git fetch`
  and `git ls-remote`, are tried again after 15, 30, 60 and 120 s while they fail (3 min 45 s of
  waiting, plus each try's own time limit): an outage of a few minutes blocks nothing (#250). Writes
  are never repeated, except the loop's own `git push` of the prepared branch: pushing the same commit
  again is safe, so it is retried the same way and stops at once on a rejection (#254).
  `generated_check` and `verify_affected` run in their own process group, killed as a whole when they
  end, time out (`worker_timeout_min`) or the loop is stopped. The signal handler writes nothing; it
  raises past the per-issue handler, and the message is written on the way out.
- **Usage limit.** When a session fails with a usage limit, the loop sleeps until the reset time the
  CLI names, a date included ("resets Nov 21, 3pm"); one hour if it cannot read one, at least five
  minutes. Then it runs the same step again. When the reset is more than 6 hours away, or the run has
  already slept 4 times for a limit, the run ends instead: the issue in progress goes back to the label
  it had, later issues are listed as not started, and nothing is labelled `blocked`.
- **A ceiling for the whole run (#441).** `max_turns` and `max_budget_usd` cap one session. Two keys
  cap a run, a planned one and a direct one alike: `run_max_sessions` (worker, reviewer and advisor
  sessions together, a repeat after a usage limit included) and `run_max_usd`. Both are empty by
  default, and a run without them has no ceiling. The loop
  ([build_ceiling.py](../templates/scripts/build_ceiling.py)) asks before every session, and before
  an issue's first step that needs one, whether the run has reached one of them. If it has, it starts no further session. A
  session that is running is never cut off, and a head that is approved with green checks still
  merges, because a merge needs no session.
  - What it leaves behind: the issue in progress is labelled `blocked` with the line that names the
    total and the limit (`3 of 3 sessions started (build.run_max_sessions); no reviewer session was
    started`), its branch and pull request stay as they are, and later issues are listed as not
    started and keep their label. The block comment names what stood open on the issue when the
    session did not start (a review that sent the pull request back, a red check of the attempt
    before, a worker's question without an answer), so the owner sees whether the next start only
    needs room or the issue needs a look. When the ceiling is reached between two issues, the
    ceiling blocks nothing. At its ceiling the loop still reads the issues that are left and does
    what needs no session: an issue whose pull request merged in an earlier run is closed, one
    labelled `blocked` or waiting for another is listed as that, and one whose dependency cannot be
    used is blocked for that reason, as in any run. Every other issue is "not started": the loop
    does not look further into it, so an input it lacks on the build machine is found by the next
    start. A run in which nothing was left to start does not say it ended
    early. A review step that the ceiling ended is no review round. When the advisor's session is the one
    that does not start, the summary's `Advisor` column says `did not finish`. The summary opens with "The run ended early at its ceiling" and carries a line
    `Run ceiling: …` with the run's totals; the monitor chat gets the block and the run's end.
  - What counts as cost: the figure Claude Code reports at the end of a session (`total_cost_usd`;
    on a subscription that is what the session would have cost at API prices, no invoice). A
    session that reports no figure counts with the whole `max_budget_usd`: every Codex session
    (Codex reports tokens, no cost), a session that timed out, a stream that was cut off. A
    session also holds its whole budget from its start until its figure is read. With the default
    budget of 25, two Codex sessions reach a `run_max_usd` of 50: with a Codex role,
    `run_max_sessions` is the key that says something.
  - The cost ceiling is checked before a session, never during one. The run stops once the total
    has reached it, so the last session can take the total past `run_max_usd` by up to its own
    `max_budget_usd`. Set the key that much lower when the total must hold. The bound is one for
    the counted total: `--max-budget-usd` stops a Claude session, and a Codex session has no cost
    limit at all, so what a Codex session really costs can be more than the budget it counts with.
    With `run_max_sessions` alone, the session budget is not checked; if it is no number then (a
    quoted `"25"`), the summary says that the sessions without a cost figure are not in the sum.
  - A run counts from zero. Another start of the same milestone does not add what earlier runs
    spent: the unit never restarts by itself, so every start is the owner's own decision, and the
    issue the ceiling stopped needs the owner's `ready` again before any run touches it.
  - To go on: swap `blocked` for `ready` on the issue and start the build again; raise or empty the
    key (and sync) when a run should reach further. A value the loop cannot read as a ceiling (0, a
    negative number, text) is refused by `sync.py` and by the loop's start (exit 9, no session
    and no tracking issue), never ignored. The preflight prints `run ceiling: …` with the scope, so the owner's
    `go` on a planned run covers it; a direct run logs the same line when it starts. The line is
    shown, not pinned: the approved ref holds the scope, and the ceiling is read from the rendered
    build block at every start, so a sync that changes the key changes the next run's ceiling.
  - What it does not count: the planning session of `/build` itself, its advisor and council
    before the gate, a standalone `/issue` with its review, and the one tool-free assessment of an
    interrupted run. Those run outside the loop's run. A milestone whose name begins with
    `ship-kit-v3-` goes to the routed controller before the ceiling is read: its sessions are
    started by `build_routed.py`, and neither key applies to them.
- **How long each phase took (#405).** The loop writes one line per event to
  `~/.local/state/claude-build/<repo>/timing.jsonl` ([build_timing.py](../templates/scripts/build_timing.py)),
  beside its record of who wrote which pull request: the owner's home, which no session reads or writes.
  - **A line** holds the run (a random id per start of the loop), the phase, start and end in UTC, the
    issue's number and the provider's name, and nothing else: no title, no text of an issue, no command.
    A value of another shape is left out of the line.
  - **The phases.** `worker` (a worker session), `revision` (a worker session after a review in the same
    run), `checks` (waiting for the checks on a head), `review`, `advisor`, `merge` and `blocked` (moments),
    `limit` (the sleep after a session ended at a usage limit, written when the step is repeated). The
    planning steps add `plan` (a snapshot), `preflight` (a passed freeze, after which the owner is asked for
    `go`) and `go` (the passed `verify`, the first step after the owner's word), each with the milestone's
    number and its issues' numbers.
  - **In the summary.** Two totals and one row per issue the run worked on, in minutes per phase. The
    machine's time is the sum of worker, revision, checks, review and advisor. Waiting for the owner lies
    before the run's first step and never past it, so no minute of this run is in both totals. The
    column `Waited before` gives, per issue, the time from an earlier run's last work on it (it was
    blocked, or the run was interrupted) to this run's first step, and the owner's wait is the longest
    of these, whether or not the issue was planned again in between. When this run takes up no issue
    an earlier run worked on, the wait is, in a plan's first run, the time from the passed preflight to
    `go` (the first one, when `verify` ran twice), and otherwise the time since an earlier run's last
    work on an issue of the same plan. A pause at a usage limit is named separately and belongs to
    neither total.
  - **Limits.** A restart continues the same file under a new run id. A run that is killed outright
    writes no end for the step it was in, so that step is missing and the wait counts from the last
    line before it; killed in its first step, it leaves no line at all: a direct run started
    again after that shows no wait, and a planned one shows the plan's wait, as the killed run would have. A run that ended at a usage limit counts the time until it is started
    again as the owner's in the next run. An issue waits from the moment it was left, so the owner's
    wait can hold the rest of that earlier run's work on other issues and whole runs in between: the
    waits of several summaries are not to be added up. A direct run has no planning events. The time
    from `go` to the first session (the plan's checks, its merge, the unit's start) is in neither total.
    `merge` is the moment the loop closes the issue: after a run that stopped between the merge and the
    close, that is later than the merge itself. A step during which the clock was set back is left out
    of the table. A provider's name is written only when it is one of the kit's own (`claude`, `codex`).
    Nothing trims the file. A line that cannot be written, or a table that cannot be made, is left out
    and stops nothing.
- **End.** One summary comment on the `Build: <milestone>` tracking issue: totals that count every
  issue in the table (merged, blocked, waiting, and stopped, not started, closed by hand or
  unconfirmed when there are any), then per issue its result, minutes, review rounds, CI runs, what the advisor did with its question (`-` when it asked none), and the permission denials: the length of
  `permission_denials` in the sessions' result records. Deny-rule hits count there (seen with
  2.1.327: each entry is `{tool_name, tool_use_id, tool_input}`, with no field naming the rule or the
  classifier); whether auto mode's classifier blocks are counted too is not yet observed. Exit 0
  whenever the run completed, blocked issues or not (a unit with `Restart=on-failure` must not start
  it again); non-zero only for a crash, a refusal to start (2, 3, 4, 5) or a stop by signal.
- **Sessions.** `claude -p <prompt> --model <model> --permission-mode auto --max-turns <max_turns>
  --max-budget-usd <max_budget_usd> --output-format stream-json --verbose`, built in one function,
  `claude_cmd()`; never with `--dangerously-skip-permissions`. `claude --help` (2.1.327) does not
  list `--max-turns`, but the CLI accepts and enforces it: a session over it ends with the result
  subtype `error_max_turns` and `errors: ["Reached maximum number of turns (N)"]`, which the loop
  reports as the session's error. Limits `worker_timeout_min`, `reviewer_timeout_min` and `advisor_timeout_min`. Each session
  runs in its own process group, killed as a whole on a timeout, when the session ends (what it left
  running), and when the loop gets SIGTERM or SIGINT. One log per session in
  `.build/logs/<worker|reviewer|advisor>-<N>.<k>.log`; plain `[build] #N: …` lines on stdout.
- **State.** GitHub only. A rerun finds each issue's PR by its branch and continues: a sent-back PR
  goes to the worker with the last findings, a ready PR without a verdict from this run is prepared
  and reviewed without a worker session, a merged one is finished. No issue gets a second PR; one whose
  PR was closed unmerged stays blocked.

It reads `worker_model`, `reviewer_model`, `advisor_model`, `advisor_timeout_min`, `max_turns`, `max_budget_usd`, `worker_timeout_min`,
`reviewer_timeout_min`, `required_checks` (required), `serial_check_wait_min` (default 30),
`generated_check`, `verify_affected`, `serial_review_rounds` (default 2), `run_max_sessions` and
`run_max_usd` (both empty: no ceiling). Keys of the removed
dispatcher in a repository's `build:` block are ignored (see "Configuration").

### Deny rules

The rendered `.claude/settings.json` denies, in every permission mode (auto included):

- reads under the owner's service directory: `Read(~/server/**)` and `Read(//home/sebastian/server/**)`
  (`//` starts an absolute path; the second form names this machine's home and matches nothing
  elsewhere);
- with `deny_host_tools: true` (the default in `.ship-kit.yml`): `Bash(docker)`, `Bash(docker *)`,
  `Bash(docker-compose)`, `Bash(docker-compose *)`, `Bash(sudo)`, `Bash(sudo *)`, `Bash(su)`,
  `Bash(su *)`.

The file is committed, so the rules apply on every machine and to the owner's own interactive
sessions in the repository too. A repository whose owner deploys from its checkout with
`docker compose` (construction_dashboard) sets `deny_host_tools: false`; build sessions there may
then run Docker as well.

These rules are a guard against accidents, not isolation. They match the command a session asks
for, not what it does: a script, a Makefile target, `bash -c '…'`, `env docker …` or a test that
starts Docker is not stopped, and the `Read` rules bind only the file tools, so `cat ~/server/x` in
Bash still reads the file. Whether a compound command (`cd x && docker ps`) is matched has not been
tested here. In validation 2 (#243) a `for` loop ran `docker --version` past `Bash(docker *)`.

### Owner service and recovery

Use the [one-account setup](https://github.com/sekond/ship-kit/issues/268#issuecomment-7186793302)
for trusted builds. The installed system service runs as the checkout owner. The service name
`claude-build-serial@<repo>.service` identifies a unit. The owner uses existing logins and
starts and stops it through the installed polkit rule. No account provisioning is needed.
The service keeps temporary files on disk with `TMPDIR` set to `~/.cache/tmp` and
`CLAUDE_CODE_TMPDIR` set to `~/.cache/claude-tmp` under the owner's home.

1. From `~/repos/<repo>` run `python3 scripts/build_isolation.py check` before approval.
   It verifies ownership, the root-managed template and init, the unit command, resource limits,
   protected paths, private PIDs and temporary directory. Legacy user units must be inactive.
2. Follow the approval and pin steps above in this checkout. Only prepare an approved build
   when no other operator is starting it. Run `python3 scripts/build_isolation.py prepare '<exact milestone title>'`.
   Use one shell-quoted argument without double quotes, backslashes or control characters.
   This creates or replaces `~/.config/claude-build/<repo>.env` with just the title (and the worker's
   provider when one was named). A file that holds anything else is refused, except comment lines
   before the title: the unified controller's migration left such a file for every repository.
3. Run `python3 scripts/build_isolation.py check && systemctl start claude-build-serial@<repo>`.
   Stop on any failure. The loop verifies the invocation, cgroup and private init child before
   starting work in a separate Git worktree. Follow the system journal and match the invocation
   to `.build/current-run.json` and the tracking comment before reporting a result.
4. After interruption, stop the unit, preserve unpushed work and inspect the journal, worktree,
   remote branch, PR, issue, checks and external effects. Before escalating to the owner, pipe a
   sanitized summary of these facts to `python3 -B scripts/build_advisor.py <interrupted-run-id>`.
   Leave out raw logs, issue text and secret values. The helper checks the stopped service and run
   identity under the build lock. It asks the configured advisor without tools, with one fallback from
   Fable 5.2 to Opus 5.6 if unavailable. Each attempt is capped at two minutes. Show the model,
   recommendation and remaining decision, or explain why advice could not be obtained. Advice never
   clears the marker or authorizes a restart. Resolve uncertainties and recheck the evidence.
   Only after owner confirmation run `python3 scripts/build_isolation.py reconcile <interrupted-run-id>`
   using the ID from `.build/pending-run`. Recheck the approved ref and service before retrying.

The service's own checks reduce accidental access. What a build session can open is narrowed
further by the build boundary ([credentials](build-credentials.md#what-a-build-session-can-reach)):
no GitHub login, none of the owner's other files. A session still holds its provider's token and
network access, and the page lists what else remains on one account. The owner controls the checkout
and milestone file. Keep untrusted work off this host.

### Providers: Claude Code and Codex

Both implement and both review ([build_provider.py](../templates/scripts/build_provider.py)). Approval,
checks, the review receipt and the merge are the loop's and are the same for both.

- **Who implements.** `build.worker_provider` (`claude` by default), or for one start
  `python3 scripts/build_isolation.py prepare '<title>' codex`. An issue stays with the provider of its
  first worker session, also in a later run, until its pull request is merged. Within a run that follows
  from what the loop itself started; for a later run the loop keeps it in
  `~/.local/state/claude-build/<repo>/authors.json`, which no session can read or write and which
  outlives the checkout's `.build` folder.
  - Only a missing file means "nothing recorded". A session can still change the file's mode, which the
    boundary does not cover, so a file that cannot be read, that others can write or that holds anything
    else stops the build: no start (exit 8), the issue in progress blocked, and the file never written
    over. The message names the way out (`chmod 600` on the file, `chmod 700` on the folders above it).
  - A branch `issue-<n>` without an entry has an unknown author: a build before this release, a routed
    build (same branch names, and its worker can be Codex), or work by hand. With
    `reviewer_provider: other` the loop blocks that issue until the owner says who wrote it, in the
    main checkout: `python3 scripts/build_session.py wrote <n> claude` (or `codex`). After the first
    sync with this release that is needed once for every issue with an open pull request of an earlier
    build. A build block that names its reviewer continues such a branch without asking and says so
    in the journal. Both providers may then have written part of it: keep the named reviewer for that
    pull request, because under `other` neither provider would be independent of it.
  - Whoever moves a build to another machine takes the file along.
  - An entry of an issue that is no longer built (its pull request merged by hand) is harmless. An issue
    Codex began is asked about when its turn comes: without the owner's word or the login it is blocked
    with the reason, and the rest of the milestone is built.
- **Who reviews.** `build.reviewer_provider: other` (the default) gives every pull request to the
  provider that did not write it, in a fresh session. `claude` or `codex` names one: the owner's choice
  to review on the author's own provider.
- **The advisor** stays on Claude (`advisor_model`).
- **What a Codex session gets.** The same boundary, checkout, temp folders and GitHub filter as a Claude
  Code session. Its `CODEX_HOME` is a fresh folder with a copy of the subscription login (`tokens`,
  never `OPENAI_API_KEY`) and a link to the installed program; none of the owner's Codex settings,
  hooks, history or MCP servers (`--ignore-user-config`), and not the owner's personal skills in
  `~/.agents/skills`, which Codex would offer to the session next to the repository's. A renewed login
  is carried back: the tokens and the time of the renewal, never `auth_mode`, which says how the owner's
  own Codex signs in. The task is the same skill: the session is told to read `CLAUDE.md` and
  `.claude/skills/<issue|review>/SKILL.md` and carry it out.
- **No setting of Codex's own from an issue.** Codex reads variables named `OPENAI_…` and `CODEX_…` as its
  own settings: with `OPENAI_API_KEY` and `CODEX_API_KEY` in its environment it signed in with that
  instead of the subscription login, billed per use (seen with one made-up key in both; which of the two
  it took was not separated). The program names `CODEX_ACCESS_TOKEN` next to them, and `OPENAI_BASE_URL`
  for where its requests go (neither tried). An issue whose `Needs: env:` names such a variable is therefore not built by Codex: it is
  blocked with that reason before anything is recorded, and `worker_provider: claude` (or
  `prepare '<title>' claude`) builds it. Only an issue Codex had already begun stays Codex's. A reviewer
  never gets what an issue needs.
- **The environment of its commands.** The loop starts Codex with `shell_environment_policy.inherit=all`
  and `ignore_default_excludes=true`: the commands of a session get the environment the loop built.
  Codex has a filter that drops every variable with `KEY`, `SECRET` or `TOKEN` in its name, among them the
  key of the build's GitHub filter and an issue's own inputs. Whether it is on by default was not
  determined; the loop does not depend on it.
- **The owner's word.** Codex's own command sandbox cannot start on the build host, so the loop starts
  Codex with it off, inside the build boundary and the build unit. The loop does that only for
  repositories the owner listed in `~/.config/claude-build/codex-sessions` (one folder name per line, a
  regular file of the owner that nobody else can write: made like the list of serial repositories below,
  with mode 600; a list that does not count is refused with the reason). Without the line, or without a
  subscription login in `~/.codex/auth.json`, a build that has a Codex role refuses to start (exit 8)
  and says so. `python3 scripts/build_session.py providers [claude|codex]` asks the same question
  without starting anything (the name is the worker a start would name; exit 0 and no output when every
  provider the build needs can run). `/build` runs it before the unit starts, because a refused start
  leaves the unit `failed`. `reviewer_provider: claude` builds without Codex.
- **Evidence.** The summary names per issue who built and who reviewed, with the model the session
  reported. For Codex that is the model in the session's own record, or the one asked for, marked so.
- **Limits.** A Codex session has the time limit of its role (`worker_timeout_min`,
  `reviewer_timeout_min`). `max_turns` and `max_budget_usd` are Claude Code's and are not passed to Codex,
  which runs on the subscription and has no such switches.
- **How Codex's output is read.** An answer counts when the session's one turn completed after it. An
  event the loop does not know is a failure. An item of a kind it does not know is work the session did,
  never an answer. Codex prints no event for commands it runs through its own script tool, so the loop
  also reads the session's record for tool calls: as with Claude Code, a usage limit is a wait only for
  a session that did nothing, and a failure after work began. Of that record the loop reads at most
  8 MiB, 4 MiB of one file and 256 entries, the newest first: the session writes the folder, and what
  the loop finds there and cannot read (a limit, a closed folder or file, a link, anything that is no
  file where the record belongs) counts as work. A record that is not there at all is a session that
  wrote none.

### On a host that also has the unified controller

A host with `~/.sekond-build/unified` (a broken link counts) builds with the unified controller, and the
serial loop refuses to start there. The owner can give single repositories back to the serial loop: one
folder name per line in `~/.config/claude-build/serial-engine` (`#` starts a comment). The file must be a
regular file of the owner that nobody else can write; anything else counts as an empty list, and the
refusal says why. With the usual umask a new file is group-writable, so make it private:

```bash
install -m 600 /dev/null ~/.config/claude-build/serial-engine   # once; skip when the file exists
echo '<repo>' >> ~/.config/claude-build/serial-engine
```

A build session can neither read nor write the file, and neither a pull request nor the kit creates it. A
session of the same account can still change the file's mode: that can switch the list off, or on when
the owner left it group-writable, and never adds a name. Whoever can write the folder `~/.config/claude-build` can replace the list.

- `python3 scripts/build_isolation.py engine` prints `serial` or `unified` for the repository, and with
  `unified` the reason on stderr; `/build` asks it before it plans.
- A listed repository still starts only inside its `claude-build-serial@<repo>` unit, with every check above.
- Both engines take the same `<checkout>/.build/lock` before they touch a repository and give up when it
  is held, so one repository never has two builds running at once. The `prepare` command asks for the
  lock before the unit is started and refuses while it is held.
- The lock covers a running process, not an unfinished milestone. The controller refuses while the serial
  loop's `.build/pending-run` waits for reconciliation; the serial loop does not know the controller's
  milestones, and the controller lets the lock go between two attempts. List a repository only while the
  controller has no unfinished milestone for it (`~/.local/bin/sekond-build --report`), and do not start
  the controller on a repository while its serial build has open issues in progress. The report also
  shows milestones whose grant was revoked or has run out; whether such a one still counts is the
  owner's call.
- A serial run that ends with an error, a refused start included, leaves its unit `failed`. The
  controller requires the unit `inactive` and stops its work on that repository until the owner runs
  `sudo systemctl reset-failed claude-build-serial@<repo>`, or a later serial run ends without an error.
- A routed start stays refused on such a host, listed or not: `build_client.py … start|recover`, and the
  loop itself for a routed title.

## Configuration

```yaml
build:
  required_checks: []         # job names that must pass on the approved commit; build_serial.py refuses to start without it
  sensitive_paths:            # not set: wording about authentication, secrets, money and payments decides what is sensitive.
                              # A list of globs says where those live, e.g. [src/auth/, "**/payments/**", ".env*"]: a change
                              # there goes through /build and the council whatever its wording, a change elsewhere does not.
                              # [] = nothing here is sensitive. Read like .gitignore: `auth/` and `.env*` in every folder,
                              # `src/auth/` from the root, each with everything below it; `*` also crosses folders
  generated_check: ""         # rebuilds generated files, fails when the tree changed: workers run it before ready
  verify_affected: ""         # `<cmd> <changed paths>`: the tests that cover them; an orchestrated worker's gate instead of verify_command
  worker_model: claude-sonnet-5-6
  reviewer_model: claude-opus-5-6
  advisor_model: claude-fable-5-2   # challenges the spec before the gate, decides on the council, answers or decides a worker's `[question]`; "" = off
  worker_provider: claude     # who implements: claude | codex (`prepare '<title>' codex` for one start)
  reviewer_provider: other    # who reviews: other (never the provider that wrote the pull request) | claude | codex
  codex_model: gpt-6.3-astra  # the model of a Codex worker or reviewer session
  max_turns: 200
  max_budget_usd: 25          # --max-budget-usd of one Claude Code session (worker, reviewer or advisor); not Codex
  run_max_sessions:           # the sessions one run may start, all roles together; empty = no ceiling (#441)
  run_max_usd:                # what one run's sessions may cost in all; a session without a cost figure counts with max_budget_usd
  worker_timeout_min: 90
  reviewer_timeout_min: 30
  advisor_timeout_min: 15     # the advisor's one session on a worker's `[question]`
  serial_review_rounds: 2     # fresh reviews per issue and run
  serial_check_wait_min: 30   # how long it waits for required_checks on a head
  verify_main: ""             # what the integration branch's own check is, named to /build and the reviewer
  review_tests: affected      # reviewer runs affected tests when CI ran the full suite green | full
  followups: polish           # reviewer follow-ups: own milestone `polish`, built by a later run | same
  design: true                # impeccable: PRODUCT.md/DESIGN.md at the gate, audit and critique of UI PRs
  humanize: true              # the humanizer (claude.ai account plugin) on user-facing text: workers, reviewer, /ship notes
  code_review: off            # off | flagged: the advisor marks risky issues `Deep review:`, their reviewer runs /code-review high (trial, #300); quote it or not, `off` works
  ui_paths: ["**/*.html", "**/*.css", "**/*.tsx", "…"]   # what counts as UI for `design`
  try_it: ""                  # how to run the result; named at the gate and in the report
  preflight_data_paths: ["site/data/", "data/"]            # /build preflight (#255): where data files live ...
  preflight_builder_globs: ["pipeline/builders/*.py"]      # ... the builders that may write them ...
  preflight_test_paths: ["tests", "pipeline/tests", "functions/test"]   # ... the tests it searches for removed text
  preflight_ignore: []        # data files rebuilt as a side effect (a search index): no builder or ripple check
  contract_generated: []      # globs by family that a generator owns: where the preflight lets a data change ripple into
  allow_main_deploy: false    # a push to the integration branch deploys: bin/kit-update commits nothing there unattended
```

**Retired keys.** Keys of the removed dispatcher in a repository's `build:` block are ignored: `sync.py`
prints one warning line naming them, and the repository should delete them at its next change. The list
is `RETIRED_BUILD_KEYS` in `sync.py`, and CHANGELOG 1.59.0 has it too. A key that never existed is still
refused. A sync also deletes the files the removed parts rendered (`RETIRED` in `sync.py`); `--check`
lists them as "retired, delete".

## Where things live

| | |
|---|---|
| `.ship-kit.yml` → `build:` | the configuration above |
| `scripts/build_serial.py`, `scripts/build_preflight.py`, `scripts/build_scope.py` | the loop, preflight and approval checks |
| `scripts/build_boundary.py`, `scripts/build_home.py`, `scripts/build_broker.py`, `scripts/build_session.py` | what a session can reach: the file boundary, its own checkout and provider folder, GitHub through the loop's list ([credentials](build-credentials.md)) |
| `.claude/skills/{build,issue,review}` | the instructions of the three model roles |
| `docs/prd/<slug>.md` | the spec, committed before the first worker starts |
| `.build/` | local scratch: `lock`, `logs/` (one log per session), `home/` (a session's provider folder while it runs) |
| `.claude/worktrees/serial` | the loop's one build checkout (`.claude/worktrees/build` is the routed controller's) |
| `~/.cache/claude-build/<repo>` | the build's own caches and temp folders |
| `~/.local/state/claude-build/<repo>/timing.jsonl` | how long each phase of each run took, written by `scripts/build_timing.py` |
| `~/.local/state/claude-build/reports/` | the weekly report of all builds on the machine (`bin/kit-report --write`): one file per date and `latest.md` |

Follow a build: `journalctl -u claude-build-serial@<repo> -f`.

### The weekly report

`~/repos/ship-kit/bin/kit-report` prints what the builds on the machine did in the last seven days (#409). It
reads the timing records above, the repositories under `~/repos` that hold a `.ship-kit.yml`, and GitHub with
`gh api` (GET only). It changes no repository, sends nothing and posts nothing: the report names private
repositories, so it stays on the machine. The parts:

| Part | What it says | Read from |
|---|---|---|
| Per repository | runs, issues merged and blocked, releases | the timing record; the repository's releases |
| Per lane | the median machine time and the median wait for the owner, for direct, planned and sensitive runs | the timing record; the approved plan at `refs/ship-kit/approved/<n>` |
| Decided without the owner | each decision of the advisor that the build counted, with its text and link | the build's confirming comment on the issue, and the `[decision]` it links |
| Kit version and open sync pull requests | the kit each checkout is stamped with, and its open `chore/ship-kit-…` pull requests | `CLAUDE.md`; the repository's open pull requests |
| The three longest waits | how long, and what for: the owner's `go`, a block, an earlier run of the same plan | the timing record |

- **What counts.** A merge, a block and a release count by when they happened. An issue that blocked and was
  merged later in the same days is counted as merged. A run is in the report when one of its steps lies in the
  window, with its whole machine time and its whole wait, so a run across the report's moment is in two reports.
- **The lane of a run.** Direct when no recorded `go` names one of its issues. Otherwise planned, or sensitive
  when the approved plan's risks name one of the two subjects (money, authentication and secrets) or a path
  on the repository's list (`build.sensitive_paths`). A plan the council saw for its size or on the advisor's
  word is planned, as the lane rule says. A plan whose approval
  the checkout cannot show counts as planned. An issue of a plan that is built by a direct run later still
  counts as planned: the record says which plan named an issue, not how a run was started.
- **A decision.** Listed when the build confirmed it in these days (its comment that begins `The build goes on
  with the advisor's [decision]`), and only from comments of an account that may write to the repository, as
  the build itself reads them. Of an issue's comments the 100 first changed in these days are read.
- **A wait.** Counted when a run ends it, and named after the issue it began with. An issue that is still
  blocked when the report is made is not among the waits.
- **No record.** A kit older than 1.75.0 writes no timing record. Such a repository is named, with `no record`
  in place of its counts, since a build there cannot be counted.
- **GitHub does not answer.** The part says `not read` with the reason, and the rest is printed. After a
  question that ran out of time no further one is asked.
- **A week without a recorded run** prints one line. The command ends with 0, or with 2 on a wrong argument.
- **Options.** `--days <n>` for another window, `--offline` to leave GitHub out, `--write` to keep the report
  as `~/.local/state/claude-build/reports/<date>.md` and `latest.md` (mode 0600) as well as printing it.
- **Weekly.** A user timer runs `bin/kit-report --write` every Monday; its two unit files and the command that
  installs them are in [host/](../host/README.md). The owner installs it once. A session asked for the report
  prints `latest.md`, or runs the command for a fresh one.
