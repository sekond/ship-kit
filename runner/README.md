# Self-hosted runners

GitHub refuses Actions jobs on the sekond account when its hosted minutes run out (since
20 October 2026 every job fails in seconds with a billing annotation). Every workflow job in
a kit repository except Issue link (always `ubuntu-latest`, so a seconds-long check never queues
behind the test suite) reads `runs-on: ${{ vars.RUNNER || 'ubuntu-latest' }}`, so one repository
variable moves its jobs onto self-hosted runners. Deleting the variable moves them back to
GitHub's runners.

## Where they run today: the homeserver

WSL on the owner's PC is no longer available. The runners run on the homeserver (Ubuntu VM) as
systemd services, one per repository, under the same two Linux users and labels as before:

| Area | Linux user | Label (`RUNNER` value) | Runners (2026-11-24) |
|---|---|---|---|
| work | `ghrunner` | `pc-work` | `wattlas-homeserver-1`, `ship-kit-homeserver-1` |
| private | `ghrunner-private` | `pc-private` | `sekond-homeserver-1` |

A personal account cannot register one runner for all its repositories, so each repository
gets its own instance in `/home/<user>/<slug>-<n>` (homes are `0750`; neither user has sudo).
The homeserver already has Chromium's system libraries for Playwright steps.

`setup-runner.sh` is WSL-only (it exits on a non-WSL kernel), so a new repository is registered
by hand on the homeserver. The owner runs, with `NAME` the repository and `USER`/`LABEL` from
the table:

```bash
TOKEN=$(gh api -X POST repos/sekond/NAME/actions/runners/registration-token -q .token)
sudo -H -u USER bash -c "set -e; mkdir -p ~/NAME-1 && cd ~/NAME-1 && curl -fsSLo r.tgz https://github.com/actions/runner/releases/download/v2.338.0/actions-runner-linux-x64-2.338.0.tar.gz && echo 'af4b794c1bc41d73d40535e3fe092a39f9679cd8d965954c2aca25a05ca41d32  r.tgz' | sha256sum -c && tar xzf r.tgz && rm r.tgz && ./config.sh --unattended --replace --url https://github.com/sekond/NAME --token $TOKEN --name NAME-homeserver-1 --labels LABEL --work _work"
sudo bash -c 'cd /home/USER/NAME-1 && ./svc.sh install USER && ./svc.sh start'
gh variable set RUNNER --body LABEL --repo sekond/NAME
gh api repos/sekond/NAME/actions/runners -q '.runners[] | "\(.name) \(.status)"'   # → NAME-homeserver-1 online
```

Version and SHA-256 are the pins in `setup-runner.sh`; the runner updates itself after it
registers. Workflows set `TMPDIR` under the runner's own directory, never `/tmp` (a small RAM
disk on the homeserver shared with every session).

The rest of this file describes the earlier setup on the owner's PC in WSL2 and is kept for
reference only.

## Legacy: runners on the owner's PC (WSL2)

| Area | Linux user | Label (`RUNNER` value) | Repositories |
|---|---|---|---|
| work | `ghrunner` | `pc-work` | Wattlas, ship-kit |
| private | `ghrunner-private` | `pc-private` | sekond, StockScore |

### Once per PC

1. In PowerShell as administrator: `wsl --install -d Ubuntu-24.04`, then reboot and create the
   Linux user Ubuntu asks for.
2. Cap WSL's memory (PowerShell, not as administrator):
   `Set-Content "$env:USERPROFILE\.wslconfig" "[wsl2]`nmemory=4GB"`
3. Keep WSL running, since it stops a distribution that nothing holds open:

   ```powershell
   $a = New-ScheduledTaskAction -Execute "conhost.exe" -Argument "--headless wsl.exe -d Ubuntu-24.04 --exec sleep infinity"
   $t = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
   $s = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
   Register-ScheduledTask -TaskName "Wattlas runner keep-alive" -Action $a -Trigger $t -Settings $s
   ```

4. The PC must not sleep on mains power: `powercfg /change standby-timeout-ac 0`.

### Once per repository

From a checkout of this kit, in PowerShell:

```powershell
& .\runner\register-runner.ps1 -Repo sekond/NAME -Area work
gh variable set RUNNER --body pc-work --repo sekond/NAME
```

The first run on a fresh distribution writes `/etc/wsl.conf` and stops: run `wsl --shutdown`
and the same command again. `-Instances 2` gives a repository two runners, so a long job does
not hold up a pull request's checks. `-Docker` gives that area's user rootless Docker, for
workflows that build images locally; the `docker` group would be root-equivalent.

The wrapper fetches a one-hour registration token with `gh` and pipes it into
`setup-runner.sh`; the token is never shown or stored. The script is idempotent, so running it
again repairs a broken instance.

A workflow step that needs root (`sudo`, `apt-get`, `playwright install-deps`) cannot run on
these runners. Guard it with `if: runner.environment == 'github-hosted'` and install what it
installs in `setup-runner.sh` instead.

## When something is wrong (both setups)

- **A job stays Queued:** the runners are offline. On the homeserver: `systemctl status 'actions.runner.*'`
  (on the legacy PC setup, also check that the PC is awake and the keep-alive task is running).
- **Logs:** `journalctl -u 'actions.runner.*' -f`.
- **Disk:** workspaces live under `/home/<user>/<repo>-<n>/_work`; deleting `_work` while that
  runner is stopped is safe.
- **Re-registering:** remove the runner on GitHub, delete `/home/<user>/<repo>-<n>` after
  `sudo ./svc.sh uninstall` in it, and run the wrapper again.
