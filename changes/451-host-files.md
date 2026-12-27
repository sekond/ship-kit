minor
The build's host files are part of the kit (#451, step 1 of #407). `host/` now holds the unit a build runs
in, its polkit rule, the init script and one installer, as templates that name no machine: the installer
fills in the account, its home folder, its uid and the kit's checkout.

### Added

- `host/claude-build-serial@.service`, `host/50-claude-build-serial.rules` and `host/claude-build-init`:
  the unit as it runs today, with every protection `scripts/build_isolation.py` asks for before a build.
- `sudo host/install-build-unit` installs the three files root-owned, with the content `origin/main` holds,
  and has systemd read them. It refuses on a systemd older than 257, while a build runs, and from a checkout
  that is not on `main` at `origin/main` without changed files. Nothing in the kit runs it, and a sync
  never does.
- The unit keeps the kit's checkout read-only for a build, because root installs what that checkout holds.

Nothing changes for a machine whose unit is already installed: the check before a build is the same, and the
installed unit passes it. Running the installer once moves the unit's source to the kit and adds the
read-only line for the kit's checkout.
