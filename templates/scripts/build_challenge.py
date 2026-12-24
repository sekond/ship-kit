"""Risk, independent plan evidence and escalation for routed builds. No network or provider access."""
import copy
import hashlib
import importlib.util
import json
import re
from pathlib import Path

_spec = importlib.util.spec_from_file_location("build_risk", Path(__file__).with_name("build_risk.py"))
screen = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(screen)

PROVIDERS = ("claude", "codex")
ROUTE = ("provider", "model", "effort", "inputs")
OUTAGES = ("timeout", "no_response", "unavailable")


def digest(value):
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def risk(issue, forced=False):
    """Scan all supplied work, including REST labels and changed paths. A launch can only raise the floor."""
    if (not isinstance(issue, dict) or type(forced) is not bool or not isinstance(issue.get("title"), str)
            or not issue["title"].strip() or not isinstance(issue.get("body"), (str, type(None)))):
        raise ValueError("invalid risk inputs")
    parts = [issue["title"], issue.get("body") or ""]
    for key in ("labels", "files", "paths", "inputs", "risk"):
        if key in issue:
            parts.append(json.dumps(issue[key], ensure_ascii=False))
    text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", "\n".join(parts))
    text = re.sub(r"[\s_-]+", " ", text).casefold()
    signals = set(screen.triggers(text))
    if (signals & {"money", "auth/security"}
            or re.search(r"\b(?:critical|migrat\w*|irreversible|destructive|privilege\w*|production deploy\w*|"
                         r"drop (?:table|database)|data loss|access control)\b", text)):
        return "critical"
    if (forced or signals or re.search(r"\b(?:architect\w*|(?:multi|cross) (?:service|repo)\w*|"
                                       r"microservices?|breaking change|high|elevated|infrastructure|"
                                       r"deploy\w*|distributed|protocol|api contract|service boundary)\b", text)):
        return "high"
    return "standard"


def _hash(value):
    return isinstance(value, str) and bool(re.fullmatch("[0-9a-f]{64}", value))


def _context(level, task, revision, only):
    if (level not in ("standard", "high", "critical") or not _hash(task)
            or not isinstance(revision, str) or not re.fullmatch("[0-9a-f]{40}(?:[0-9a-f]{24})?", revision)
            or (only is not None and only not in PROVIDERS)):
        raise ValueError("invalid challenge context")


def _allowed(routes, role, only):
    """Project the controller's already-authorized routes onto the fields actually used by the session."""
    choices = []
    for row in routes.get(role, []):
        if (isinstance(row, dict) and set(ROUTE) <= row.keys()
                and ("ranks" not in row or role in row["ranks"])
                and row["provider"] in PROVIDERS and only in (None, row["provider"])
                and isinstance(row["model"], str) and row["model"].strip()
                and row["effort"] in ("low", "medium", "high")
                and isinstance(row["inputs"], list) and all(isinstance(x, str) and x for x in row["inputs"])):
            choices.append({k: row[k] for k in ROUTE})
    return choices


def _fields(row, *keys):
    return isinstance(row, dict) and row.keys() == set(keys)


def verify(level, evidence, *, task, routes, only=None, revision=None):
    """Check trusted per-task receipts before plan approval. Never counts as the final code review."""
    revision = task if revision is None else revision
    _context(level, task, revision, only)
    if not _allowed(routes, "review", only):
        raise ValueError("independent code review route required")
    if level == "standard" and evidence is None:
        return None
    if (not _fields(evidence, "task", "revision", "author", "reports", "reconciliation", "owner")
            or evidence["task"] != task or evidence["revision"] != revision
            or not isinstance(evidence["author"], str) or not evidence["author"].strip()
            or not isinstance(evidence["reports"], list)):
        raise ValueError("missing or stale challenge evidence")
    stages = ["requirements", "architecture"] + (["proposal"] * 2 if level == "critical" else [])
    sessions, reports, proposals = {evidence["author"]}, set(), []
    if len(evidence["reports"]) != len(stages):
        raise ValueError("missing or duplicate plan assessment")
    for stage, row in zip(stages, evidence["reports"]):
        role, decision = ("planning", "planned") if stage == "proposal" else ("advice", "recommend")
        if (not _fields(row, "stage", "task", "revision", "session", "fresh", "route", "decision", "report")
                or row["task"] != task or row["revision"] != revision or row["stage"] != stage
                or row["fresh"] is not True or not isinstance(row["session"], str) or not row["session"].strip()
                or row["session"] in sessions or not _hash(row["report"]) or row["report"] in reports
                or row["route"] not in _allowed(routes, role, only) or row["decision"] != decision):
            raise ValueError("missing, unauthorized or unresolved " + stage + " challenge")
        sessions.add(row["session"])
        reports.add(row["report"])
        if stage == "proposal":
            proposals.append(row["report"])
    rec = evidence["reconciliation"]
    if level == "critical":
        if (not _fields(rec, "proposals", "disposition", "report") or rec["proposals"] != proposals
                or rec["disposition"] != "resolved" or not _hash(rec["report"]) or rec["report"] in reports
                or evidence["owner"] != digest({k: v for k, v in evidence.items() if k != "owner"})):
            raise ValueError("independent proposals need reconciliation and owner confirmation")
    elif rec is not None or evidence["owner"] is not None:
        raise ValueError("unexpected challenge evidence")
    return digest(evidence)


def _disposition(actor, receipt, context):
    """Trusted callbacks attest transport outcomes. A missing or partial reply cannot clear the gate."""
    if (not _fields(receipt, *context, "decision", "report", "members")
            or any(receipt[k] != value for k, value in context.items()) or not _hash(receipt["report"])):
        return "invalid"
    decision, members = receipt["decision"], receipt["members"]
    if actor == "advisor":
        allowed = (*OUTAGES, "recommend", "reject", "escalate", "scope_changed", "pending", "partial")
        return decision if decision in allowed and members == [] else "invalid"
    if decision in (*OUTAGES, "all_models_down", "pending", "partial"):
        return decision if members == [] else "invalid"
    if not isinstance(members, list) or not members:
        return "invalid"
    reports, routes, votes = set(), [], []
    for member in members:
        if (not _fields(member, "route", "decision", "report") or not _hash(member["report"])
                or member["report"] in reports or member["route"] not in context["routes"]
                or member["route"] in routes or member["decision"] not in ("SOUND", "REVISE", "dissent")):
            return "invalid"
        reports.add(member["report"])
        routes.append(member["route"])
        votes.append(member["decision"])
    if "REVISE" in votes or decision == "REVISE":
        return "REVISE"
    if len(routes) != len(context["routes"]) or decision not in ("SOUND", "dissent", "scope_changed"):
        return "invalid"
    return "dissent" if "dissent" in votes else decision


def escalate(level, *, task, revision, routes, inputs, only=None, advisor=None, council=None, council_routes=(),
             objection=True, veto=False, scope_changed=False, fallback=False):
    """Consult eligible routes once, in order. Return the next gate, never perform an owner action."""
    _context(level, task, revision, only)
    if (not isinstance(inputs, list) or not all(isinstance(x, str) and x for x in inputs)
            or any(type(flag) is not bool for flag in (objection, veto, scope_changed))):
        raise ValueError("invalid escalation inputs")
    steps = []

    def finish(action):
        return dict(action=action, steps=steps, veto=veto)

    if scope_changed:
        return finish("reapprove")
    if veto:
        return finish("owner" if level == "critical" else "revise")
    granted = [r for r in _allowed(routes, "advice", only) if set(inputs) <= set(r["inputs"])]
    if fallback:
        granted.sort(key=lambda r: r["model"] != "claude-fable-5-2")
    choices = granted if fallback and advisor else granted[:1]
    sequence = [("advisor", advisor, [r] if r else []) for r in choices or [None]]
    sequence.append(("council", council, list(council_routes)))
    for actor, callback, targets in sequence:
        if actor == "advisor" and callback and advisor is None:
            continue
        if (callback is None or not targets or any(r not in granted for r in targets)
                or (actor == "council" and len({r["model"].casefold() for r in targets}) < max(3, len(targets)))):
            reason = "service disabled" if callback is None else "no authorized route for provider and inputs"
            steps.append(dict(actor=actor, decision="blocked", reason=reason))
            continue
        context = dict(task=task, revision=revision, routes=targets)
        receipt = callback(copy.deepcopy(context))
        decision = _disposition(actor, receipt, context)
        step = dict(actor=actor, decision=decision,
                    routes=[{k: row[k] for k in ("provider", "model", "effort")} for row in targets])
        if decision != "invalid":
            step["report"] = receipt["report"]
        steps.append(step)
        if decision in ("pending", "partial", "invalid"):
            return finish("owner" if level == "critical" and objection else "hold")
        if decision == "scope_changed":
            return finish("reapprove")
        if decision in ("reject", "REVISE"):
            veto = True
            return finish("owner" if level == "critical" else "revise")
        if decision in ("recommend", "SOUND"):
            return finish("resolved")
        if decision in ("escalate", "dissent"):
            objection = True
            advisor = None  # Skip remaining advisors after a real objection.
    if objection:
        return finish("owner")
    return finish("hold" if steps[-1]["decision"] == "blocked" else "continue")
