"""Serial provider-neutral controller. Called inside the existing lock and owner service."""
import copy
import importlib.util
import json
import os
from pathlib import Path
import re
import tempfile
import time


def _load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


contract = _load("build_contract")
routing = _load("build_routing")


class Wait(Exception):
    """No eligible approved capacity."""


def save(path, state):
    """Persist the next operation before performing any external write."""
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as out:
        json.dump(state, out, sort_keys=True)
        out.flush()
        os.fsync(out.fileno())
    os.replace(out.name, path)
    if os.name == "posix":
        fd = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def receipt(run, issue, pull, attempt, checkpoint, reviewer):
    return routing.digest([run, issue, pull, attempt, checkpoint, reviewer])


def _feedback(path, state, text=None):
    """Keep scoped findings outside all public events. Bind the private handoff to this run and issue."""
    if text is not None:
        clean = []
        for line in text.splitlines()[:32]:
            if (not line.isprintable() or re.search(
                    r"(?i)secret|token|key\b|password|credential|bearer|canary|https?://|@|[a-z0-9_=-]{32}", line)):
                continue
            clean.append(line[:240])
        row = dict(issue=state["issue"], run=state["run"], head=state["head"],
                   findings="\n".join(clean)[:2000])
        key = state["findings"] = routing.digest(row)
        save(path.with_suffix("." + key + ".private"), row)
    if not state.get("findings"):
        return None
    key = state["findings"]
    if not re.fullmatch("[0-9a-f]{64}", key):
        raise ValueError("invalid handoff")
    row = json.loads(path.with_suffix("." + key + ".private").read_bytes())
    if routing.digest(row) != key or row["issue"] != state["issue"] or row["run"] != state["run"]:
        raise ValueError("stale findings")
    return row["findings"]


def supervise(host, path, run, invocation, pin, expected, merged, *, sleep=time.sleep):
    """Keep the service lock. Only explicit, safe waits qualify for another poll."""
    delays = (30, 120, 300)
    while True:
        state = drive(host, path, run, invocation, pin, expected, merged)
        if state["phase"] != "waiting" or (state["resume"] == "ci" and state["ci"] != "pending"):
            return state
        tries = state.get("deferrals", 0)
        if tries >= len(delays):
            return state
        state["deferrals"] = tries + 1
        save(path, state)
        sleep(delays[tries])


def drive(host, path, run, invocation, pin, expected, merged):
    """Resume only from controller-owned state. A crashed session needs reconciliation."""
    routing.verify(pin, expected)
    if any(not re.fullmatch("[0-9a-f]{32}", value) for value in (run, invocation)):
        raise ValueError("invalid run identity")
    identity = dict(version=1, repo=pin["repo"], run=run, approval=expected, scope=merged)
    if path.exists():
        state = json.loads(path.read_bytes())
        if any(state[k] != v for k, v in identity.items()):
            raise ValueError("wrong checkpoint identity")
        if state["phase"] in ("completed", "hold"):
            return state
        if state["phase"] == "waiting":
            state["phase"] = state.pop("resume")
            state["excluded"] = []
    else:
        state = dict(identity, phase="prepare", index=0, events=[], summary=None, base=merged, head=merged,
                     attempt=0, issue=pin["tasks"][0]["issue"], round=0, ci=None, checkpoint=None)
    state["invocation"] = invocation

    def event(phase, *, role=None, route=None, result=None, elapsed=None, outcome=None, summary_retry=False):
        route = route or {}
        result = result or {}
        row = dict(version=1, run=run, invocation=invocation, issue=state["issue"], phase=phase, role=role,
                   provider=route.get("provider"), model=route.get("model"),
                   actual_model=(result.get("actual") or {}).get("model"),
                   reason=route.get("reason"), reset=route.get("reset"), elapsed_ms=elapsed,
                   attempt=state["attempt"], ci=state["ci"], round=state["round"], checkpoint=state["checkpoint"],
                   outcome=outcome, usage=result.get("usage"), extra_cents=None)
        # A summary retry has its own journal identity, outside the immutable events
        # that determined the body of a possibly already accepted GitHub comment.
        journal = state.setdefault("summary_recovery", []) if summary_retry else state["events"]
        index = len(journal) + (len(state["events"]) if summary_retry else 0)
        row["id"] = routing.digest([run, index, row])
        journal.append(row)
        state["phase"] = phase
        save(path, state)
        return state

    def wait():
        state["resume"] = state["phase"]
        return event("waiting")

    def consult(req, details):
        """A lost advisor verdict is an unresolved hold. Never re-dispatch to reconstruct it."""
        final = {}
        tried = set()

        def dispatch(route):
            if route["model"] in tried or (tried and final["outcome"] not in ("timeout", "capacity", "unavailable")):
                raise ValueError("duplicate consultation")
            if state["attempt"] >= 4 * (pin["rounds"] + 1):
                raise Wait
            state["consulting"] = True
            event("active", **(final or details))
            tried.add(route["model"])
            state["attempt"] += 1
            target = {key: route[key] for key in ("provider", "model")}
            advice = dict(req, requested=target, role="advice", attempt=state["attempt"])
            event("active", role="advice", route=route)
            start = time.monotonic()
            result, changes, _ = host.session(copy.deepcopy(advice), route, {"interruption": details["outcome"]})
            elapsed = int((time.monotonic() - start) * 1000)
            contract.validate_result(advice, result)
            if changes or host.checkpoint(req["issue"], req["base"], req["head"]) != state["checkpoint"]:
                raise ValueError("changed advice checkpoint")
            final.update(role="advice", route=route, result=result, elapsed=elapsed,
                         outcome=result["failure"] or result["decision"])
            return result

        state["disposition"] = host.consult(req, details["outcome"], dispatch)
        state.pop("consulting", None)
        # A recommendation permits one new, independently checked attempt. It is
        # never a review, authorization to merge or permission to replay a crash.
        if (details["outcome"] in ("timeout", "escalate")
                and (state["disposition"] or {}).get("action") == "resolved"
                and final.get("outcome") == "recommend" and not state.get("advised")
                and state["attempt"] < 4 * (pin["rounds"] + 1)):
            state.update(advised=True, receipt=None)
            return event(details["role"], **final)
        return event("hold", **(final or details))

    # Bind this invocation before the first fallible remote read. Keep previous receipts immutable.
    # Once all tasks have merged, freeze the summary inputs across lost acknowledgements.
    if state["index"] < len(pin["tasks"]):
        event(state["phase"])
    else:
        event("prepare", summary_retry=True)
    if hasattr(host, "activated"):
        host.activated()
    if state.get("consulting"):
        return event("hold", role="advice", outcome="interrupted")
    tasks = {t["issue"]: t for t in pin["tasks"]}
    order = state.setdefault("order", list(tasks))
    if sorted(order) != sorted(tasks):
        raise ValueError("invalid task order")
    while state["index"] < len(pin["tasks"]):
        index = state["index"]
        if state["phase"] == "prepare" and state.get("scheduled") != index:
            pending = [tasks[i] for i in order[index:]]
            if len(pending) > 1 and hasattr(host, "first_ready"):
                ready = host.first_ready(pending)
                order.insert(index, order.pop(order.index(ready, index)))
            state.update(scheduled=index, issue=order[index])
            save(path, state)
        task = tasks[order[index]]
        n, base, head = task["issue"], state["base"], state["head"]
        phase = state["phase"]
        already_merged = phase == "merge" and (host.pr(n) or {}).get("merged")
        if not already_merged:
            host.verify(n)
            if host.base() != base:
                raise ValueError("base moved")
        if state.get("pending") is not None:
            proposal = state["pending"]
            if (phase != "active" or proposal["parent"] != head or proposal["attempt"] != state["attempt"]
                    or proposal["checkpoint"] != state["checkpoint"] or state.get("consulting")):
                raise ValueError("unmatched pending proposal")
            recovered = host.proposal_head(n, base, proposal, pending=True)
            state.pop("pending")
            if recovered:
                state.update(head=recovered, proposal=proposal, worker=proposal["worker"],
                             receipt=None, ci=None, feedback=None)
                event("push")
                continue
        if phase != "prepare" and head != base and not already_merged:
            proposal = state.get("proposal")
            if (not proposal or proposal["worker"] != state["worker"]
                    or host.proposal_head(n, base, proposal) != head):
                raise ValueError("unmatched controller proposal")
        if phase == "prepare":
            host.prepare(n, base, head)
            state.pop("disposition", None)
            state.update(advised=False, deferrals=0)
            state.update(issue=n, attempt=0, round=0, worker=None, pull=None, ci=None, excluded=[],
                         receipt=None, proposal=None, checkpoint=None, retries=0, feedback=None, findings=None, failed_checks=[])
            event("implementation")
        elif phase in ("implementation", "review"):
            if state["attempt"] >= 4 * (pin["rounds"] + 1):
                return event("hold", outcome="attempt_limit")
            checkpoint = host.checkpoint(n, base, head)
            if state["excluded"] and checkpoint != state["checkpoint"]:
                raise ValueError("changed fallback checkpoint")
            if head != base and host.pr(n) != state["pull"]:
                raise ValueError("PR changed before dispatch")
            try:
                route = host.select(n, phase, state["excluded"], state["worker"])
            except Wait:
                return wait()
            target = {key: route[key] for key in ("provider", "model")}
            state.update(attempt=state["attempt"] + 1, checkpoint=checkpoint)
            req = dict(version=1, repo=pin["repo"], milestone=pin["launch"]["milestone"], run=run,
                       issue=n, role=phase, attempt=state["attempt"], base=base, head=head, requested=target)
            handoff = dict(findings=_feedback(path, state))
            if phase == "implementation":
                handoff.update(previous=state["feedback"], ci=state["ci"], checkpoint=checkpoint,
                               failed_checks=state["failed_checks"])
            event("active", role=phase, route=route)
            start = time.monotonic()
            result, changes, answer = host.session(copy.deepcopy(req), route, handoff)
            elapsed = int((time.monotonic() - start) * 1000)
            contract.validate_result(req, result)
            if (result["head"] != head or type(changes) is not dict
                    or (changes and (phase != "implementation" or result["decision"] != "implemented"))
                    or ("writes" in task and not changes.keys() <= set(task["writes"]))):
                raise ValueError("invalid proposal")
            if host.checkpoint(n, base, head) != checkpoint:
                raise ValueError("changed attempt checkpoint")
            details = dict(role=phase, route=route, result=result, elapsed=elapsed,
                           outcome=result["failure"] or result["decision"])
            if result["failure"] in ("capacity", "unavailable") and not changes:
                host.refused(target["provider"])
                state["excluded"].append(target["model"])
                event(phase, **details)
                continue
            if result["failure"] or result["decision"] == "escalate":
                if hasattr(host, "consult") and result["failure"] != "access_denied":
                    result_state = consult(req, details)
                    if result_state["phase"] == "hold":
                        return result_state
                    continue
                return event("hold", **details)
            state["excluded"] = []
            if len(result["evidence"]) < 2 or not re.fullmatch("[0-9a-f]{64}", result["evidence"][1]):
                raise ValueError("missing attempt reservation")
            reservation = result["evidence"][1]
            if phase == "implementation":
                if not changes or result["decision"] != "implemented":
                    return event("hold", **details)
                # Persist the intent before touching Git. No file names, contents or raw reply.
                proposal = dict(parent=head, attempt=state["attempt"], checkpoint=checkpoint,
                                worker=target["provider"], digest=routing.digest(changes),
                                reservation=reservation)
                state["pending"] = proposal
                event("active", **details)
                new = host.apply(n, base, head, changes, proposal=proposal)
                state.update(worker=target["provider"], receipt=None, ci=None, feedback=None,
                             head=new, proposal=state.pop("pending"))
                event("push")
            elif result["decision"] == "changes":
                _feedback(path, state, answer)
                state["round"] += 1
                state.update(feedback="changes_requested", receipt=None)
                if state["round"] >= pin["rounds"]:
                    if hasattr(host, "consult") and task["risk"] == "critical":
                        return consult(req, details)
                    return event("hold", **details)
                event("implementation", **details)
            else:
                if result["decision"] != "approve" or changes:
                    return event("hold", **details)
                state["round"] += 1
                state["reviewer"] = dict(target, attempt=state["attempt"], reservation=reservation)
                state["receipt"] = receipt(run, n, state["pull"], state["attempt"], checkpoint, state["reviewer"])
                event("merge", **details)
        elif phase == "push":
            host.push(n, base, head, state["proposal"])
            event("publish")
        elif phase == "publish":
            state["pull"] = host.publish(n, base, head, state["proposal"])
            event("ci")
        elif phase == "ci":
            if state["pull"] != host.pr(n):
                raise ValueError("PR changed")
            poll = host.checks
            if state.get("ci_window") != head:
                # Claim the long poll before it starts. A restart gets one read.
                state["ci_window"] = head
                save(path, state)
                poll = getattr(host, "await_checks", poll)
            state["ci"] = poll(head)
            if state["ci"] == "green":
                state["failed_checks"] = []
                event("review")
            elif state["ci"] == "red" and state["retries"] < 1:
                state["failed_checks"] = host.failed_checks(head) if hasattr(host, "failed_checks") else []
                state.update(retries=1, feedback="failed_checks")
                event("implementation")
            else:
                return wait()
        elif phase == "merge":
            pull = host.pr(n)
            verdict = next((e for e in reversed(state["events"]) if e["role"] is not None), None)
            if not verdict:
                raise ValueError("missing review receipt")
            if (verdict["phase"] != "merge" or verdict["role"] != "review"
                    or verdict["outcome"] != "approve" or verdict["issue"] != n
                    or verdict["actual_model"] != state["reviewer"]["model"]
                    or verdict["provider"] != state["reviewer"]["provider"]
                    or state["reviewer"].get("attempt") != state["attempt"]
                    or verdict["attempt"] != state["attempt"] or verdict["checkpoint"] != state["checkpoint"]
                    or state["pull"]["head"] != head or state["pull"]["base"] != base):
                raise ValueError("unmatched review receipt")
            if state["receipt"] != receipt(run, n, state["pull"], state["attempt"],
                                           state["checkpoint"], state["reviewer"]):
                raise ValueError("stale review")
            if not pull["merged"] and (pull != state["pull"] or host.checks(head) != "green"
                                      or state["checkpoint"] != host.checkpoint(n, base, head)):
                raise ValueError("stale PR or checks")
            approval = dict(state["reviewer"], proposal=state["proposal"], checkpoint=state["checkpoint"])
            sha = host.merge(n, base, head, approval)
            state.update(base=sha, head=sha, index=state["index"]+1)
            event("prepare", outcome="merged")
        else:
            # Never repeat a killed model session or an ambiguous file application.
            if phase == "active" and hasattr(host, "consult"):
                if host.checkpoint(n, base, head) != state["checkpoint"]:
                    raise ValueError("changed interrupted worktree")
                return consult(dict(issue=n, attempt=state["attempt"], run=run,
                    milestone=pin["launch"]["milestone"], repo=pin["repo"], base=base, head=head,
                    version=1), dict(outcome="interrupted"))
            return event("hold", outcome="interrupted")
    if hasattr(host, "retire"):
        host.retire(state["issue"], state["pull"]["head"], state["base"])
    state["summary"] = host.summary(run, state["events"])
    return event("completed", outcome="completed")
