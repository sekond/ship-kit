# Build client and provider contract v1

The two clients use one controller. The controller owns the serial loop, worktrees,
GitHub tracking, checks and merge. A provider can supply a result. It cannot grant
access, approve spend, satisfy CI or merge. This is the interface for Phase 7.
See the [routed controller](routed-controller.md) for opt-in requirements and flags.

## Launch intent

`sync.py` installs [build_contract.py](../templates/scripts/build_contract.py).
Both clients resolve the repository and milestone through the same controller. Call
`launch(client, milestone, argv, routing=..., defaults=..., repository=...)` with a
positive milestone number and a token list. The client is `claude` or `codex`. Log it
separately. Changing clients to inspect or recover a run cannot change the approved route.

Only the controller can supply the owner's explicit routing opt-in. With routing off
the empty launch yields `only` Claude, and routing options are rejected. With routing
on, start with automatic selection. Apply global defaults, repository overrides, then
launch options. Each layer may set one selection and a boolean `challenge`. A higher
selection replaces the entire previous selection, including its mode. An omitted
value inherits. Reject conflicting, repeated, unknown or malformed settings, even
in a layer that would be overridden. These are preferences for a **new** proposal.
No layer overrides access, billing, minimum review, an owner restriction or a pin.

| Launch tokens | Normalized mode and provider | Meaning |
| --- | --- | --- |
| None, no defaults | `auto`, null | Best suitable eligible model with included capacity |
| `--prefer claude` or `--prefer codex` | `prefer`, named provider | Prefer for implementation only, with authorized fallback |
| `--only claude` or `--only codex` | `only`, named provider | Restrict planning, implementation, review and advice |
| `--challenge` | Preserve selection, set challenge true | Increase scrutiny within approved scope |

[Shared JSON cases](../tests/fixtures/build-contract-v1.json) contain exact launch
inputs and outputs, and one scenario for each owner decision. Both kits should run
each launch through both clients and compare the entire normalized object.

## One provider attempt

Use the fixture's `request` as the original JSON object. The result is the fixture's
`result` with that full object under `request`. Validate before dispatch with
`validate_request(request)`, then against the controller's retained copy with
`validate_result(request, result)`. Both raise ValueError on invalid input. All
fields are required. Unknown fields and versions fail closed. Use concrete model
IDs after resolving aliases. Every provider or model switch needs a new attempt.

* Request v1 identifies repo, milestone, issue, run, attempt, role, base and starting
  head (full Git SHAs), and requested provider and model. Numbers start at one.
* Result v1 echoes the exact request and carries the resulting head. Only implementation
  can change it. The controller still verifies the actual Git state and reviewed head.
  Actual provider and model must match the request. Use null only for an unattributed
  failure. Evidence is a nonempty list of redacted references, never prompt contents.
  Usage is nonnegative input and output token counts or null for unknown. Token counts
  confer no billing authority.
* A substantive decision has null failure. Planning returns `planned`, implementation
  returns `implemented`, review returns `approve` or `changes`, advice returns
  `recommend` or `reject`. Any role may `escalate`.
* A technical failure has decision `failed` and one of `unavailable`, `capacity`,
  `timeout`, `access_denied`, `invalid_response`, `interrupted`, `gate_failed` or
  (advice only) `council_unavailable`. A failed response never counts as approval.

## Provider answers

The controller retains the request and owns the resulting head, usage and evidence.
A model returns a JSON object with exactly `issue`, `attempt`, `run`, `base`, `head`
(echoing the starting request), a role-specific `decision`, a nonempty `summary`
and `files`. Only `implemented` permits a nonempty list of files. Each proposal
has a relative `path` and the complete replacement `content`. Use
`validate_payload(request, payload)` for the shape and identity checks. Before
applying any proposal the controller must still check the approved files and
their original contents. Keep summaries and file contents out of public evidence.

The Claude adapter's `command(request, config)` builds a fresh, tool-free argv
for an isolated runner with an approved prompt on stdin. The adapter does not
launch this route. Pass stdout and the exit code to
`normalize(request, raw, code, head=head, evidence=refs)`. It returns a v1
result and the private answer, or a failed result and no answer. The terminal
stream event must report success and supply the JSON answer in its `result`
string. The reported model must match the request. Conflicting model evidence
adds `model-mismatch` and invalidates the response. A startup announcement
alone cannot prove which model answered.

## Controller policy for consumers

Select by suitability within included capacity. Plan names alone do not rank models.
Exclude unknown coverage and require explicit owner approval for additional cost.
Prefer a different provider for independent review. If unavailable or excluded, use
a fresh independent session on the same eligible provider. Scale requirements,
architecture and implementation challenges to risk. A forced challenge adds scrutiny.

On loss of capacity verify a clean checkpoint and an approved fallback before
switching. Otherwise hold. Consult the advisor first on interruptions, then an
available council, then the owner if unresolved. Log a council outage and continue
when it is the only issue. Preserve a negative verdict. A failed mandatory gate
still holds the build. The fixture's `outcomes` substitute role on the request and
decision and failure on the result. For unavailable services use null actual and usage.

## Compatibility and rollback

The contract version is separate from the **version 2 scope manifest**. Existing
`.ship-kit.yml` files, Claude role models, limits, PRDs and approval hashes keep
their existing meaning. No routing keys are added to the current build configuration.
A v2 approval authorizes only the old Claude workflow, even after an opt-in. Never
extend it with provider fields. Require a new proposal and approval for routing.

An older skill-kit uses the existing Claude path. A newer client encountering a kit
without this contract must refuse routing options and offer only the existing workflow.
To roll back, stop new routed launches, reconcile active work with the same controller,
restore the compatible skill-kit and ship-kit releases, then verify the v2 ref and
files before resuming Claude. Never downgrade a routed approval or replay an attempt
to make it fit an older kit.
