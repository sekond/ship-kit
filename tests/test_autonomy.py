"""Exercise the actual rendered controller, including durable wait and advice receipts."""
import json
from types import SimpleNamespace

import pytest

from test_routed import Host, engine, run

client = engine._load("build_client")


@pytest.mark.parametrize("blocked", [False, True])
def test_only_independent_tasks_can_pass_a_capacity_wait(blocked):
    host = Host()
    def select(n, *args):
        if n == 1:
            raise client.engine.Wait
        return {"model": "available"}
    host.select = select
    host.loop = SimpleNamespace(blockers=lambda row: [1] if blocked else [])
    host.issue = lambda n: {"number": n}
    tasks = [dict(issue=n, writes=[f"{n}.py"], risk="standard", routes={"implementation": []})
             for n in (1, 2)]
    assert client.Host.first_ready(host, tasks) == (1 if blocked else 2)


def test_explicit_advisor_objection_never_tries_for_a_better_answer():
    host = Host()
    seen = []
    def reject(ctx):
        seen.append(ctx["routes"][0]["model"])
        return dict(ctx, decision="reject", report="1"*64, members=[])
    result = client.challenge.escalate("critical", task="a"*64, revision="b"*40,
        routes=host.tasks[0]["routes"], inputs=["source"], advisor=reject, fallback=True)
    assert len(seen) == 1 and result["veto"] and result["action"] == "owner"


def test_guide_inputs_overlap_ordinary_paths():
    host = Host()
    host.issue = lambda n: {"number": n}
    host.loop = SimpleNamespace(blockers=lambda row: [])
    def select(n, *args):
        if n == 1:
            raise client.engine.Wait
        return {"model": "available"}
    host.select = select
    tasks = [dict(issue=1, risk="standard", writes=["x"],
                  routes={"review": [{"inputs": ["guide:docs/agents/build-rules.md"]}]}),
             dict(issue=2, risk="standard", writes=["docs/agents/build-rules.md"], routes={})]
    assert client.Host.first_ready(host, tasks) == 1


@pytest.mark.parametrize("disposition", [None, {"action": "resolved"}])
def test_terminal_critical_advisor_holds_surface_without_replay(disposition):
    host = Host()
    host.pin["tasks"][0]["risk"] = "critical"
    state = dict(phase="hold", issue=1, attempt=4, disposition=disposition,
                 events=[dict(role="advice", outcome="interrupted" if not disposition else "recommend")])
    assert client.escalation(host.pin, state)


def test_only_critical_unresolved_advice_waits_for_owner():
    host = Host()
    state = dict(phase="completed", issue=1, attempt=3, disposition={"action": "owner"})
    assert not client.escalation(host.pin, state)
    state["phase"] = "waiting"
    assert not client.escalation(host.pin, state)
    state["phase"] = "hold"
    assert not client.escalation(host.pin, state)
    host.pin["tasks"][0]["risk"] = "critical"
    state["events"] = [{"outcome": "escalate"}]
    notice = client.escalation(host.pin, state)
    assert "#1" in notice and "3" in notice and "escalate" in notice


def test_capacity_wait_survives_restart_without_replaying_work(tmp_path):
    host, path = Host(), tmp_path / "state"
    select = host.select
    def unavailable(n, role, *args):
        if role == "review":
            raise engine.Wait
        return select(n, role, *args)
    host.select = unavailable
    def restart(delay):
        assert delay > 0
        assert json.loads(path.read_bytes())["phase"] == "waiting"
        raise TimeoutError
    with pytest.raises(TimeoutError):
        engine.supervise(host, path, "d"*32, "c"*32, host.pin, host.expected, "a"*40, sleep=restart)
    host.select = select
    result = engine.supervise(host, path, "d"*32, "e"*32, host.pin, host.expected, "a"*40, sleep=lambda _: None)
    assert result["phase"] == "completed" and host.publishes == host.merges == 1
    assert len(host.calls) == 2


def test_critical_review_limit_consults_before_notifying_and_never_approves(tmp_path):
    host = Host()
    host.pin["tasks"][0]["risk"] = "critical"
    host.pin["rounds"] = 1
    host.expected = engine.routing.digest(host.pin)
    host.reject = True
    calls = []
    def consult(req, reason, dispatch):
        calls.append(reason)
        return {"action": "resolved"}
    host.consult = consult
    result = run(host, tmp_path / "state")
    assert calls == ["changes"] and result["phase"] == "hold"
    assert client.escalation(host.pin, result) and host.merges == 0


def test_persistent_wait_is_bounded_and_never_approves(tmp_path):
    host, path = Host(), tmp_path / "state"
    delays = []
    host.checks = lambda head: "pending"
    for _ in range(2):
        result = engine.supervise(host, path, "d"*32, "c"*32, host.pin, host.expected, "a"*40, sleep=delays.append)
        assert result["phase"] == "waiting"
    assert delays == [30, 120, 300] and not host.merges and host.publishes == 1


def test_deferred_polls_never_reopen_the_ci_window(tmp_path, monkeypatch):
    host = Host()
    host.loop = SimpleNamespace(CONFIG={"serial_check_wait_min": 1}, POLL=30)
    elapsed = [0]
    def sleep(delay):
        elapsed[0] += delay
    monkeypatch.setattr(client, "time", SimpleNamespace(monotonic=lambda: elapsed[0], sleep=sleep))
    host.await_checks = lambda head: client.Host.await_checks(host, head)
    host.checks = lambda head: "pending"
    path = tmp_path / "state"
    for invocation in ("c"*32, "e"*32):
        state = engine.supervise(host, path, "d"*32, invocation, host.pin, host.expected, "a"*40, sleep=sleep)
        assert state["phase"] == "waiting"
    assert elapsed[0] == 60 + 30 + 120 + 300


@pytest.mark.parametrize("outage", ["timeout", "capacity", "unavailable"])
def test_scoped_advisor_fallback_then_fresh_worker_and_review(tmp_path, monkeypatch, outage):
    host = Host()
    host.tasks = host.pin["tasks"]
    choices = host.tasks[0]["routes"]["advice"]
    for row in choices:
        row["inputs"] = ["issue"]
    choices.insert(1, dict(choices[0], model="claude-fable-5-2"))
    host.expected = engine.routing.digest(host.pin)
    host.loop = SimpleNamespace(CONFIG={"advisor_model": "claude-fable-5-2"})
    monkeypatch.setattr(client, "trusted", lambda loop: {"tasks": {"1": {"files": []}}})
    host.consult = lambda *a: client.Host.consult(host, *a)
    original = host.session
    def session(req, route, handoff):
        result, changes, text = original(req, route, handoff)
        if req["attempt"] == 1:
            result.update(decision="escalate")
            return result, {}, text
        if req["role"] == "advice":
            if route["model"] == "claude-fable-5-2":
                result.update(decision="failed", failure=outage)
            else:
                result.update(decision="recommend")
        return result, changes, text
    host.session = session
    result = run(host, tmp_path / "state")
    advice = [e for e in result["events"] if e["role"] == "advice" and e["outcome"]]
    assert [e["model"] for e in advice] == ["claude-fable-5-2", "claude-opus-5-6"]
    assert [e["attempt"] for e in advice] == [2, 3]
    assert result["phase"] == "completed" and host.merges == 1
    assert [role for role, _ in host.calls] == ["implementation","advice","advice","implementation","review"]
