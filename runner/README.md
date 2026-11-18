# Self-hosted runners on the owner's PC

GitHub refuses Actions jobs on the sekond account when its hosted minutes run out (since
20 October 2026 every job fails in seconds with a billing annotation). Every workflow job in
a kit repository except Issue link (always `ubuntu-latest`, so a seconds-long check never queues
behind the test suite) reads `runs-on: ${{ vars.RUNNER || 'ubuntu-latest' }}`, so one repository
variable moves its jobs onto runners on the owner's PC, inside WSL2 Ubuntu. Deleting the
variable moves them back to GitHub's runners.

A personal account cannot register one runner for all its repositories, so each repository
gets its own runner instances. Work and private repositories never share a Linux user:

| Area | Linux user | Label (`RUNNER` value) | Repositories |
|---|---|---|---|
| work | `ghrunner` | `pc-work` | Wattlas, ship-kit |
| private | `ghrunner-private` | `pc-private` | sekond, StockScore |

Each user's home is `0750`, so a job of one area cannot read the other area's checkouts, tool
caches or credentials. Neither user has sudo. Running Windows programs is off, and the Windows
drives are readable by the owner's own Linux user only.

## Once per PC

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

## Once per repository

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

## When something is wrong

- **A job stays Queued:** the runners are offline. Check that the PC is awake and the
  keep-alive task is running, then in Ubuntu `systemctl status 'actions.runner.*'`.
- **Logs:** `journalctl -u 'actions.runner.*' -f`.
- **Disk:** workspaces live under `/home/<user>/<repo>-<n>/_work`; deleting `_work` while that
  runner is stopped is safe.
- **Re-registering:** remove the runner on GitHub, delete `/home/<user>/<repo>-<n>` after
  `sudo ./svc.sh uninstall` in it, and run the wrapper again.
