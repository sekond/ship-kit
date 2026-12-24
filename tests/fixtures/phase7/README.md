# Offline build qualification

Use a clean detached ship-kit checkout at the candidate commit. Run from that
checkout with Python 3.12 or later and the CI test dependencies. Use a reviewed
skill-kit ZIP from an exact commit and its independently recorded SHA-256 digest.
The harness reads the portable build client and the build-status helper
from the same archive. Both must match the copies shipped in the Claude plugin.
No installer runs.

```sh
git rev-parse HEAD
git -C "$SKILL_KIT" rev-parse "$SKILL_COMMIT^{commit}"
git -C "$SKILL_KIT" archive --format=zip -o "$SKILL_KIT_ARCHIVE" "$SKILL_COMMIT"
: "${SKILL_KIT_SHA256:?set the recorded digest before running}"
printf '%s  %s\n' "$SKILL_KIT_SHA256" "$SKILL_KIT_ARCHIVE" | sha256sum -c -
export SKILL_KIT_ARCHIVE SKILL_KIT_SHA256
python3 -m pytest -v tests/test_cross_kit.py tests/test_build_client.py tests/test_routed.py tests/test_build_remote.py tests/test_build_serial.py::test_v2_restart_preserves_claude_configuration_and_approval --junitxml="$RESULT_PATH"
python3 -m pytest -q -n 4 tests
python3 -I -B tests/fixtures/phase7/rollback.py
```

Set the paths outside both checkouts. Save the two commit IDs, command, digest
and per-case JUnit results with the qualification record. A mismatch fails.
Without both environment settings, ordinary CI uses the two contract launch
tokens and exercises the same engine. That run does not qualify a skill release.

The archived client previews the same approved plan in both clients and verifies
start and recovery against a committed fixture controller. The harness then calls
the rendered serial engine with its real Git and GitHub orchestration. Git is
file-only. The GitHub service, owner service, isolation launcher, CI, quota and
provider executables are simulated. The fixture controller never starts a service.
Recovery and completed status use the rendered controller's status projection
and the archived status verifier. Only its journal invocation and GitHub reads
are replaced. Both clients must show the exact same events, invocation and
summary comment for `sekond/repo`, leaving the state file unchanged. Live host
isolation and subscription coverage remain separate checks.

The test harness restricts subprocess launches. The archived client can read
its committed fixture with Git and invoke that controller. Python audit hooks
record blocked network and command attempts in the sentinel before the child
exits. These checks detect regressions in reviewed code. Never use this harness
to sandbox untrusted client code.

| Case | Expected observation |
| --- | --- |
| External transport attempts | A synthetic socket event and a local release stub both stop the client and trip the sentinel, even if it catches exceptions. The release marker must stay absent. |
| Two dependent issues | A crash after push resumes from the other client. Changes requested, fresh head, red CI, repair and fresh approval precede merge. The second issue switches providers on capacity loss. Two ready PRs, two squash merges and one summary survive lost acknowledgements. |
| Exclusive recovery | Expired login, partial quota and paid access each wait. Included capacity permits an independent fresh Codex review. |
| Reviewer unavailable after publication | Recheck the existing PR and head, switch only to the approved fallback or wait in exclusive mode. Recovery from the other client reviews the same commit once, with one merge and one summary. |
| Interrupted or out of scope | Partial editing leaves the real checkout unchanged and both clients see the advisor veto. A broadened file list fails before staging. A moved integration base invalidates review. |
| Compatibility and escalation | The original rendered config keeps Claude-only behavior. An advisory outage alone can continue. A substantive unresolved objection requires the owner. A dissenting REVISE vote prevents approval even when the council summary says SOUND. |
| Legacy restart | The original v2 pin, model settings and budget survive interruption and restart. |

The final command needs Linux, tar and the pre-Phase 7 commit
`a5b4a65858f29f973d4aae743e87d5ff977822d8` available locally. It upgrades and
reverts a disposable v2 project and checks tree identity and approval before
two restarts. All pushes target its temporary file-only origin.

For rollback, stop new routed launches, reconcile pending writes against the
same run and approved ref, and restore the previously qualified kit versions.
Keep the routed state for audit. Resume the original Claude-only workflow only
with its original verified v2 approval. Never replay a routed attempt as legacy.
No step here authorizes a live pilot, deployment or provider call.
