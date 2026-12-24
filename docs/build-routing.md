# Provider selection and approval

Run `python3 scripts/build_preflight.py --providers` from the trusted integration checkout.
This diagnostic never starts a turn. It uses [Claude auth status](https://code.claude.com/docs/en/cli-reference)
and [Codex app-server](https://developers.openai.com/codex/app-server/) initialize, account/read,
model/list and account/rateLimits/read. Tested versions are Claude Code 2.1.357 and Codex 0.169.0.
Older than 2.1.318 or 0.169.0 respectively, or a different major version, is unsupported.
The environment omits API keys and GH tokens. Only run with a trusted owner profile.
The diagnostic may contact account services. It never redeems a reset or sends task data.

Observations expire after 60 seconds. Each operation has an eight-second timeout.
Missing inventory is null. Missing required windows remain unknown even for a logged-in subscriber.
For [weekly-only Codex Pro plans](https://help.openai.com/en/articles/20001625-understanding-chatgpt-and-codex-shared-usage-limits),
the account and sole Codex pool must agree on the plan and return one 10,080-minute window
with a future reset and an explicit null secondary window. The client must confirm ordinary
usage, no credits or spending block, and a visible standard-tier model supporting the
requested effort. Plus requires matching five-hour and weekly windows and the same pool,
permission and model checks. Unknown or contradictory pool evidence stays unverified.
Owner capacity records cannot fill gaps in these live Codex observations.
The separate owner proof of entitlement, included coverage and disabled overage still applies.
Recheck after a refusal or reset. A partial response cannot establish capacity.
A listed model, plan label or positive quota alone grants no permission.

## Trusted inputs for the controller

The controller accepts coverage evidence only from the owner's trusted host configuration,
outside both the repository and client request. Supply one observation per concrete model
and effort after checking the account's entitlements and disabling extra usage.
Example with illustrative Unix timestamps (replace with actual observations):

```json
{"provider":"claude","model":"claude-opus-5-6","effort":"high","entitled":true,
 "coverage":"included","overage":false,"expires":1800000000,
 "capacity":{"observed":1799999950,"primary":{"usedPercent":15,"resetsAt":1800000050},
 "secondary":{"usedPercent":40,"resetsAt":1800000500}}}
```

Coverage evidence expires within 24 hours. An owner observation may fill missing windows
for 60 seconds. It never supersedes a live denial, exhausted limit or unknown login.
Do not invent a second window. If inclusion, capacity or disabled overage cannot be
demonstrated, wait. Policy v1 has no paid execution path. Extra spend needs a separate
bounded owner authorization and a future policy version.

For each task pass authorized model records to `build_routing.resolve`. For example:

```json
{"provider":"codex","model":"gpt-6.2-astra","effort":"high","inputs":["src/app.py"],
 "ranks":{"implementation":20,"review":15,"advice":10,"planning":15}}
```

Omit an unsupported role. Larger integers rank first within a task and role. Filter by
both provider allowlists, required inputs, model and mode, coverage and current capacity
before ranking. Prefer the requested worker when eligible. Break ties by provider, model,
then effort. Reserve an independent review route, favoring a different provider even if the
worker falls back. Always start a fresh review session. A same-provider route still needs
capacity at dispatch. Never compare the providers' percentages. If no reviewer is eligible,
hold before work. See the [launch contract](build-contract.md) for preference precedence.

## Owner gate and restart

Review the complete version 3 JSON produced by `seal`. It binds the repo, source base,
launch, per-task issue snapshot hash, ordered alternatives including effort and input scope,
risk, mandatory checks, review limit and zero extra cents. Transient usage is excluded.
Commit only the scope manifest. Obtain owner approval for its digest and exact PR head.
The trusted controller calls `pin` with that digest, head, merged PR and a fresh complete
snapshot. It verifies both trees and atomically installs the local approval ref. Replacing
a ref requires its previous full SHA. Keep the approved digest outside the proposal.
Before merge run `python3 scripts/build_preflight.py route-verify NUMBER DIGEST HEAD`.
After approved squash and fetch run
`python3 scripts/build_preflight.py route-pin NUMBER DIGEST HEAD PR [PRIOR_SHA]`.
Dispatch through `dispatch_route` to re-read the ref, issue, reviewer capacity and route.
On restart use `read_pin` with that digest. Never rebuild a plan from remaining tasks.
Recheck the live issue and the route before each attempt. A version 2 pin remains
Claude-only. Restoring legacy mode requires a separately approved v2 scope.
