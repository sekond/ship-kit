minor
The serial build runs in claude-config's system unit, which hides Docker, LXD, `~/server`, `~/.ssh`,
the owner's user manager, the `rc` tmux server and the owner's other processes (`PrivatePIDs=`) from every
process the build starts, and refuses sudo (#243). The build still runs as the owner and can write the owner's other files: not a sandbox. In validation 2 a `for` loop
ran `docker --version` past the deny rule `Bash(docker *)`, and builds run as the owner, who is in the
`docker` group. A user unit cannot hide paths on the homeserver (Ubuntu restricts unprivileged user
namespaces through AppArmor, so the user manager skips `InaccessiblePaths=` silently), so the unit is
now a system unit with `User=<owner>` (sekond/claude-config, `sudo bin/install-build-unit.sh`).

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

Install, once per machine, before this reaches a repository: `sudo ~/repos/claude-config/bin/install-build-unit.sh`.
Without it `/build` falls back to `systemd-run --user`, which hides nothing.
