minor
**The kit builds with one engine (#406).** The unified controller's path is out of the kit: the serial loop is
the only way a repository is built, and nothing rendered asks which engine a host uses.

### Removed

- The routed scripts: `scripts/build_access.py`, `build_challenge.py`, `build_client.py`, `build_codex.py`,
  `build_contract.py`, `build_remote.py`, `build_role.py`, `build_routed.py` and `build_routing.py`. A sync
  deletes them from a repository. With the request adapter in `build_claude.py` that only they used,
  `scripts/build_*.py` goes from 7,874 to about 5,150 lines.
- "Controller selection before planning" in the build skill, `build_isolation.py engine`, the owner's list
  `~/.config/claude-build/serial-engine` (no longer read; the file can be deleted), `build_preflight.py
  --providers`, `route-verify` and `route-pin`, and the "Shared build controller" block in `AGENTS.md`.
- `docs/routed-controller.md`, `build-routing.md`, `build-challenge.md`, `build-contract.md` and
  `build-adapters.md`.

### Changed

- **A host that still has `~/.sekond-build/unified` builds nothing until the owner removes it.** Every start
  refuses with one line that names the file: `build_serial.py` before it loads anything of the project, and
  `build_isolation.py host`, `prepare` and `check`, which `/build` runs before it plans and before it starts
  the unit. Before, a repository on the owner's list was built by the loop next to the controller. Remove the
  marker before this release is rolled out to a build machine that has it: `rm ~/.sekond-build/unified`.
- A start named `ship-kit-v3-…`, the removed client's own name for a routed start, is refused with one line.
  A milestone approved for the routed build needs a new approval with `/build`, as the loop already said.
