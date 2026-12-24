"""Replay machine events without installing a CLI or sending a prompt."""
import importlib.util
import json
from pathlib import Path

import pytest

KIT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("build_codex", KIT / "templates/scripts/build_codex.py")
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)
REQUEST = json.loads((KIT / "tests/fixtures/build-contract-v1.json").read_text())["request"]


def case(role="review", decision="approve", **override):
    req = dict(REQUEST, role=role, requested={"provider": "codex", "model": "gpt-6.2-astra"})
    answer = {k: req[k] for k in ("issue", "attempt", "run", "base", "head")}
    answer.update(decision=decision, summary="private CANARY", files=[])
    answer.update(override)
    events = [{"type": "thread.started", "thread_id": "id", "model": "gpt-6.2-astra"},
              {"type": "turn.started"},
              {"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(answer)}},
              {"type": "turn.completed", "usage": {"input_tokens": 40, "output_tokens": 7, "cached_input_tokens": 2}}]
    return req, events


def decode(req, rows, code=0):
    raw = "\n".join(map(json.dumps, rows))
    result, payload = adapter.normalize(req, raw, code, head=req["head"], evidence=["event-1"])
    assert "CANARY" not in json.dumps(result)
    return result, payload


@pytest.mark.parametrize("role,decision", [("review", "changes"), ("review", "approve"),
                                           ("advice", "reject"), ("implementation", "implemented")])
def test_structured_session(role, decision):
    req, events = case(role, decision)
    result, payload = decode(req, events)
    assert result["decision"] == decision and result["usage"]["input_tokens"] == 40
    assert payload["summary"] == "private CANARY"
    assert adapter.schema(req)["additionalProperties"] is False


@pytest.mark.parametrize("bad", [{"head": "d"*40}, {"issue": True}, {"attempt": 2},
                                 {"files": [{"path": "x", "content": "x"}]}, {"tools": True}])
def test_stale_or_unauthorized(bad):
    assert decode(*case(**bad))[0]["failure"] == "invalid_response"


@pytest.mark.parametrize("failure", ["wrong", "unknown", "empty", "no_final", "twice", "early",
                                     "failed", "after", "tools", "invalid", "error", "reordered"])
def test_no_false_success(failure):
    req, events = case()
    if failure == "wrong":
        events[0]["model"] = "other"
    elif failure == "unknown":
        del events[0]["model"]
    elif failure == "empty":
        events.clear()
    elif failure == "no_final":
        del events[2]
    elif failure == "twice":
        events.insert(2, events[2])
    elif failure == "early":
        events.pop()
    elif failure == "failed":
        events[-1] = {"type": "turn.failed", "error": {"message": "rate limit"}}
    elif failure == "after":
        events.append({"type": "turn.failed"})
    elif failure == "tools":
        events.insert(2, {"type": "item.started", "item": {"type": "command_execution"}})
    elif failure == "invalid":
        events[2]["item"]["text"] = "{"
    elif failure == "error":
        events.insert(2, {"type": "error", "message": "retrying"})
    else:
        events.reverse()
    result, payload = decode(req, events)
    assert result["failure"] in ("invalid_response", "access_denied") and payload is None


@pytest.mark.parametrize("code,state", [(None, "timeout"), (-9, "interrupted"), (1, "invalid_response")])
def test_exit(code, state):
    assert decode(*case(), code)[0]["failure"] == state


def test_thread_identity_and_attested_model():
    req, events = case()
    events[0]["thread_id"] = True
    assert decode(req, events)[0]["failure"] == "invalid_response"
    req, events = case()
    events[2]["model"] = events[0].pop("model")
    assert decode(req, events)[0]["failure"] == "invalid_response"
    req, events = case()
    events[1]["model"] = "other"
    assert decode(req, events)[0]["failure"] == "invalid_response"


@pytest.mark.parametrize("cause,state", [("usage limit reached", "capacity"), ("login expired", "access_denied"),
                                         ("model not available", "unavailable"), ("error", "invalid_response")])
def test_no_answer(cause, state):
    req, events = case()
    assert decode(req, events[:2]+[{"type": "turn.failed", "error": {"message": cause}}], 1)[0]["failure"] == state
