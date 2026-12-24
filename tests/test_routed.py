"""One controller, no live services. Real checkpoints with private temporary storage."""
import copy
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_routing import routing, plan, contract
from rendered import ROOT

spec = importlib.util.spec_from_file_location("build_routed", ROOT / "scripts/build_routed.py")
engine = importlib.util.module_from_spec(spec)
spec.loader.exec_module(engine)


class Host:
    def __init__(self):
        self.base_sha = "a"*40
        self.sha = self.base_sha
        self.pull = None
        self.merges = self.publishes = self.summaries = 0
        self.calls = []
        self.failure = None
        self.red = False
        self.reject = False
        self.rows = {1: dict(number=1, title="CSS", body="change", reopened=False)}
        self.tasks = [dict(issue=n, task=routing.digest(row), risk="standard", routes=plan())
                      for n, row in self.rows.items()]
        self.pin = routing.seal("example/app", self.base_sha, contract.launch("claude", 7, [], routing=True),
                                self.tasks, ["tests"])
        self.expected = routing.digest(self.pin)

    def verify(self, n):
        routing.verify(self.pin, self.expected)
        routing.check_live(self.pin, n, self.issue(n))

    def issue(self, n):
        return dict(self.rows[n], state="open", milestone={"number": 7})

    def base(self):
        return self.base_sha

    def prepare(self, n, base, head):
        assert self.sha == head

    def checkpoint(self, n, base, head):
        if self.sha != head or base != self.base_sha:
            raise ValueError("dirty")
        return routing.digest([n, base, head, self.pull])

    def apply(self, n, base, head, changes, *, proposal):
        assert self.sha == head and changes
        self.sha = hex(int(head[0], 16)+1)[2:] * 40
        self.proposal = copy.deepcopy(proposal)
        return self.sha

    def proposal_head(self, n, base, proposal, *, pending=False):
        if pending and self.sha == proposal["parent"]:
            return None
        assert self.proposal == proposal
        return self.sha

    def push(self, n, base, head, proposal):
        assert self.proposal == proposal
        if self.pull:
            self.pull.update(head=head)

    def publish(self, n, base, head, proposal):
        assert self.proposal == proposal
        if not self.pull:
            self.publishes += 1
            self.pull = dict(number=3, base=base, head=head, body="Closes #1", merged=False, closed=False)
        if self.failure == "publish":
            self.failure = None
            raise TimeoutError
        return self.pr(n)

    def pr(self, n):
        return copy.deepcopy(self.pull)

    def checks(self, head):
        assert head == self.sha
        return "red" if self.red and self.sha == "b"*40 else "green"

    def merge(self, n, base, head, review):
        assert review["reservation"] == "1"*64
        if not self.pull["merged"]:
            self.merges += 1
            self.pull.update(merged=True, closed=True)
            self.base_sha = "f"*40
            if self.failure == "merge":
                self.failure = None
                raise TimeoutError
        return self.base_sha

    def summary(self, run, events):
        self.summaries += 1
        return "https://github.com/example/app/issues/9#issuecomment-1"

    def select(self, n, role, excluded, worker):
        routes = sorted(self.tasks[0]["routes"][role], key=lambda r: role == "review" and r["provider"] == worker)
        for route in routes:
            if route["model"] not in excluded:
                return dict(route, reason="rank", reset=None)
        raise engine.Wait

    def session(self, request, route, handoff):
        self.calls.append((request["role"], route["provider"]))
        role = request["role"]
        failure = self.failure if self.failure in ("capacity", "access_denied") else None
        if failure:
            self.failure = None
        decision = "implemented" if role == "implementation" else "approve"
        if role == "review" and self.reject:
            self.reject = False
            decision = "changes"
        result = dict(version=1, request=request, head=self.sha, actual=request["requested"],
                      usage=None, evidence=["ref", "1"*64], decision="failed" if failure else decision, failure=failure)
        return result, {"app.css": "new"} if decision == "implemented" and not failure else {}, "private CANARY"

    def refused(self, provider):
        pass


def run(host, path, invocation="c"*32):
    return engine.drive(host, path, "d"*32, invocation, host.pin, host.expected, "a"*40)


@pytest.mark.parametrize("failure", [None, "capacity", "publish", "merge"])
def test_restart_is_exactly_once(tmp_path, failure):
    host = Host()
    host.failure = failure
    path = tmp_path / "routed-7.json"
    if failure in ("publish", "merge"):
        with pytest.raises(TimeoutError):
            run(host, path)
    state = run(host, path, "e"*32)
    assert state["phase"] == "completed" and state["summary"]
    assert run(host, path)["summary"] == state["summary"]
    assert host.publishes == host.merges == host.summaries == 1
    assert "CANARY" not in path.read_text()
    assert len({e["id"] for e in state["events"]}) == len(state["events"])
    assert len([e for e in state["events"] if e["phase"] == "completed"]) == 1
    assert host.calls == ([("implementation", "claude"), ("implementation", "codex"), ("review", "claude")]
                          if failure == "capacity" else [("implementation", "claude"), ("review", "codex")])


def test_changes_go_to_worker_and_new_ci(tmp_path):
    host = Host()
    host.reject = True
    assert run(host, tmp_path / "state")["phase"] == "completed"
    assert [r for r, _ in host.calls] == ["implementation", "review"]*2
    assert host.publishes == host.merges == 1


def test_hold_on_denial_and_changed_issue(tmp_path):
    host = Host()
    host.failure = "access_denied"
    state = run(host, tmp_path / "state")
    assert state["phase"] == "hold" and len(host.calls) == 1
    host = Host()
    host.rows[1]["title"] = "new"
    with pytest.raises(ValueError):
        run(host, tmp_path / "other")
    assert not host.calls


def test_ambiguous_checks_and_body_drift(tmp_path):
    host = Host()
    host.checks = lambda head: "ambiguous"
    assert run(host, tmp_path / "state")["phase"] == "waiting"
    host.pull["body"] = "forged"
    host.checks = lambda head: "green"
    with pytest.raises(ValueError):
        run(host, tmp_path / "state")
    assert not host.merges


def test_summary_recovers_repeated_failure_with_frozen_inputs(tmp_path):
    path = tmp_path / "routed-7.json"
    host = Host()
    attempts = []
    summary = host.summary
    def flaky(run_id, events):
        attempts.append(copy.deepcopy(events))
        if len(attempts) < 3:
            raise TimeoutError
        return summary(run_id, events)
    host.summary = flaky
    for invocation in ("a"*32, "b"*32):
        with pytest.raises(TimeoutError):
            run(host, path, invocation)
        checkpoint = json.loads(path.read_bytes())
        assert checkpoint["invocation"] == invocation
        assert checkpoint["events"] == attempts[0]
        spec = importlib.util.spec_from_file_location("build_client", ROOT / "scripts/build_client.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.state_path = lambda loop, number: path
        status = mod.status(SimpleNamespace(REPO=host.pin["repo"]), 7)
        assert status["events"][-1]["invocation"] == invocation
    state = run(host, path, "c"*32)
    assert state["phase"] == "completed" and state["events"][-1]["invocation"] == "c"*32
    assert attempts[0] == attempts[1] == attempts[2]
    assert host.summaries == host.merges == 1


def test_resume_identity_is_saved_before_remote_read(tmp_path):
    path = tmp_path / "state"
    host = Host()
    host.failure = "publish"
    with pytest.raises(TimeoutError):
        run(host, path)
    verify = host.verify
    def offline(n):
        raise TimeoutError
    host.verify = offline
    with pytest.raises(TimeoutError):
        run(host, path, "a"*32)
    state = json.loads(path.read_bytes())
    assert state["invocation"] == state["events"][-1]["invocation"] == "a"*32
    host.verify = verify
    assert run(host, path, "b"*32)["phase"] == "completed"
    assert host.merges == 1


def test_dirty_interruption_never_dispatches_advice(tmp_path):
    host = Host()
    path = tmp_path / "state"
    host.session = lambda *a: (_ for _ in ()).throw(TimeoutError())
    with pytest.raises(TimeoutError):
        run(host, path)
    host.consult = lambda *a: pytest.fail("unverified advisor input")
    host.sha = "b"*40
    with pytest.raises(ValueError):
        run(host, path, "e"*32)


def test_findings_reach_correction_and_fresh_review_privately(tmp_path):
    host = Host()
    host.reject = True
    handoffs = []
    original = host.session
    def session(req, route, handoff):
        handoffs.append(handoff)
        result, changes, _ = original(req, route, handoff)
        return result, changes, "Fix footer contrast.\npassword=do-not-forward"
    host.session = session
    path = tmp_path / "state"
    run(host, path)
    for review in (handoffs[1], handoffs[3]):
        assert set(review) == {"findings"}
    for row in handoffs[2:]:
        assert "Fix footer contrast." in row["findings"]
        assert "do-not-forward" not in str(row)
    assert "footer contrast" not in path.read_text()
    assert "do-not-forward" not in str([f.read_text() for f in tmp_path.iterdir()])


def test_review_receipt_cannot_be_substituted_on_resume(tmp_path):
    host = Host()
    path = tmp_path / "state"
    def crash(*args):
        raise TimeoutError
    host.merge = crash
    with pytest.raises(TimeoutError):
        run(host, path)
    state = json.loads(path.read_bytes())
    state["receipt"] = "0"*64
    engine.save(path, state)
    with pytest.raises(ValueError, match="stale review"):
        run(host, path)


def test_two_clients_share_one_interrupted_session(tmp_path):
    host = Host()
    events = []
    host.consult = lambda req, reason, dispatch: events.append(reason)
    def interrupted(*args):
        raise TimeoutError
    host.session = interrupted
    path = tmp_path / "state"
    with pytest.raises(TimeoutError):
        run(host, path)
    assert run(host, path, "e"*32)["phase"] == "hold"
    assert events == ["interrupted"]
    assert not host.merges


@pytest.mark.parametrize("crash", [True, False])
def test_advisor_attempt_never_replayed(tmp_path, monkeypatch, crash):
    host = Host()
    path = tmp_path / "routed"
    original = host.session
    usage = dict(input_tokens=2, output_tokens=1)

    def session(req, route, handoff):
        if req["role"] != "advice":
            raise TimeoutError
        pending = json.loads(path.read_bytes())["events"][-1]
        assert pending["role"] == "advice" and pending["attempt"] == req["attempt"] == 2
        result, _, _ = original(req, route, handoff)
        result.update(decision="reject", usage=usage)
        return result, {}, "CANARY"

    def consult(req, reason, dispatch):
        assert reason == "interrupted"
        route = host.select(1, "advice", [], None)
        result = dispatch(route)
        return dict(veto=result["decision"] == "reject")

    host.session, host.consult = session, consult
    with pytest.raises(TimeoutError):
        run(host, path)
    if crash:
        save = engine.save
        def lose_verdict(p, state):
            if "disposition" in state:
                raise OSError("failed save")
            save(p, state)
        with monkeypatch.context() as mp:
            mp.setattr(engine, "save", lose_verdict)
            with pytest.raises(OSError):
                run(host, path, "e"*32)
    state = run(host, path, "f"*32)
    row = state["events"][-1]
    assert row["phase"] == "hold" and row["role"] == "advice"
    assert row["outcome"] == ("interrupted" if crash else "reject")
    assert row["usage"] == (None if crash else usage)
    assert ("disposition" not in state if crash else state["disposition"]["veto"])
    assert run(host, path) == state and len(host.calls) == 1
    assert "CANARY" not in path.read_text()
