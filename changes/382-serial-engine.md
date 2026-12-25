minor
On a host with the unified controller the owner can give single repositories back to the serial loop.

### Added

- `~/.config/claude-build/serial-engine`: one repository folder per line. A listed repository starts the
  serial loop although `~/.sekond-build/unified` exists; every other start check stays. The file counts only
  as a regular file of the owner that nobody else can write (`chmod 600`: with the usual umask a new file
  is group-writable), and the refusal says when it does not. No build session can read or write it, and
  nothing in the kit writes it.
- `python3 scripts/build_isolation.py engine` prints `serial` or `unified` for the repository. `/build`
  asks it before it plans.
- `python3 scripts/build_isolation.py prepare` refuses while another build holds the checkout's
  `.build/lock`, before the unit is started.

### Changed

- The serial loop and the controller take the same `.build/lock`, so one repository never has two builds
  running at once. The lock does not cover an unfinished controller milestone between two of its attempts,
  and a serial run that ends with an error leaves its unit `failed`, which the controller takes as a reason
  to stop on that repository until `sudo systemctl reset-failed claude-build-serial@<repo>`
  (`docs/build-system.md`, "On a host that also has the unified controller").
- A routed start stays refused on a host with the marker, for a listed repository too.
