# Host files

What the build machine itself needs from the kit. Nothing here is rendered into a repository, and nothing
here is installed by a sync: the owner installs it once, by hand.

| File | What it is |
|---|---|
| `claude-build-serial@.service` | The unit a build runs in, one instance per repository. A template: the installer fills in the account, its home folder, its uid and the kit's checkout. |
| `50-claude-build-serial.rules` | The polkit rule that lets that account start, stop and restart those units without sudo. |
| `claude-build-init` | Process 1 of a build: it starts the loop, reaps what the build leaves behind and ends with the loop's status. |
| `install-build-unit` | Installs the three files above. Needs root. |
| `kit-report.service`, `kit-report.timer` | The weekly report. Installed without root. |

## The build's unit

A build runs in the system unit `claude-build-serial@<repo>.service`, as the account that owns the
repositories under `~/repos`. The unit hides Docker, the container runtimes, `~/server`, the account's user
manager, `~/.ssh` and the other processes of the account from the build, and limits its memory and its
tasks. The comments in the unit file say what each line is for and what the unit does not protect against.
Every repository checks the installed unit before a build starts (`scripts/build_isolation.py`) and refuses
one that lacks a protection.

Install or update it, from the account the builds run as, with the kit at `~/repos/ship-kit` on a current
`main`:

```
sudo ~/repos/ship-kit/host/install-build-unit
```

The installer needs systemd 257 or newer and polkit. It refuses while a build runs, and when the checkout is
not the published kit: on `main`, at `origin/main`, with no changed tracked file. It does not fetch, so pull
first. It then writes three root-owned files, with the content `origin/main` holds, and has systemd read
them:

```
/usr/local/libexec/claude-build-init
/etc/systemd/system/claude-build-serial@.service
/etc/polkit-1/rules.d/50-claude-build-serial.rules
```

If a step fails after the first file is written, the installer says which files are installed and what to
do. Start no build until it has run through: the check before a build does not notice every half-done
install.

Root installs what this checkout holds, so the unit keeps the checkout read-only for a build. That also means
the kit's own checkout cannot be built in this unit. Nothing in the kit runs the installer, and a sync never
does: after a release that changes one of the three files, the owner runs the command again.

The unit expects, per repository, the file `~/.config/claude-build/<repo>.env` with the milestone
(`MILESTONE="..."`); the build skill writes it. A repository that needs more memory than the default gets a
drop-in `/etc/systemd/system/claude-build-serial@<repo>.service.d/memory.conf` with `[Service]` and
`MemoryMax=`, not a higher default.

Remove it with the rule first: `sudo rm /etc/polkit-1/rules.d/50-claude-build-serial.rules
/etc/systemd/system/claude-build-serial@.service /usr/local/libexec/claude-build-init`, then
`sudo systemctl daemon-reload`.

## The weekly report

`bin/kit-report` prints what the builds on this machine did in the last seven days. The timer runs it every
Monday at 06:40 local time (or at the next start when the machine was off) and keeps the report in
`~/.local/state/claude-build/reports/`: one file per date and `latest.md`. It changes no repository and posts
nothing: the report names private repositories.

Install, as the account that runs the builds, with the kit at `~/repos/ship-kit`:

```
install -m 0644 -D -t ~/.config/systemd/user ~/repos/ship-kit/host/kit-report.service ~/repos/ship-kit/host/kit-report.timer
systemctl --user daemon-reload
systemctl --user enable --now kit-report.timer
```

The timer runs without a login session only when lingering is on for the account (`loginctl show-user "$USER"
-p Linger`; `sudo loginctl enable-linger "$USER"` turns it on).

Read the last report with `cat ~/.local/state/claude-build/reports/latest.md`, or print a fresh one with
`~/repos/ship-kit/bin/kit-report`. Remove it again with `systemctl --user disable --now kit-report.timer` and
by deleting the two files from `~/.config/systemd/user`.
