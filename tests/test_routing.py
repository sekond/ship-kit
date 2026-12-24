"""No provider calls. All identities and capacity observations are synthetic."""
import importlib.util
import json
from pathlib import Path

import pytest


def load(name):
    src = Path(__file__).parents[1] / "templates/scripts" / (name + ".py")
    spec = importlib.util.spec_from_file_location(name, src)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


access = load("build_access")
contract = load("build_contract")
routing = load("build_routing")
NOW = 100000
ROLES = ["implementation", "review", "planning", "advice"]


def route(provider, rank=10):
    return dict(provider=provider, model="gpt-5.5" if provider == "codex" else "claude-opus-5-6",
                effort="high", inputs=["source"], ranks={role: rank for role in ROLES})


def evidence(provider):
    return dict(provider=provider, model=route(provider)["model"], effort="high", expires=NOW + 100,
                coverage="included", overage=False, entitled=True, capacity=None)


def observed(provider):
    return dict(provider=provider, version="0.169.0", auth="subscription", models=None,
                observed=NOW, windows=[dict(used=10, reset=NOW + 70), dict(used=30, reset=NOW + 80)])


def test_discovery_redacts_all_provider_text(monkeypatch):
    calls = []

    def fake(args, **kw):
        calls.append(args)
        assert not set(kw["env"]) & {"OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GH_TOKEN"}
        if args[-1] == "--version":
            return "2.1.357 (Claude Code)"
        return json.dumps({"authMethod": "claude.ai", "loggedIn": True, "email": "CANARY@host"})

    monkeypatch.setenv("OPENAI_API_KEY", "CANARY")
    obs = access.probe("claude", execute=fake)
    assert obs["auth"] == "subscription" and obs["windows"] == [None, None]
    assert "CANARY" not in json.dumps(obs)
    assert calls == [["claude", "--version"], ["claude", "auth", "status", "--json"]]


def test_codex_reads_only_metadata():
    methods = []
    def rpc(args, **kw):
        methods.extend(m["method"] for m in access.messages())
        return {2: {"account": {"type": "chatgpt", "email": "CANARY"}},
                3: {"data": [{"model": "gpt-5.5"}, {"model": "CANARY"}]},
                4: {"rateLimits": {"primary": {"usedPercent": 100, "resetsAt": NOW + 600}}}}
    obs = access.probe("codex", execute=lambda *a, **k: "codex-cli 0.169.0", rpc=rpc)
    assert methods == ["initialize", "initialized", "account/read", "model/list", "account/rateLimits/read"]
    assert obs["models"] == ["gpt-5.5"] and "CANARY" not in json.dumps(obs)
    assert obs["windows"] == [{"used": 100, "reset": NOW + 600}, None]


@pytest.mark.parametrize("error,state", [(FileNotFoundError, "missing"), (TimeoutError, "unavailable")])
def test_probe_failure(error, state):
    def fail(*a, **kw):
        raise error("CANARY")
    result = access.probe("codex", execute=fail)
    assert result["auth"] == state and "CANARY" not in json.dumps(result)


@pytest.mark.parametrize("change,state", [
    ({"observed": NOW - 61}, "stale"), ({"observed": NOW + 1}, "clock_skew"),
    ({"auth": "expired"}, "expired"), ({"models": []}, "not_listed"),
    ({"windows": [None, None]}, "unknown"), ({"windows": [None, {"used": 44, "reset": NOW+10}]}, "partial"),
    ({"windows": [None, {"used": 100, "reset": NOW+10}]}, "exhausted"),
    ({"windows": [None, {"used": 100, "reset": NOW}]}, "refresh"),
])
def test_capacity(change, state):
    result = access.assess(route("codex"), dict(observed("codex"), **change), evidence("codex"), NOW)
    assert result["state"] == state and result["retry"]


@pytest.mark.parametrize("change,state", [
    ({"entitled": False}, "denied"), ({"overage": True}, "chargeable"),
    ({"coverage": "unknown"}, "unverified"), ({"expires": NOW}, "unverified"),
    ({"effort": "low"}, "unverified"), ({"model": "other"}, "unverified"),
])
def test_billing(change, state):
    assert access.assess(route("codex"), observed("codex"), dict(evidence("codex"), **change), NOW)["state"] == state


def test_cache_refreshed_at_dispatch_and_refusal():
    calls = []
    read = access.Cache(lambda name: calls.append(name) or observed(name))
    for phase in ("preview", "preview", "dispatch", "refusal"):
        read.get("claude", phase, NOW)
    assert calls == ["claude"] * 3


def plan(argv=(), *, routes=None, enabled=("claude", "codex"), observations=None, proofs=None):
    launch = contract.launch("claude", 7, argv, routing=True)
    return routing.resolve(launch, routes or [route("codex"), route("claude", 20)], enabled,
                           ["claude", "codex"], ["source"], observations or {p: observed(p) for p in enabled},
                           proofs or [evidence(p) for p in enabled], NOW)


def test_selection():
    p = plan()
    assert p["implementation"][0]["provider"] == "claude"
    assert p["review"][0]["provider"] == "codex"
    assert plan(["--prefer", "codex"])["implementation"][0]["provider"] == "codex"
    assert plan(["--prefer", "codex"], enabled=["claude"])["implementation"][0]["provider"] == "claude"
    assert plan(routes=[route("codex"), route("claude")]) == plan(routes=[route("claude"), route("codex")])
    for role in ROLES:
        assert [r["provider"] for r in plan(["--only", "codex"])[role]] == ["codex"]
    with pytest.raises(ValueError):
        plan(["--only", "codex"], enabled=["claude"])


def test_no_route_bypasses_access_or_capacity():
    with pytest.raises(ValueError):
        plan(enabled=[])
    for bad in ({"inputs": []}, {"ranks": {"implementation": 1}}, {"model": "latest"}):
        with pytest.raises(ValueError):
            plan(routes=[dict(route("codex"), **bad)])
    for flag in ([], ["--challenge"], ["--prefer", "claude"]):
        with pytest.raises(ValueError):
            plan(flag, proofs=[dict(evidence("claude"), overage=True)])
    obs = {"codex": observed("codex"), "claude": dict(observed("claude"), windows=[None, None])}
    assert plan(observations=obs)["implementation"][0]["provider"] == "codex"


def sealed():
    return routing.seal("example/app", "a"*40, contract.launch("codex", 7, [], routing=True),
                        [{"issue": 1, "task": "b"*64, "risk": "standard", "routes": plan()}],
                        ["tests"], rounds=2)


def test_pinned_order_and_refusal():
    pin = sealed()
    original = routing.digest(pin)
    changes = []
    def probe(name):
        changes.append(name)
        return observed(name)
    proofs = [evidence(p) for p in ("claude", "codex")]
    args = pin, original, 1, "implementation", access.Cache(probe), proofs, NOW
    assert routing.choose(*args)["provider"] == "claude"
    assert routing.choose(*args, excluded=[route("claude")["model"]])["provider"] == "codex"
    with pytest.raises(ValueError):
        routing.choose(*args, excluded=[r["model"] for r in pin["tasks"][0]["routes"]["implementation"]])
    assert routing.digest(pin) == original


@pytest.mark.parametrize("field", ["order", "task", "head", "review", "mode", "cost", "scope", "model"])
def test_pin_tamper(field):
    pin = sealed()
    digest = routing.digest(pin)
    task = pin["tasks"][0]
    workers = task["routes"]["implementation"]
    if field == "order":
        workers.reverse()
    elif field == "task":
        task["task"] = "c"*64
    elif field == "head":
        pin["base"] = "c"*40
    elif field == "review":
        pin["rounds"] = 0
    elif field == "mode":
        pin["launch"]["mode"] = "prefer"
    elif field == "cost":
        pin["extra_cents"] = 10
    elif field == "scope":
        workers[0]["inputs"].append("private")
    else:
        workers[0]["model"] = "alias"
    with pytest.raises(ValueError):
        routing.verify(pin, digest)


def test_squash_pin_restart_and_scope_drift(tmp_path):
    import subprocess
    from types import SimpleNamespace
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()
    git("init", "-q", "-b", "main")
    git("config", "user.email", "test@example.org")
    git("config", "user.name", "test")
    git("commit", "--allow-empty", "-qm", "base")
    base = git("rev-parse", "HEAD")
    pin = dict(sealed(), base=base)
    rows = [{"number": 1, "title": "first", "body": "fix", "reopened": False}]
    pin["tasks"][0]["task"] = routing.digest(rows[0])
    path = tmp_path / "docs/prd/milestone-7.scope.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(pin) + "\n")
    git("add", "docs")
    git("commit", "-qm", "reviewed")
    head = git("rev-parse", "HEAD")
    git("commit", "-qm", "squash", "--amend")
    merged = git("rev-parse", "HEAD")
    git("update-ref", "refs/remotes/origin/main", merged)
    pr = {"merged": True, "head": {"sha": head}, "base": {"ref": "main"}, "merge_commit_sha": merged}
    loop = SimpleNamespace(gh=lambda *a, **k: pr, REPO="example/app", INTEGRATION="main",
                           sh=lambda args: SimpleNamespace(stdout=git(*args[1:])))
    expected = routing.digest(pin)
    with pytest.raises(ValueError):
        routing.pin(loop, pin, expected, merged, 1, rows)
    with pytest.raises(ValueError):
        routing.pin(loop, pin, expected, head, 1, [])
    with pytest.raises(ValueError):
        routing.pin(loop, pin, expected, head, 1, [dict(rows[0], body="changed")])
    preflight = load("build_preflight")
    loop.helper = lambda name: routing
    loop.scope = SimpleNamespace(snapshot=lambda *args: ({}, rows))
    loop.CONFIG = dict(required_checks=["tests"])
    loop.head_checks = lambda sha: ("green", [], [])
    preflight.check = lambda *args: 0
    assert preflight.route_gate(loop, "route-verify", 7, expected, head) == 0
    assert preflight.route_gate(loop, "route-pin", 7, expected, head, 1) == 0
    assert routing.read_pin(loop, 7, expected) == (pin, merged)
    assert routing.read_pin(loop, 7, expected) == (pin, merged)
    with pytest.raises(ValueError):
        routing.read_pin(loop, 7, "0"*64)
    loop.gh = lambda *a, **k: dict(rows[0], body="edited", state="open", milestone={"number": 7})
    with pytest.raises(ValueError, match="issue no longer"):
        routing.dispatch_route(loop, 7, expected, 1, "implementation", None, [], NOW)


def test_live_limit_without_reset_cannot_be_filled():
    r = route("codex")
    proof = dict(evidence("codex"), capacity={"observed": NOW,
                 "primary": {"usedPercent": 0, "resetsAt": NOW + 100}})
    obs = observed("codex")
    obs["windows"][0] = access._window({"usedPercent": 100, "resetsAt": None})
    assert access.assess(r, obs, proof, NOW)["state"] == "exhausted"


def test_recheck_only_reviewer_before_start():
    pin = sealed()
    pin["tasks"][0]["routes"]["review"] = [route("codex")]
    def probe(name):
        return observed(name) if name == "claude" else dict(observed(name), windows=[None, None])
    with pytest.raises(ValueError):
        routing.choose(pin, routing.digest(pin), 1, "implementation", access.Cache(probe),
                       [evidence("claude"), evidence("codex")], NOW)


def test_dispatch_binds_live_issue():
    pin = sealed()
    issue = {"number": 1, "title": "first", "body": "fix", "reopened": False}
    pin["tasks"][0]["task"] = routing.digest(issue)
    snapshot = dict(issue, milestone={"number": 7}, state="open", state_reason=None)
    routing.check_live(pin, 1, snapshot)
    for change in (dict(milestone={"number": 8}), dict(title="changed"), dict(body="changed"),
                   dict(state="closed"), dict(state_reason="reopened")):
        with pytest.raises(ValueError):
            routing.check_live(pin, 1, dict(snapshot, **change))
