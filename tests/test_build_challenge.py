"""Replay trusted controller receipts. No provider, council or GitHub access."""
import copy
import importlib.util

import pytest

from rendered import ROOT

spec = importlib.util.spec_from_file_location("build_challenge", ROOT / "scripts/build_challenge.py")
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)
TASK, BASE = "1" * 64, "2" * 40
INPUTS = ["brief"]
MODELS = [
    dict(provider="claude", model="claude-opus-5-6", effort="high", inputs=INPUTS),
    dict(provider="codex", model="gpt-5.5", effort="medium", inputs=INPUTS),
    dict(provider="claude", model="claude-sonnet-5-6", effort="high", inputs=INPUTS),
]
ROUTES = {role: [dict(m, ranks={role: 1}) for m in MODELS] for role in ("planning", "review", "advice")}
CONTEXT = dict(task=TASK, revision=BASE, routes=ROUTES)


@pytest.mark.parametrize("title,fields,level", [
    ("Fix CSS spacing", {}, "standard"),
    ("Update copy", {"body": "Adjust the welcome message"}, "standard"),
    ("Change the architecture", {}, "high"),
    ("Minor CSS", {"body": "Redesign multi-service request flow"}, "high"),
    ("Low risk", {"files": [{"filename": "src/auth/access_control.py"}]}, "critical"),
    ("Only CSS", {"body": "Perform an access-control migration"}, "critical"),
    ("Cosmetic", {"labels": [{"name": "risk:critical"}]}, "critical"),
    ("New payment service", {}, "critical"),
])
def test_floor(title, fields, level):
    issue = dict(title=title, **fields)
    assert gate.risk(issue) == level
    assert gate.risk(issue, forced=True) == ("high" if level == "standard" else level)


def evidence(critical=False):
    reports = []
    stages = ["requirements", "architecture"] + (["proposal"] * 2 if critical else [])
    for i, stage in enumerate(stages):
        reports.append(dict(stage=stage, task=TASK, revision=BASE, session=f"independent-{i}", fresh=True,
                            route=MODELS[i % 2].copy(), decision="planned" if stage == "proposal" else "recommend",
                            report=str(i+3) * 64))
    data = dict(task=TASK, revision=BASE, author="planner", reports=reports, reconciliation=None)
    if critical:
        data["reconciliation"] = dict(proposals=[r["report"] for r in reports[2:]],
                                      disposition="resolved", report="7" * 64)
    return dict(data, owner=gate.digest(data) if critical else None)


def test_preapproval_and_independent_review():
    assert gate.verify("standard", None, **CONTEXT) is None
    assert gate.verify("high", evidence(), **CONTEXT) == gate.digest(evidence())
    assert gate.verify("critical", evidence(True), **CONTEXT) == gate.digest(evidence(True))
    for level in ("standard", "high", "critical"):
        with pytest.raises(ValueError, match="review"):
            gate.verify(level, None, **dict(CONTEXT, routes=dict(ROUTES, review=[])))
    for level in ("high", "critical"):
        with pytest.raises(ValueError):
            gate.verify(level, None, **CONTEXT)


@pytest.mark.parametrize("change", [
    {"stage": "architecture"}, {"task": "f"*64}, {"revision": "f"*40}, {"session": "planner"},
    {"session": "independent-1"}, {"fresh": 1}, {"report": "4"*64}, {"decision": "reject"},
    {"decision": "escalate"}, {"decision": "REVISE"}, {"decision": "unavailable"}, {"paid": True},
    {"route": dict(MODELS[0], effort="low")}, {"route": dict(MODELS[0], inputs=["source"])},
])
def test_no_stale_self_review_rejection_or_unapproved_mode(change):
    data = evidence()
    data["reports"][0].update(change)
    with pytest.raises(ValueError):
        gate.verify("high", data, **CONTEXT)


def test_critical_requires_reconciliation_and_owner_for_this_revision():
    data = evidence(True)
    for bad in [evidence(), dict(data, reconciliation=None), dict(data, owner=True),
                dict(data, owner="0"*64), dict(data, reports=data["reports"][:-1])]:
        with pytest.raises(ValueError):
            gate.verify("critical", bad, **CONTEXT)
    for change in (dict(proposals=[]), dict(disposition="unresolved"), dict(report="3"*64)):
        data = evidence(True)
        data["reconciliation"].update(change)
        data["owner"] = gate.digest({k: v for k, v in data.items() if k != "owner"})
        with pytest.raises(ValueError):
            gate.verify("critical", data, **CONTEXT)


def test_only_permits_separate_sessions_of_same_provider():
    data = evidence()
    with pytest.raises(ValueError):
        gate.verify("high", data, only="claude", **CONTEXT)
    data["reports"][1]["route"] = MODELS[0]
    gate.verify("high", data, only="claude", **CONTEXT)


def run(first, second, *, level="high", **options):
    calls = []

    def consult(actor, decision):
        def replay(context):
            calls.append(actor)
            if decision is None:
                return None
            members = []
            if actor == "council" and decision in ("SOUND", "REVISE", "dissent", "scope_changed"):
                members = [dict(route=route, decision="SOUND", report=str(i+4)*64)
                           for i, route in enumerate(context["routes"])]
            result = dict(context, decision=decision, report="8"*64, members=members)
            return decision(result) if callable(decision) else result
        return replay

    args = dict(CONTEXT, inputs=INPUTS, advisor=consult("advisor", first),
                council=consult("council", second), council_routes=copy.deepcopy(MODELS))
    return gate.escalate(level, **dict(args, **options)), calls


@pytest.mark.parametrize("first,second,action,count", [
    ("recommend", None, "resolved", 1), ("reject", "SOUND", "revise", 1),
    ("unavailable", "SOUND", "resolved", 2), ("escalate", "dissent", "owner", 2),
    ("escalate", "REVISE", "revise", 2), ("escalate", "scope_changed", "reapprove", 2),
    ("scope_changed", None, "reapprove", 1), ("escalate", "timeout", "owner", 2),
    ("unavailable", "no_response", "owner", 2), ("escalate", "all_models_down", "owner", 2),
    (None, "SOUND", "hold", 1), ("pending", None, "hold", 1),
    ("escalate", "pending", "hold", 2), ("escalate", "partial", "hold", 2),
    ("escalate", "bogus", "hold", 2), ("escalate", None, "hold", 2),
])
def test_sequence(first, second, action, count):
    result, calls = run(first, second)
    assert result["action"] == action and calls == ["advisor", "council"][:count]
    assert result["veto"] == (action == "revise")


@pytest.mark.parametrize("outage", ["timeout", "no_response", "unavailable", "all_models_down"])
def test_confirmed_council_outage_alone_continues(outage):
    result, calls = run("unavailable", outage, objection=False)
    assert result["action"] == "continue" and calls == ["advisor", "council"]
    assert result["steps"][-1]["decision"] == outage
    assert "SOUND" not in str(result)


@pytest.mark.parametrize("change", [
    dict(task="0"*64), dict(revision="f"*40), dict(routes=[]), dict(report=""),
    dict(members=[{"decision":"SOUND"}]), dict(unexpected=True),
])
def test_bad_or_delayed_outage_receipt_holds(change):
    result, _ = run("unavailable", lambda row: dict(row, decision="timeout", **change), objection=False)
    assert result["action"] == "hold"


def test_conflicting_chair_cannot_discard_member_veto():
    def council(row):
        row["decision"] = "SOUND"
        row["members"] = [dict(route=route, decision="SOUND", report=str(i+4)*64)
                          for i, route in enumerate(row["routes"])]
        row["members"][0]["decision"] = "REVISE"
        return row
    result, _ = run("escalate", council, level="critical")
    assert result["action"] == "owner" and result["veto"] is True
    result, calls = run("recommend", "SOUND", veto=True)
    assert result["action"] == "revise" and not calls
    result, calls = run("recommend", "SOUND", scope_changed=True)
    assert result["action"] == "reapprove" and not calls


def test_disallowed_calls_never_receive_context():
    for options in [dict(only="claude"), dict(council_routes=[]), dict(inputs=["source"])]:
        result, calls = run("escalate", "SOUND", level="critical", **options)
        assert result["action"] == "owner" and "council" not in calls
        assert result["steps"][-1]["decision"] == "blocked"
        if "inputs" in options:
            assert calls == []


def test_missing_council_grant_does_not_count_as_a_confirmed_outage():
    result, calls = run("unavailable", "SOUND", objection=False, council_routes=[])
    assert result["action"] == "hold" and calls == ["advisor"]


def test_partial_or_duplicate_panel_does_not_count_as_resolution():
    def incomplete(row):
        members = [dict(route=route, decision="SOUND", report=str(i+4)*64)
                   for i, route in enumerate(row["routes"][:-1])]
        return dict(row, members=members, decision="SOUND")
    result, _ = run("escalate", incomplete)
    assert result["action"] == "hold"
    result, calls = run("escalate", "SOUND", council_routes=MODELS[:2] + [MODELS[0]])
    assert calls == ["advisor"] and result["action"] == "owner"


def test_veto_survives_an_adverse_chair_and_critical_outage_reaches_owner():
    result, calls = run("escalate", "REVISE", level="critical")
    assert result["veto"] and result["action"] == "owner" and calls == ["advisor", "council"]
    result, calls = run("timeout", "all_models_down", level="critical")
    assert result["action"] == "owner" and not result["veto"] and calls == ["advisor", "council"]
