# PRD: the engine is installed once on the build machine (#407)

Written against kit 1.77.0. Owner decision of 2026-12-26: the engine is installed once. This document
says what moves out of the repositories, what stays, and in which order.

## Goal

A fix in the build loop is live on the build machine with one command, for every repository at once.
A repository keeps only what belongs to it or what must run where no engine is installed.

What the goal does not promise: four modules of the loop are also part of the standalone path and stay
rendered (see below). A fix in one of them is live on the build machine at once, and a sync pull request
still follows, to refresh the copy the other machines use.

## Current behaviour

- `sync.py` renders 33 scripts from `templates/scripts/` into every repository's `scripts/`, with six
  skills, one hook, the workflows and the issue templates. `bin/kit-update` opens one sync pull request
  per repository and release; the owner merges it and fast-forwards the checkout.
- The build's unit is one template for all repositories. It starts `scripts/build_serial.py` of the
  repository's main checkout. Each repository's own `build_isolation.py` pins that exact command and the
  unit's protections (`validate`, `validate_private_child`), and the build skill runs its `check` and
  `prepare` before every start.
- The loop finds its repository by its own place: `ROOT = Path(__file__).resolve().parent.parent` in
  `build_serial.py`, `build_isolation.py` and `standalone_review.py`. `helper()` loads sibling modules
  from `ROOT / "scripts"`.
- Four of the build's scripts carry values written in at sync: the build block as JSON
  (`@@BUILD_JSON@@`), the repository's name, the integration branch and the project name. A change to the
  build block in `.ship-kit.yml` reaches the loop only through a reviewed sync pull request.
- The build skill, the rendered `docs/agents/issue-tracker.md` and `standalone_review.py` name the
  build's scripts by the repository's path (`python3 scripts/build_preflight.py …`,
  `scripts/build_session.py wrote`).
- Every sync writes the kit version into the repository: into `CLAUDE.md`, into `AGENTS.md` where Codex
  is a client, and into `.gitattributes`. So every release changes every repository.
- The session boundary opens `.git` and `.build/shim` of the main checkout to a session, and nothing
  else of it.
- The unit, its polkit rule and the init script live in the owner's private configuration. The kit's
  `host/` folder holds the weekly report's timer only.

## Change

### What leaves the repositories

The modules that only the loop on the build machine runs. They are installed once per kit version in
one folder of the build machine:

`build_serial`, `build_session`, `build_isolation`, `build_boundary`, `build_broker`, `build_home`,
`build_claude`, `build_advisor`, `build_preflight`, `build_timing`, the new `kit_config` (below), and
`build_ceiling` once #441 has landed.

The routed controller's modules (`build_access`, `build_challenge`, `build_client`, `build_codex`,
`build_contract`, `build_remote`, `build_role`, `build_routed`, `build_routing`) are deleted by #406 and
are no part of this work. Everything below except the first step waits for #406.

### What stays in the repositories, and why

- **What runs outside the build machine.** GitHub runs `check_commit.py` and the `release_*.py` scripts
  with `smoke_check.py`; `/ship` runs `release_candidate.py` on whatever machine the owner is at;
  `check_commit.py` is a local git hook; `sync_labels.py` and the hook's test belong to the repository's
  own set-up. They stay rendered. A release is approved as an exact tree, and a script fetched at a tag
  would change what a release runs without changing that tree.
- **What `/issue` needs on a machine without the engine:** `standalone_review.py` and the four modules it
  imports at its top, `build_provider`, `build_review`, `build_risk` and `build_scope`. It imports
  `build_session` and `build_isolation` inside two functions and goes on without them (Claude reviews, no
  record is asked). After this work that is the normal case on every machine without an engine, and it
  gets a test of its own.
- **The skills.** They stay rendered in this work. Three reasons: they are rendered per repository
  (`@@IF release_on_merge@@` and others), `/issue`, `/ship`, `/status` and `/triage` run where no engine
  is, and Claude Code lets a personal skill win over a project skill of the same name, so a copy installed
  for the user would shadow every repository's own. Whether the skills move is decided with #408, which
  settles the channel that would deliver them to every machine.
- `.ship-kit.yml`, the workflows, the issue and pull request templates, `docs/agents/` and the verify
  skill, as the issue says.
- **One new file, `scripts/engine.py`,** the way from the repository to the engine (below).

### Deviations from #407

1. The issue's first "Done when" box says "no build script of its own". A repository keeps the scripts
   above; the box becomes "none of the engine's modules".
2. The skills do not move in this work.
3. A fix in `build_provider`, `build_review`, `build_risk` or `build_scope` still opens a sync pull
   request, although the build machine has it at once.

### One way from the repository to the engine

The five modules of the standalone path exist twice afterwards: rendered in the repository and installed
with the engine. The skills still have to start engine modules. Both go through one rule: **the copy the
build uses.**

- `scripts/engine.py <module> [arguments]` is rendered into every repository and is the only form the
  skills, `docs/agents/issue-tracker.md` and `standalone_review.py` use for an engine module
  (`python3 scripts/engine.py build_preflight consult …`). It starts the module from
  1. the engine folder the loop handed to the session in its environment, when there is one;
  2. else the engine folder the installed unit starts from, when the unit starts one;
  3. else, while the repository still holds the module (before step 5), the copy in the caller's own
     checkout;
  4. else it ends with one line: this machine has no build engine, and `/build` runs on the build machine.
- Cases 1 and 2 are about an engine folder only. A unit that still starts the repository's script (before
  the owner's install) is case 3: a session runs the copy of its own checkout, as it does today, and
  nothing is started at a path the boundary does not open.
- An engine that is named and cannot be used (a link that points nowhere, a module that is missing) ends
  the call with one line. It never falls through to the repository's copy: an older copy would then run
  next to a unit that starts the engine.
- `standalone_review.py` begins with the same question and hands over to the engine's copy in cases 1
  and 2. A copy that already runs from the folder the question names does not hand over again. So the
  hand-over of a standalone change and the loop that takes it are always one version (#446 closed the
  gaps between the two; two versions would open them again). Without an engine there is no hand-over,
  and the repository's copy only has to agree with itself.
- Every start from the engine folder writes no bytecode (`python3 -B`, in the unit's command and in the
  launcher), so the folder holds what was installed and nothing else.
- Three phases, one test each in `tests/test_engine_launcher.py`: the old unit; the new unit with the
  modules still rendered; the new unit without them.
- `scripts/engine.py` joins the files whose change sends a standalone review to the full build path
  (`standalone_review.py`, next to `scripts/build_*.py`).
- A test fails when a rendered file names a `scripts/<name>.py` that the sync does not render.

### The engine folder

- `~/.local/share/ship-kit/engine/<version>/` holds the modules, a `VERSION` file and a list of their
  hashes. `~/.local/share/ship-kit/engine/current` is a link to one version.
- `bin/kit-update` installs the kit's version when it is not there and moves the link in one rename.
  `bin/kit-update --engine <version>` moves the link to a version that is installed: the way back, one
  command.
- The unit starts `…/engine/current/build_serial.py`. The loop resolves its own real path once at its
  start, loads every sibling module and starts every child script from that folder, and writes the
  version into its run record (`.build/current-run.json`). A link that moves during a run changes nothing
  for that run.
- The loop's start compares the folder with its list of hashes and refuses a folder that differs, with an
  exit code of its own and the name of the file. A file the list does not name counts as a difference, a
  `__pycache__` folder included: nothing writes one there (above), so one that appears was put there.
- `bin/kit-update` keeps the three newest versions and removes no version that the run record of a
  running unit names.
- The folder is the owner's (same uid as the build). Inside the unit it is read-only (`ReadOnlyPaths=`),
  and the session boundary binds it read-only, so no build session can change the engine that judges it.
  Outside the unit nothing stops the owner's own sessions from writing there, which the hash check then
  reports; a separate uid stays out of scope (#268).

### Configuration is read when a run starts

- A new module, `templates/scripts/kit_config.py`, holds the build side of what `sync.py` does today with
  `.ship-kit.yml`: the build block's defaults, its refusals and the derived names. `sync.py` loads it
  from `templates/scripts/`, as it loads `release_deploy.py` for the release rules today; there is no
  second parser. The release
  settings and their rules stay in `sync.py`.
- The engine's modules read the committed `.ship-kit.yml` of the main checkout once at the start
  (`git show HEAD:.ship-kit.yml`), and the start is refused when the working file differs from it. An
  uncommitted edit steers no run.
- A session cannot open that file: the boundary shows it `.git` and `.build/shim` of the main checkout
  only. The loop hands its sessions the values next to the engine folder, in the environment: the
  repository's name, the integration branch and the build block as the loop read them. The engine's copy
  of `standalone_review.py worker` takes them from there. A session that changes them fools its own
  child processes and nothing else: the loop judges with its own.
- The scripts that stay rendered keep their rendered values. A machine without the engine has neither
  `kit_config.py` nor a promise of PyYAML, and `/issue` must work there as it does today. The five
  modules of the standalone path take the environment's values when the loop gave them, else a rendered
  value where the file carries one, else the committed file (the engine's copy in the owner's own
  session).
- The preflight reports a system Python without PyYAML as a problem from the step that introduces the
  read (step 2); the engine's install checks it again.

### The guard of `.ship-kit.yml`

Today a reviewed sync pull request stands between an edit of the build block and the loop. That review
goes away, and the file is not harmless: `build.boundary_read` opens paths to a session,
`sensitive_paths`, `required_checks` and `reviewer_provider` decide what is reviewed and by whom. Two
rules, as for workflow files:

- **A direct run never pushes the file,** named or not, and the lane says `planned` for an issue that
  names it. `build_scope.refused` does not hand over a standalone pull request that changes it (the
  standalone review already sends such a change to the full build path).
- **A planned run pushes it only when the approved issue names it on its `Files:` line,** the rule of
  `unapproved_workflows` in `build_session.py`.
- Both are asked of a head the loop finds already pushed (`screened`).

Places: `build_session.py` (`WORKFLOWS`, `unapproved_workflows`), `build_risk.py` (the lane's list),
`build_scope.py` (`refused`).

### The stamp and the sync pull request

- The stamp comes to mean: the kit version the repository's own files were last rendered from. It is
  written in three files (`CLAUDE.md`, `AGENTS.md`, `.gitattributes`); `sync.py --check` ignores it in all
  three, and a sync writes it only when another rendered file changes. `bin/kit-update` opens a pull
  request only then. A release that changes no rendered file opens none.
- Each engine version names the oldest stamp it works with. The loop's start and the preflight refuse an
  older repository with one line that names `bin/kit-update <repo>`. For a repository below that stamp
  `bin/kit-update` opens the pull request also when only the stamp would change, so the refusal always has
  a way out.
- `bin/kit-status` prints the engine line once (installed versions, the current one, the kit checkout's,
  what the unit starts) and per repository the stamp, whether its own files match, and whether it accepts
  the unit that starts the engine.

### The host files

- `host/` gets the unit, the polkit rule, the init script and one installer, with placeholders for the
  user, the home folder, the user's id and the kit's checkout. The repositories stay in `repos` below the
  home folder, as `validate` requires. The installer fills the placeholders in and is run by the owner with
  root rights; nothing in the kit runs it. Root installs what the kit's checkout holds, so the unit keeps
  that checkout read-only for a build.
- In step 1 the template is the unit as it runs today, with the protections `validate` requires today. A
  test renders it and feeds it to `validate`, so the template and the check cannot drift; another fails on
  a host name, an address or a home path in any file under `host/`. `validate` does not change in step 1.
- In step 4 the list of folders a build must not see moves to a file of the owner on the host, because it
  names what else lives on a machine. The installer writes a drop-in from it, and `validate` requires the
  kit's own protections and every entry of that file: one source, and a missing drop-in is refused.
- A missing file is no empty list. With a unit that starts the engine, `validate` refuses a host without
  the file, so today's protection is never lost without a word; an owner who hides nothing keeps an empty
  file. With the old unit `validate` asks what it asks today, because a repository may hold step 4's
  `validate` before the owner's install.

### The switch of the unit

The unit is one template, and every repository's `validate` pins its command. So the switch has an
order:

1. One release (step 3) whose `validate` and `validate_private_child` accept exactly two commands: the
   repository's `scripts/build_serial.py` and the engine's `current/build_serial.py`.
2. The owner installs the new unit only when every repository that builds has merged that release.
   `bin/kit-status` says so per repository, and the installer refuses while one has not.
3. A later release (step 5) drops the first command. `bin/kit-update` holds that release back while the
   installed unit still starts the repository's script, as the installer holds the unit back the other
   way round: a repository that lost its `build_serial.py` would have nothing for the old unit to start.

Before the switch every repository builds with its own rendered scripts. After it every start runs the
engine: a repository that merged the release of step 3 builds, and one that did not is refused at its
start. Its own `check` is the one already rendered there and says `unexpected build command`; where
somebody starts the unit without `check`, the engine's start refuses by the oldest stamp and names
`bin/kit-update`. Nothing builds half way.

## Data

- New on the build machine: the engine folder with one folder per version, and the owner's file of hidden
  folders. `.build/current-run.json` gains the engine's version. Nothing existing is migrated.
- In the repositories: `scripts/engine.py` arrives with step 3; the engine's modules are deleted by the
  sync of step 5 (they join the retired files).

## Non-goals

- Moving the skills (see above; #408).
- A separate uid for the build (#268), or a root-owned engine folder: every update would need the owner's
  root rights.
- Installing the engine on machines that only write standalone changes.
- Changing what a run does. Every step leaves the loop's behaviour as it is.

## Must not break

- `tests/test_build_serial.py`, `tests/test_build_provider.py`, `tests/test_standalone_review.py` and
  `tests/test_standalone_handover.py` stay green without a change to what they expect of a run.
- Expectations that change by design, and where: `tests/test_isolation.py` (the pinned command, steps 3
  and 5; the hidden folders, step 4), `tests/test_kit_status.py` (the engine lines, step 3; the stamp,
  step 5), `tests/test_sync.py` (the stamp and the retired files, step 5), `tests/test_build_boundary.py`
  (the engine folder bound read-only, step 4).
- `/issue` on a machine without an engine.
- Every repository that builds today builds after each step's release, in the order of "The switch of the
  unit".

## Steps

One pull request and one release each, in this order. Step 1 needs neither #406 nor the owner.

1. **Host files.** `host/` with the unit as it runs today, the rule, the init script, the installer and
   the two tests. First commit already with placeholders, because the kit's history is public. The owner
   may replace the private files by the kit's at any time; nothing waits for it.
2. **Configuration at the start.** `kit_config.py`, rendered into every repository for now; the loop and
   `build_isolation.py` read the committed file; the values reach a session in its environment; the guard
   of `.ship-kit.yml`; PyYAML in the preflight. The existing suite proves this step.
3. **Engine folder and the way to it.** Install, link, way back, the hash check, the version in the run
   record, the `kit-status` lines, scripts that take their repository from the working directory,
   `scripts/engine.py` and its use in the skills, in `docs/agents/issue-tracker.md` and in
   `standalone_review.py`, and a `validate` that accepts both commands. Tested under a stand-in home
   folder. The unit still starts the repository's script, so `scripts/engine.py` runs the repository's
   copies.
4. **The unit switch.** The unit template starts the engine, the folder is read-only inside the unit and
   the boundary, the hidden folders come from the owner's file. The owner installs the unit when
   `bin/kit-status` shows every building repository on step 3's release; a watched run on the test
   repository follows.
5. **Sync stops rendering the engine's modules.** They join the retired files a sync deletes, `validate`
   pins the engine's command only, the stamp rule changes, `bin/kit-update` opens no pull request for a
   release that changes no rendered file. `bin/kit-update` rolls this release out only where the unit
   starts the engine. Rolled out to the test repository first, then to the others.

## Acceptance criteria

Taken from #407 (the first reworded, see "Deviations"), then what is new here.

- A repository whose `scripts/` holds none of the engine's modules builds one issue on the test
  repository. Check: `ls scripts/build_serial.py` fails there and the run's summary says 1 merged.
- A kit release that changes no rendered file opens no sync pull request. Check: a test runs
  `bin/kit-update` against a stand-in kit one version on and finds no pull request.
- `bin/kit-status` names the engine version of the host once and per repository only what the
  repository holds. Check: `python3 -m pytest -q tests/test_kit_status.py`.
- Moving the link back is one command, tried once on the build machine:
  `bin/kit-update --engine <previous>`, then `bin/kit-status`.
- A build session's attempt to write into the engine folder fails. Check:
  `python3 -m pytest -q tests/test_build_boundary.py`, and once in the watched run.
- `host/` holds the unit, the rule, the init script and one install command. Check:
  `python3 -m pytest -q tests/test_host_files.py` (the unit passes `validate`; no host name, address or
  home path).
- The roll-out went to the test repository first. Check: `bin/kit-status <test repository>` after its
  watched run, before `bin/kit-update` names another repository.
- An edit of the build block reaches the next run without a sync, and an uncommitted edit refuses the
  start. Check: `python3 -m pytest -q tests/test_run_config.py` (a loop test changes
  `serial_review_rounds` in the committed `.ship-kit.yml` between two runs; another edits the file
  without a commit).
- The guard of `.ship-kit.yml`. Check: `python3 -m pytest -q tests/test_config_guard.py`: a direct run
  (never pushed, lane `planned`), a planned run (pushed only when the approved issue names it), and a head
  found already pushed.
- `worker` runs from the engine inside the boundary with the loop's values. Check:
  `python3 -m pytest -q tests/test_build_boundary.py`, with the stand-in session.
- The launcher runs the copy the build uses in each of the three phases, stops at an engine it cannot use
  and never hands over twice. Check: `python3 -m pytest -q tests/test_engine_launcher.py`.
- `/issue` works without an engine. Check: `python3 -m pytest -q tests/test_standalone_review.py`, with
  the test that removes `build_session` and `build_isolation`.
- A repository below the engine's oldest stamp is refused with the line that names `bin/kit-update`, and
  `bin/kit-update` opens its pull request. Check: `python3 -m pytest -q tests/test_engine_install.py`.
- `bin/kit-update` holds step 5's release back while the unit starts the repository's script, and the
  installer refuses while a building repository is below step 3's release. Check: the same file.
- A host without the file of hidden folders is refused once the unit starts the engine. Check:
  `python3 -m pytest -q tests/test_isolation.py`.
- No rendered file names a script the sync does not render. Check: `python3 -m pytest -q tests/test_sync.py`.

Waiting for the owner: the install of the unit and the file of hidden folders (step 4), and the merges
of the sync pull requests in the product repositories (steps 2 to 5; step 4's changes modules that are
still rendered then).

## Modules expected to change

`sync.py`, `bin/kit-update`, `bin/kit-status`, `templates/scripts/kit_config.py` (new),
`templates/scripts/engine.py` (new), `build_serial.py`, `build_isolation.py`, `build_session.py`,
`build_boundary.py`, `build_preflight.py`, `build_risk.py`, `build_scope.py`, `standalone_review.py`, the
build skill and `docs/agents/issue-tracker.md` (the commands they name), `host/`,
`docs/build-system.md`, `README.md`.

## Open questions

None for the steps above. One decision is the owner's and is taken here as recommended: the skills stay
in the repositories until #408.
