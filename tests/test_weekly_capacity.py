"""Single-window evidence comes from the live CLI, never from an inferred subscription."""
import copy
import json

import pytest

from test_routing import NOW, access, evidence, observed, plan, route


def account():
    limits = dict(planType="prolite", limitId="codex", individualLimit=None,
                  primary=dict(usedPercent=40, resetsAt=NOW + 100, windowDurationMins=10080),
                  secondary=None, rateLimitReachedType=None, spendControlReached=False,
                  credits=dict(hasCredits=False, unlimited=False))
    model = dict(model="gpt-5.5", hidden=False, defaultServiceTier=None,
                 supportedReasoningEfforts=[dict(reasoningEffort="high")])
    return {2: dict(account=dict(type="chatgpt", planType="prolite", email="PRIVATE")),
            3: dict(data=[model]),
            4: dict(ordinaryUsageAllowed=True, rateLimits=limits, rateLimitsByLimitId=dict(codex=limits))}


def sample(data):
    result = access.probe("codex", execute=lambda *a, **k: "codex-cli 0.169.0", rpc=lambda *a, **k: data)
    assert "PRIVATE" not in json.dumps(result)
    return result


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(access.time, "time", lambda: NOW)


@pytest.mark.parametrize("tier", ["prolite", "pro", "promax"])
def test_one_confirmed_weekly_window(tier):
    data = account()
    data[2]["account"]["planType"] = data[4]["rateLimits"]["planType"] = tier
    obs = sample(data)
    assert obs["windows"] == [dict(used=40, reset=NOW + 100), None]
    decision = access.assess(route("codex"), obs, evidence("codex"), NOW)
    assert decision == dict(state="included", age=0, retry=None, reset=NOW + 100)
    routes = plan(["--prefer", "codex"], observations={"claude": observed("claude"), "codex": obs})
    assert routes["implementation"][0]["provider"] == "codex"
    assert routes["review"][0]["provider"] == "claude"


@pytest.mark.parametrize("bad", [
    "mismatch", "plus", "unknown", "duration", "used", "expired", "distant", "absent",
    "limited", "credits", "unlimited", "spend", "ordinary", "pool", "individual", "drift",
    "hidden", "tier", "effort", "duplicate", "secondary", "no_primary", "missing_spend",
])
def test_no_weekly_shortcut_for_ambiguous_evidence(bad):
    data = account()
    account_info, body = data[2]["account"], data[4]
    limits, model = body["rateLimits"], data[3]["data"][0]
    if bad == "mismatch":
        account_info["planType"] = "pro"
    if bad in ("plus", "unknown"):
        account_info["planType"] = limits["planType"] = bad
    if bad == "duration":
        limits["primary"]["windowDurationMins"] = 300
    if bad == "used":
        limits["primary"]["usedPercent"] = True
    if bad == "expired":
        limits["primary"]["resetsAt"] = NOW
    if bad == "distant":
        limits["primary"]["resetsAt"] = NOW + 604801
    if bad == "absent":
        del limits["secondary"]
    if bad == "limited":
        limits["rateLimitReachedType"] = "weekly"
    if bad in ("credits", "unlimited"):
        limits["credits"]["hasCredits" if bad == "credits" else "unlimited"] = True
    if bad == "spend":
        limits["spendControlReached"] = True
    if bad == "ordinary":
        body["ordinaryUsageAllowed"] = False
    if bad == "pool":
        limits["limitId"] = "other"
    if bad == "individual":
        limits["individualLimit"] = {}
    if bad == "drift":
        body["rateLimitsByLimitId"] = copy.deepcopy(body["rateLimitsByLimitId"])
        body["rateLimitsByLimitId"]["codex"]["primary"]["usedPercent"] = 99
    if bad == "hidden":
        model["hidden"] = True
    if bad == "tier":
        model["defaultServiceTier"] = "priority"
    if bad == "effort":
        model["supportedReasoningEfforts"] = [dict(reasoningEffort="low")]
    if bad == "duplicate":
        data[3]["data"].append(model)
    if bad == "secondary":
        limits["secondary"] = dict(limits["primary"])
    if bad == "no_primary":
        limits["primary"] = None
    if bad == "missing_spend":
        del limits["spendControlReached"]
    assert access.assess(route("codex"), sample(data), evidence("codex"), NOW)["state"] != "included"


def test_weekly_does_not_replace_authorization_or_hide_limits():
    obs = sample(account())
    proof = evidence("codex")
    for bad in (None, dict(proof, entitled=False), dict(proof, overage=True), dict(proof, expires=NOW)):
        assert access.assess(route("codex"), obs, bad, NOW)["state"] != "included"
    assert access.assess(route("codex"), obs, proof, NOW + 60)["state"] == "stale"
    data = account()
    data[4]["rateLimits"]["primary"]["usedPercent"] = 100
    assert access.assess(route("codex"), sample(data), proof, NOW)["state"] == "exhausted"


def test_empty_windows_cannot_authorize():
    obs = dict(observed("codex"), windows=[])
    assert access.assess(route("codex"), obs, evidence("codex"), NOW)["state"] != "included"


def test_missing_pool_cannot_be_filled_from_owner_windows():
    data = account()
    data[4] = {}
    window = {"usedPercent": 1, "resetsAt": NOW + 100}
    proof = dict(evidence("codex"), capacity=dict(observed=NOW, primary=window, secondary=window))
    assert access.assess(route("codex"), sample(data), proof, NOW)["state"] != "included"


def test_weekly_is_scoped_to_the_concrete_effort():
    obs = sample(account())
    target = dict(route("codex"), effort="low")
    assert access.assess(target, obs, dict(evidence("codex"), effort="low"), NOW)["state"] != "included"


@pytest.mark.parametrize("plan_type", ["plus", "unknown", None])
def test_one_weekly_window_of_wrong_plan_cannot_be_augmented(plan_type):
    data = account()
    data[2]["account"]["planType"] = data[4]["rateLimits"]["planType"] = plan_type
    data[4]["ordinaryUsageAllowed"] = False
    proof = dict(evidence("codex"), capacity=dict(observed=NOW, secondary=dict(usedPercent=1, resetsAt=NOW + 20)))
    assert access.assess(route("codex"), sample(data), proof, NOW)["state"] != "included"


def dual_window():
    data = account()
    data[2]["account"]["planType"] = data[4]["rateLimits"]["planType"] = "plus"
    limits = data[4]["rateLimits"]
    limits["secondary"] = dict(limits["primary"])
    limits["primary"].update(windowDurationMins=300, resetsAt=NOW + 80)
    return data


def test_preserve_complete_dual_window_metadata():
    assert access.assess(route("codex"), sample(dual_window()), evidence("codex"), NOW)["reset"] == NOW + 80


@pytest.mark.parametrize("reason", ["denied", "inventory", "effort", "pro_both", "unexpected_pool"])
def test_recheck_permission_and_model_when_account_changes(reason):
    data = dual_window()
    if reason == "denied":
        data[4]["ordinaryUsageAllowed"] = False
    if reason == "inventory":
        data[3] = {}
    if reason == "effort":
        data[3]["data"][0]["supportedReasoningEfforts"] = []
    if reason == "pro_both":
        data[2]["account"]["planType"] = data[4]["rateLimits"]["planType"] = "pro"
    if reason == "unexpected_pool":
        data[4]["rateLimitsByLimitId"]["other"] = {}
    assert access.assess(route("codex"), sample(data), evidence("codex"), NOW)["state"] != "included"
