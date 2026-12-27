# Host files

What the build machine itself needs from the kit. Nothing here is rendered into a repository, and nothing
here is installed by a sync: the owner installs it once, by hand.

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
