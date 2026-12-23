minor
Unattended builds require the dedicated `claude-build` service and a separate clone. Migrate
the host before enabling them. An interrupted attempt requires reconciliation before retry.
Only workers and configured checks receive declared issue inputs. Session and command logs
are masked before they are saved.

Generated projects gain a staged credential check and PR history validation. Install the
optional local hook with `python3 -I scripts/check_commit.py --install`.

Review cleanup applies to both outcomes. Confirm a clean worktree before reporting completion.
With `serial_check_wait_min` of 2 or more, rejected workflow diagnosis allows two minutes
for checks to start. A later start can still give a misleading failure reason.
