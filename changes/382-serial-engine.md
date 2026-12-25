minor
On a host with the unified controller the owner can give single repositories back to the serial loop.

### Added

- `~/.config/claude-build/serial-engine`: one repository folder per line. A listed repository starts the
  serial loop although `~/.sekond-build/unified` exists; every other start check stays. The file counts only
  as a regular file of the owner that nobody else can write. No build session can reach it, and nothing in
  the kit writes it.
- `python3 scripts/build_isolation.py engine` prints `serial` or `unified` for the repository. `/build`
  asks it before it plans.

### Changed

- The serial loop and the controller take the same `.build/lock`, so one repository never has two builds at
  once. The routed start stays refused on a host with the marker.
