# PRD: the engine is installed once on the build machine (#407)

Written against kit 1.77.0. Owner decision of 2026-12-26: the engine is installed once. This document
says what moves out of the repositories, what stays, and in which order.

## Goal

A fix in the build loop reaches every repository on the build machine with one command and no sync
pull request. A repository keeps only what belongs to it or what must run where no engine is installed.

## Current behaviour

- `sync.py` renders 33 scripts from `templates/scripts/` into every repository's `scripts/`, with six
  skills, one hook, the workflows and the issue templates. `bin/kit-update` opens one sync pull request
  per repository and release; the owner merges it and fast-forwards the checkout.
- The build's unit starts `scripts/build_serial.py` of the repository's main checkout.
  `build_isolation.py` pins that command and the unit's protections (`validate`).
- The loop finds its repository by its own place: `ROOT = Path(__file__).resolve().parent.parent` in
  `build_serial.py`, `build_isolation.py` and `standalone_review.py`. `helper()` loads sibling modules
  from `ROOT / "scripts"`.
- Four of the build's scripts carry values written in at sync: the build block as JSON
  (`@@BUILD_JSON@@`), the repository's name, the integration branch and the project name. A change to the
  build block in `.ship-kit.yml` reaches the loop only through a reviewed sync pull request.
- Every sync stamps the kit version into the repository's `CLAUDE.md`, so every release changes
  every repository.
- The unit, its polkit rule and the init script live in the owner's private configuration. The kit's
  `host/` folder holds the weekly report's timer only.

## Change

### What leaves the repositories

The modules that only the loop on the build machine runs. They are installed once per kit version in
one folder of the build machine:

`build_serial`, `build_session`, `build_isolation`, `build_boundary`, `build_broker`, `build_home`,
`build_claude`, `build_advisor`, `build_preflight`, `build_timing`, and `build_ceiling` once #441 has
landed.

The routed controller's modules (`build_access`, `build_challenge`, `build_client`, `build_codex`,
`build_contract`, `build_remote`, `build_role`, `build_routed`, `build_routing`) are deleted by #406 and
are no part of this work. Everything below except the first step waits for #406.

### What stays in the repositories, and why

- **What GitHub runs:** `check_commit.py`, `release_candidate.py`, `release_deploy.py`,
  `release_merge.py`, `release_milestone.py`, `release_notes.py`, `smoke_check.py`, `sync_labels.py`,
  the branch hook and its test. They stay rendered. A release is approved as an exact tree (`/ship`), and
  a script fetched at a tag would change what a release runs without changing that tree. `check_commit.py`
  is also a local git hook on every machine.
- **What `/issue` needs on a machine without the engine:** `standalone_review.py` and the four modules it
  imports, `build_provider`, `build_review`, `build_risk` and `build_scope`. A standalone change is written
  on the owner's other machines and in cloud sessions, where no engine is installed.
- **The skills.** They stay rendered in this work. Three reasons: they are rendered per repository
  (`@@IF release_on_merge@@` and others), `/issue`, `/ship`, `/status` and `/triage` run where no engine
  is, and Claude Code lets a personal skill win over a project skill of the same name, so a copy installed
  for the user would shadow every repository's own. This departs from the issue's text ("the skills that
  drive them"). Whether the skills move is decided with #408, which settles the channel that would deliver
  them to every machine.
- `.ship-kit.yml`, the workflows, the issue and pull request templates, `docs/agents/` and the verify
  skill, as the issue says.

The five modules of the standalone path exist twice afterwards: rendered in the repository and installed
with the engine. On the build machine only the engine's copy runs: the repository's
`standalone_review.py` begins with one step that hands over to the engine's copy when an engine is
installed. So the hand-over of a standalone change and the loop that takes it are always one version
(#446 closed the gaps between the two; two versions would open them again). On a machine without an
engine there is no hand-over, and the repository's copy only has to agree with itself.

How that step finds the engine: the loop hands the folder it started from to its sessions in one
environment variable, so a worker's `standalone_review.py worker` runs the version of its own run, also
after the link moved. Without the variable (the owner's own session on the build machine) the step takes
the `current` link under the user's home folder. Without either it goes on as the repository's copy.

### The engine folder

- `~/.local/share/ship-kit/engine/<version>/` holds the modules, a `VERSION` file and a list of their
  hashes. `~/.local/share/ship-kit/engine/current` is a link to one version.
- `bin/kit-update` installs the kit's version when it is not there and moves the link in one rename. It
  keeps the three newest versions and never removes one a running unit started from.
  `bin/kit-update --engine <version>` moves the link to a version that is installed: the way back, one
  command.
- The unit starts `…/engine/current/build_serial.py`. The loop resolves its own real path once at its
  start and loads every sibling module and starts every child script from that folder. A link that moves
  during a run changes nothing for that run.
- The folder is the owner's (same uid as the build). Inside the unit it is read-only (`ReadOnlyPaths=`),
  and the session boundary binds it read-only, so no build session can change the engine that judges it.
  Outside the unit nothing stops the owner's own sessions from writing there; a separate uid stays out of
  scope (#268).

### Configuration is read when a run starts

- One module holds what `sync.py` does today with `.ship-kit.yml`: defaults, derived values and every
  refusal. `sync.py` and the engine both use it; there is no second parser.
- The engine's modules read `.ship-kit.yml` of the main checkout once at the start, with the repository's
  name, the integration branch and the build block. Sessions never supply it: a worker's checkout is not
  read.
- The scripts that stay rendered keep their rendered values. A machine without the engine has neither the
  shared module nor a promise of PyYAML, and `/issue` must work there as it does today. The five modules
  of the standalone path therefore take a rendered value where the file carries one and read the file
  where it does not (the engine's copy).
- This removes a review that exists today: an edit of the build block took a sync pull request to reach
  the loop. So `.ship-kit.yml` joins the files a direct run does not push unless the approved issue names
  it, as workflow files do, and a pull request that changes it is never `direct`. The standalone review
  already sends such a change to the full build path.
- The engine needs PyYAML for the system Python. The install checks it and says so.

### The stamp and the sync pull request

- The stamp in `CLAUDE.md` comes to mean: the kit version the repository's own files were last rendered
  from. `sync.py --check` ignores the stamp line, and `bin/kit-update` opens a pull request only when a
  rendered file differs. A release that changes only engine modules opens none.
- Each engine version names the oldest stamp it works with. The loop's start and the preflight refuse an
  older repository with one line that names `bin/kit-update <repo>`.
- `bin/kit-status` prints the engine line once (installed versions, the current one, the kit checkout's)
  and per repository only the stamp and whether its own files match.

### The host files

- `host/` gets the unit, the polkit rule, the init script and one installer, with placeholders for the
  user, the home folder and the repositories' folder. The installer fills them in and is run by the owner
  with root rights; nothing in the kit runs it.
- The list of folders a build must not see names what else lives on a machine. It moves to a file of the
  owner on the host, from which the installer writes a drop-in. `build_isolation.validate` requires the
  kit's own protections and every entry of that file, so there is one source and a missing drop-in is
  refused.
- A test renders the unit and feeds it to `validate`, so the template and the check cannot drift. Another
  fails on a host name, an address or a home path in any file under `host/`.

## Non-goals

- Moving the skills (see above; #408).
- A separate uid for the build (#268), or a root-owned engine folder: every update would need the owner's
  root rights.
- Installing the engine on machines that only write standalone changes.
- Changing what a run does. Every step below leaves the loop's behaviour as it is; the loop's test files
  stay green without edits to their expectations.

## Must not break

- `tests/test_build_serial.py`, `tests/test_build_provider.py`, `tests/test_standalone_review.py`,
  `tests/test_standalone_handover.py`, `tests/test_sync.py`, `tests/test_isolation.py`,
  `tests/test_build_boundary.py`, `tests/test_kit_status.py`.
- A repository on an older stamp keeps building with its own rendered scripts until its sync pull request
  is merged: the unit switch is per host, so the order is repositories first, unit last (step 4).
- `/issue` on a machine without an engine.

## Steps

One pull request each, in this order. Step 1 needs neither #406 nor the owner.

1. **Host files.** `host/` with the unit as it runs today, the rule, the init script, the installer and
   the two tests. First commit already with placeholders, because the kit's history is public.
2. **Configuration at the start.** The shared module; the loop and `build_isolation.py` read
   `.ship-kit.yml` instead of carrying values, and `standalone_review.py` does where it carries none;
   `.ship-kit.yml` on the list of files a direct run does not push unnamed. The scripts are still rendered
   per repository. The existing suite proves this step.
3. **Engine folder.** Install, link, way back, the `kit-status` line, scripts that take their repository
   from the working directory, the hand-over step in `standalone_review.py`. Tested under a stand-in home
   folder. The unit still starts the repository's script.
4. **Unit switch.** The unit starts the engine, read-only inside the unit and the boundary, `validate`
   pins the new command. The owner installs the unit; a watched run on the test repository follows.
5. **Sync stops rendering the engine's modules.** They join the retired files a sync deletes, the stamp
   rule changes, `bin/kit-update` opens no pull request for an engine-only release. Rolled out to the test
   repository first, then to the others.

## Acceptance criteria

Taken from #407, with the first one reworded for what stays.

- A repository whose `scripts/` holds none of the engine's modules builds one issue on the test
  repository. Check: `ls scripts/build_serial.py` fails there and the run's summary says 1 merged.
- A kit release that changes only engine modules opens no sync pull request. Check: `bin/kit-update` on
  such a release prints no pull request for any repository; a test does the same with a stand-in kit.
- `bin/kit-status` names the engine version of the host once and per repository only what the
  repository holds. Check: a test on its output.
- Moving the link back is one command, tried once on the build machine:
  `bin/kit-update --engine <previous>`, then `bin/kit-status`.
- A build session's attempt to write into the engine folder fails. Check: a boundary test with the
  stand-in session, and once in the watched run.
- `host/` holds the unit, the rule, the init script and one install command, and the two tests of step 1
  pass.
- The roll-out went to the test repository first, watched, then to the others.

Waiting for the owner: the install of the unit (steps 1 and 4), the file of hidden folders on the host,
and the merges of the last sync pull requests in the product repositories.

## Modules expected to change

`sync.py`, `bin/kit-update`, `bin/kit-status`, `templates/scripts/build_serial.py`,
`build_isolation.py`, `build_session.py`, `build_boundary.py`, `build_preflight.py`,
`standalone_review.py`, `build_scope.py` (the list of files a direct run does not push), the build skill
(the commands it names), `host/`, `docs/build-system.md`, `README.md`.

## Open questions

None for the steps above. One decision is the owner's and is taken here as recommended: the skills stay
in the repositories until #408.
