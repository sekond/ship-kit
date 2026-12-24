# Running an approved routed build

This is an opt-in controller for trusted repositories. Leave it disabled on hosts
without the verified [role boundary](build-credentials.md) and provider transport.
Prefer server-enforced checks and an up-to-date branch. For an explicitly scoped
pilot on an unprotected branch, bind the exact base, allowed files, mandatory
jobs, included CI allowance and rollback plan before publication. Never disable
existing protections. Controller checks cannot restrain other writers.
GitHub's squash API compares the head. It cannot atomically compare the base. The
controller rechecks immediately before the request and verifies the squash parent
and tree afterward. No deployment, release, installer or phone hook runs here.

## Client commands

From a clean, trusted integration checkout, use either client with the same arguments.
The script emits one JSON object. A nonzero exit means no confirmed result.

```sh
python3 -B scripts/build_client.py claude preview 7 --prefer codex
python3 -B scripts/build_client.py codex plan 7 --only claude --challenge
python3 -B scripts/build_client.py claude verify 7
python3 -B scripts/build_client.py codex start 7 --approval "$APPROVED_DIGEST"
python3 -B scripts/build_client.py claude status 7
python3 -B scripts/build_client.py claude recover 7 --approval "$APPROVED_DIGEST" --run "$RUN"
```

Plan and preview are read-only and identical. They show preferences, the complete
proposal and its digest. They never write the proposed manifest, contact a model
or create a PR. Previewing a different selection does not approve it. The client
does not determine the selected worker. Optional `build_clients: [claude, codex]`
in .ship-kit.yml adds shared instructions in a managed block to AGENTS.md and
CLAUDE.md. The default continues to manage only CLAUDE.md. Nested instructions
and user skills are outside this generator. Never load guidance from a PR checkout.

## Owner policy

Use a regular 0600 file `~/.config/claude-build/<repo>.routing.json`. Its contents
are trusted owner input. Do not copy it into source control. Example with no
entitlement or approval (therefore blocked):

```json
{
  "enabled": true, "repo": "example/app",
  "defaults": {}, "repository": {"prefer": "codex"},
  "owner": ["codex", "claude"], "allowed": ["codex", "claude"],
  "proofs": [], "approvals": {},
  "tasks": {"42": {
    "files": ["src/app.py"], "writes": ["src/app.py"], "evidence": null,
    "routes": [
      {"provider":"codex","model":"gpt-6.2-astra","effort":"high",
       "inputs":["issue","src/app.py"],"ranks":{"implementation":20,"review":15}},
      {"provider":"claude","model":"claude-opus-5-6","effort":"high",
       "inputs":["issue","src/app.py"],"ranks":{"implementation":15,"review":20}}
    ]
  }}
}
```

Use [verified proof records](build-routing.md) for each model and effort. Missing
capacity, overage, expired entitlement or inadequate review capacity prevents work.
Grant only files safe to send to every listed route for that task. The issue grant
includes its title and body. Never include credentials. Existing files are read
from the verified revision. A missing file may be created only under writes.
A reviewer gets the same approved read inputs, no writes and a fresh session.
The controller provides both sides of the comparison. To share standing repository
rules, include `"guidance": ["AGENTS.md"]` in the task and `guide:AGENTS.md` in each
eligible route's inputs. Supported names are AGENTS.md, CLAUDE.md and
docs/agents/build-rules.md. Only the trusted base supplies these instructions.
Private findings are length-limited, filtered and bound to the task and run.
Only share approved inputs safe for every authorized fallback and review role.
Only the implementation handoff includes CI status and failed check names.
The reviewer handoff contains only filtered findings from earlier reviews.
No CI log is sent to the model.

Supply [challenge evidence](build-challenge.md) before approval for high and critical
risk. Bind the report to the task digest and the source base SHA. Include planning
and advice ranks only on eligible routes. A task may also supply a trusted council
receipt under `council` for the exact revision and explicitly authorized advice
routes. The controller does not infer a grant to an external council. It consults
an eligible advisor first for interruptions and consumes only matching council
evidence. If approved and eligible, Claude Fable 5.2 is tried first. After a
timeout or unavailability, the controller checks the remaining approved advice
models in order. A negative decision ends fallback. A recommendation after a
clean timeout or an explicit escalation permits one new attempt within the same
budget. It never approves a change. A council outage alone never
supplies a review verdict or blocks otherwise eligible work.

## Optional shared model registry

The owner can share priorities across opted-in repositories. Keep both files
private, regular, owner-only (0600) and free of links and duplicate JSON keys.
Use the fixed path `~/.config/claude-build/models.json`. Example for evaluation
with every role initially disabled:

```json
{
  "version": 1, "defaults": {},
  "models": {
    "gpt-6.3-astra": {"provider":"codex","effort":"high",
      "ranks":{"implementation":20,"review":20},"qualified":[]},
    "gpt-6.2-astra": {"provider":"codex","effort":"high",
      "ranks":{"implementation":10},"qualified":[]},
    "claude-opus-5-6": {"provider":"claude","effort":"high",
      "ranks":{"implementation":20,"review":20},"qualified":[]}
  }
}
```

In the repository owner policy above, replace `"defaults": {}` with
`"registry": 1`. Replace each task's `routes` with a `models` object like this:

```json
{
  "models": {
    "gpt-6.3-astra": {"roles":["implementation","review"],"inputs":["issue","src/app.py"]},
    "claude-opus-5-6": {"roles":["implementation","review"],"inputs":["issue","src/app.py"]}
  }
}
```

Use exact versioned IDs, one effort per ID. An unlisted model (here GPT-6.2)
has no access. Each role needs a positive integer rank, an owner qualification
(for example `"qualified":["implementation"]`) and a task grant covering
all inputs. Roles are implementation, review, planning and advice. Qualify
each separately. Adding a rank alone never grants access. Eligibility also
requires both provider allowlists and current included usage and capacity
evidence. A subscription label or a successful supervised trial is insufficient.

Higher ranks go first within the eligible set, with deterministic ties.
Launch options override repository preferences and shared defaults.
`--prefer` affects implementation. `--only` limits every role. Review first
tries the other provider relative to the actual worker, including after fallback.
Use both clients to preview the same request and compare the concrete plan.

Approved v3 plans freeze exact routes, inputs, effort, ranks and launch choices.
The controller reads the owner files again before dispatch. Revoking a pinned
role, changing its rank or replacing a model requires a fresh preview and
approval. New grants and changed preferences cannot add routes to an existing
pin. To roll back, pause starts, reconcile active work, restore the previous
inline policy including its defaults and verify approvals before resuming.
Repositories without registry opt-in continue to use their inline routes.

## Approval and dispatch

1. Check issue dependencies and include the approved PR metadata. Use a single
   `## Changelog line` and `## Verification` section with real Red and Green command
   evidence or a specific Not applicable explanation for a non-feature, non-bug.
   Never fabricate a passing test. Without evidence the controller cannot publish.
2. Review every field of the chosen plan. Save only its `plan` object as
   `docs/prd/milestone-7.scope.json` in the scope PR. Follow the
   [verification and pin commands](build-routing.md). After owner approval and
   pinning, store the exact approved digest under `approvals["7"]`. The client
   cannot set it. Confirm the installed checks and effective scope with verify.
3. On explicit owner go, start once. Both clients reserve the same service intent,
   use the existing owner unit and hold .build/lock in the serial process.
   Each task gets a clean, verified branch. The controller alone stages proposals,
   runs the trusted commit guard, pushes and opens one ready PR. It fetches checks
   for the exact head, rejects ambiguous, missing or skipped results, and stores a
   fresh independent review receipt bound to the task, PR body, base, head, session
   attempt and check snapshot. Changes require a new commit, CI and review.
   Confirm the merged tree and completed issue before any dependent work.
4. Read status from either client. A versioned event belongs to one run, invocation,
   issue and attempt. The indexed ID supports duplicate detection. Unknown usage
   or actual extra charges stay null. Never add unlike counters as comparable cost.
   Journal alerts are in-session only. One tracking comment closes the run.

## Recovery

Reconcile a pending interruption under the existing owner procedure before requesting
recovery. Verify the unit stopped, the recorded invocation and pending run agree,
the old process group is gone and the approval ref, clean worktree, remote branch,
PR and checks match. Preserve ambiguous edits for inspection. Never reset a dirty
tree or remove a marker as a retry shortcut. A lost start acknowledgement leaves
a service intent. Inspect it with the unit state before resolving it.

The controller reserves each role attempt before execution. Preserve the
run directory under `.build/remote/` together with the routed checkpoint.
Restoring an earlier checkpoint alone cannot authorize a second dispatch.

For an accepted proposal the controller saves the worker outcome and an
intent containing the parent, attempt, worker, checkpoint and content digest.
It checks the staged bytes, runs the commit guard and verifies the resulting
commit before recording a private receipt. Recovery can continue to push
only when the receipt matches the approved run and exact clean local commit.
The original remote branch, PR and checks must still match before a new push.
An already accepted push is verified by reading the remote head. Recovery
still requires fresh checks and independent review of the proposed commit.

If work stopped before any edit, an unchanged checkpoint allows the advisor
to assess the interruption. A partial edit, a different commit or a missing
receipt after a commit requires owner reconciliation. Finish or reconcile
older in-progress runs before upgrading. Never manufacture a receipt.

Capacity or unavailability can advance only to an approved route after checkpoint
verification. A refusal triggers fresh discovery. A negative decision stays binding.
Before preparing a checkout, the service can pass a capacity-constrained task
to work on an independent standard task with disjoint paths and no blockers.
After checkout it keeps the serial lock. Pending CI and capacity waits have
three additional polls per issue after 30, 120 and 300 seconds. The counter
survives recovery. If those polls run out, the saved run remains deferred.
Use recover on that run when capacity returns. All dispatches require fresh eligibility.
A crashed active session requires advice and reconciliation, never blind replay.
Completion and ordinary waits stay in the journal. Only an unresolved critical
advisory disposition requests owner action. Lost write acknowledgements require a matching
remote read. The controller does not issue the write again on uncertain evidence.
Keep controller state private, including the PR metadata used to verify receipts.
To roll back, first reconcile all active runs, disable routing and return to a
separately approved v2 scope. Do not reinterpret a routed pin as a legacy build.
