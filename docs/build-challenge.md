# Independent challenge for routed builds

The controller calls `build_challenge.risk(issue, forced=launch["challenge"])`
before presenting a plan. It screens the issue title and body, including file
declarations. Supply trusted labels, file paths and requested inputs when available.
Treat this classification as a floor. A misleading "cosmetic" title cannot cancel
a migration in the body. `--challenge` raises standard work to high.

| Floor | Example | Before plan approval |
| --- | --- | --- |
| Standard | CSS spacing or copy | Require an eligible independent reviewer |
| High | Multi-service architecture | Also challenge requirements and architecture in separate fresh sessions |
| Critical | Access-control migration or payment change | Also obtain two independent proposals, reconcile them explicitly and get owner confirmation |

Every level still needs the controller's owner go, independent final code review
and checks on the exact head. Prefer another eligible provider when possible.
With a single provider, use separate sessions without shared conversation history.
An unavailable mandatory challenger blocks approval.

## Plan evidence

Call `verify(level, evidence, task=task_hash, revision=base, routes=routes, only=only)`
with the approved route table and the exclusive provider or null. Use the same
task digest as the plan, and a full base commit or proposal digest that changes
on revision. Invalidate receipts whenever the plan, task or revision changes.
The return value is the evidence digest, or null for standard work without
plan assessments. Pin that digest with the decision. A refusal raises ValueError.

Read receipts from a trusted controller record outside the working tree. A model
cannot attest its own independence, supply its own route, or grant owner approval.
Record the actual provider, model, effort and inputs after checking the session
against its authorized request. Retain the report bodies privately.

* The envelope contains `task`, `revision`, the original planner session `author`,
  `reports`, `reconciliation` and `owner`. Both final fields are null for high work.
* Each report has the same `task` and `revision`, a unique controller session ID
  under `session`, `fresh: true`, `stage`, `decision`, a unique SHA-256 `report`
  and `route` with exactly `provider`, `model`, `effort`, `inputs`. Record
  `requirements` and `architecture` in order with decision `recommend` on advice
  routes. For critical work append two `proposal` reports with decision
  `planned` on planning routes.
* Critical `reconciliation` contains the two proposal hashes in order under
  `proposals`, `disposition` set to `resolved` and a separate `report` hash of
  the written treatment of differences. The owner confirms the digest of the
  entire envelope excluding `owner`. Store the independently confirmed digest
  in `owner`. Computing that digest locally cannot supply confirmation.

## Disagreement and outages

Call `escalate` with the same level, task, revision, approved routes, exclusive
provider and the input names for this consultation. Supply trusted `advisor`
and `council` callbacks. Pass `council_routes` only with explicit permission for
that panel to receive those inputs. Every member must match a permitted advice
route, with at least three distinct models. A missing callback disables its role.
There is no network transport in the policy module.

Callbacks receive a fresh copy of the `task`, `revision` and `routes`. They
must recheck capacity, account, permission and included coverage at dispatch.
Return those exact fields plus a SHA-256 `report`, `decision` and `members`.
The trusted callback checks the actual remote request, attempt and response
before issuing a receipt. A delayed or conflicting reply cannot supply an outage.

| Receipt | Handling |
| --- | --- |
| Advisor `recommend`, `reject` or `escalate` with empty members | Resolve, preserve a veto, or consult the council |
| Council `SOUND`, `REVISE` or `dissent` | Require one `route`, `decision` and distinct `report` per member. Any REVISE vetoes. Dissent goes to the owner |
| `scope_changed` | Require new approval |
| Confirmed `timeout`, `no_response`, `unavailable` or council `all_models_down` | Require an empty member list and retain the outage receipt |
| Missing, pending, partial, malformed or conflicting evidence | Hold or refer a critical objection to the owner |

Start with `objection=True` for a material disagreement. An unresolved objection
goes to the owner even when all services are down. Use `objection=False` only for
an advisory consultation. A confirmed council outage alone can then return
`continue`. Never manufacture an outage from missing authorization or pending
work. Preserve `veto=True` across handoffs and set `scope_changed=True` when
scope changes. Neither condition permits another call to overrule the finding.

Persist `steps`, `action` and `veto` with the task. The action names the next
step. Even `resolved` supplies no final review or approval. A revision needs new
evidence. Critical vetoes reach the owner with the rejection intact.

[Offline fixtures](../tests/test_build_challenge.py) show the complete receipt
shapes, including same-provider sessions, dissent and unavailable services.
