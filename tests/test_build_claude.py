"""Replay captured event shapes against the installed Claude adapter, without provider access."""
import importlib.util
import json

import pytest

from rendered import KIT, ROOT

spec = importlib.util.spec_from_file_location("build_claude", ROOT / "scripts/build_claude.py")
claude = importlib.util.module_from_spec(spec)
spec.loader.exec_module(claude)
REQUEST = json.loads((KIT / "tests/fixtures/build-contract-v1.json").read_text())["request"]
MODEL = REQUEST["requested"]["model"]
CONFIG = dict(advisor_model="custom", max_budget_usd=7, max_turns=3)
USAGE = dict(input_tokens=42, output_tokens=23)


def payload(decision="approve", **fields):
    identity = {key: REQUEST[key] for key in ("issue", "attempt", "run", "base", "head")}
    return dict(dict(identity, decision=decision, summary="Private assessment", files=[]), **fields)


def terminal(body=None, **fields):
    return json.dumps(dict(dict(type="result", is_error=False, subtype="success", modelUsage={MODEL: {}},
                                usage=USAGE, result=json.dumps(payload() if body is None else body)), **fields))


def normalize(raw, code=0, req=REQUEST):
    return claude.normalize(req, raw, code, head=req["head"], evidence=["attempt/1"])


def test_no_tools_or_ambient_configuration():
    cmd = claude.command(REQUEST, dict(CONFIG, effort="high"))
    assert cmd[:2] == ["claude", "-p"]
    for key, value in (("--tools", ""), ("--setting-sources", ""), ("--model", MODEL),
                       ("--max-budget-usd", "7"), ("--max-turns", "3"), ("--output-format", "stream-json"),
                       ("--effort", "high"), ("--mcp-config", '{"mcpServers":{}}'), ("--permission-mode", "dontAsk")):
        assert cmd[cmd.index(key) + 1] == value
    assert {"--strict-mcp-config", "--no-session-persistence", "--disable-slash-commands", "--verbose"} <= set(cmd)
    assert not {"--continue", "--resume", "--dangerously-skip-permissions"} & set(cmd)
    for request in [dict(REQUEST, requested=dict(provider="codex", model=MODEL)), dict(REQUEST, spend=True),
                    dict(REQUEST, role="advice")]:
        with pytest.raises(ValueError):
            claude.command(request, dict(CONFIG, advisor_model=""))
    for bad in [dict(max_turns=0), dict(max_budget_usd=True), dict(max_budget_usd=float("nan"))]:
        with pytest.raises(ValueError):
            claude.command(REQUEST, dict(CONFIG, **bad))


@pytest.mark.parametrize("role,decision", [
    ("planning", "planned"), ("implementation", "implemented"), ("review", "approve"),
    ("review", "changes"), ("advice", "reject"), ("advice", "escalate"), ("advice", "recommend"),
])
def test_substantive_verdict_survives_outage_words(role, decision):
    req = dict(REQUEST, role=role)
    files = [dict(path="app.txt", content="new")] if role == "implementation" else []
    answer = payload(decision, summary="Private assessment of usage limit and model unavailable", files=files)
    start = json.dumps(dict(type="system", subtype="init", model=MODEL))
    result, body = normalize(start + "\n" + terminal(answer), req=req)
    assert body == answer and result["decision"] == decision and result["failure"] is None
    assert result["actual"] == req["requested"] and result["usage"] == USAGE
    assert result["request"] == req and result["request"]["requested"] is not req["requested"]
    assert "Private" not in str(result) and "app.txt" not in str(result)


@pytest.mark.parametrize("raw,code,expected", [
    ("", 0, "invalid_response"), ("{bad event}", 0, "invalid_response"),
    (b"\xff", 0, "invalid_response"),
    ('{"type":"assistant","message":{"content":[42]}}\n' + terminal(), 0, "invalid_response"),
    ('{"type":"assistant","message":{"content":[{}]}}\n' + terminal(), 0, "invalid_response"),
    ('{"type":"system","subtype":"init","model":"review-model"}\n' + terminal(modelUsage={}), 0, "invalid_response"),
    (terminal() + "\n" + terminal(), 0, "invalid_response"), (terminal(), 1, "invalid_response"),
    (terminal(), None, "timeout"), (terminal(), -15, "interrupted"),
    (terminal(permission_denials=[dict(tool_name="Bash")]), 0, "access_denied"),
    (terminal(result="Not logged in", is_error=True), 1, "access_denied"),
    (terminal(result="", error={"message": "Permission denied"}, is_error=True), 1, "access_denied"),
    (terminal(result="OAuth token expired", is_error=True), 1, "access_denied"),
    (terminal(result="Fable requires usage credits", is_error=True), 1, "access_denied"),
    (terminal(result="Usage limit reached", is_error=True), 1, "capacity"),
    (terminal(result="", error={"message": "Rate limit reached"}, is_error=True), 1, "capacity"),
    (terminal(result="Model unavailable", is_error=True), 1, "unavailable"),
    (terminal(result="ESCALATE\nModel unavailable", is_error=True), 1, "invalid_response"),
    (terminal(subtype="error_max_turns"), 0, "invalid_response"),
    (terminal(modelUsage={}), 0, "invalid_response"),
    (terminal(usage=dict(input_tokens=True, output_tokens=1)), 0, "invalid_response"),
    ('{"type":"assistant","message":{"content":[{"type":"tool_use"}]}}\n' + terminal(), 0, "access_denied"),
])
def test_failure_never_carries_a_verdict_or_files(raw, code, expected):
    result, body = normalize(raw, code)
    assert body is None and (result["decision"], result["failure"]) == ("failed", expected)
    assert "Private" not in str(result)


def test_substitution_cannot_be_attributed_to_requested_model():
    event = json.dumps(dict(type="assistant", message=dict(model="other", content=[])))
    for raw in [event + "\n" + terminal(), terminal(modelUsage={"other": {}})]:
        result, body = normalize(raw)
        assert result["actual"] is None and result["failure"] == "invalid_response" and body is None
        assert "model-mismatch" in result["evidence"]


def test_unknown_usage_from_private_capture():
    reply = json.loads(terminal())
    del reply["usage"]
    result, body = normalize(json.dumps(reply).encode())
    assert result["usage"] is None and body == payload()


@pytest.mark.parametrize("answer", [
    payload(attempt=True), payload(attempt=2), payload(issue=10), payload(head="a"*40), payload(run="other"),
    payload(base="b"*40), payload(files=[dict(path="app.txt", content="write")]),
    payload(merge=True), payload("implemented"), payload(summary=""), "approve", None,
])
def test_malformed_or_stale_response(answer):
    result, body = normalize(terminal(result=json.dumps(answer)))
    assert body is None and result["failure"] == "invalid_response"


def test_legacy_replay_only_before_activity():
    failed = terminal(result="Usage limit reached", is_error=True)
    tool = json.dumps(dict(type="assistant", message=dict(content=[dict(type="tool_use", name="Edit")])))
    assert claude.Stream(failed).diagnostics(1, 5, str)[1] == "Usage limit reached"
    assert not claude.Stream(tool + "\n" + failed).diagnostics(1, 5, str)[1]
    credits = terminal(result="Fable requires usage credits", is_error=True)
    assert claude.Stream(credits).refused(1)
    assert not claude.Stream(tool + "\n" + credits).refused(1)
    assert not claude.Stream(credits).refused(-15)


@pytest.mark.parametrize("reason", ["Usage limit reached", "Fable requires usage credits"])
def test_synthetic_error_requires_matching_terminal_refusal(reason):
    def replay(text):
        evt = dict(type="assistant", error="rate_limit", message=dict(
            model="<synthetic>", content=[dict(type="text", text=text)]))
        return claude.Stream(json.dumps(evt) + "\n" + terminal(result=reason, is_error=True))
    for text, expected in [(reason, True), ("REVISE: a real objection", False)]:
        stream = replay(text)
        assert bool(stream.refused(1) or stream.diagnostics(1, 5, str)[1]) == expected


@pytest.mark.parametrize("files", [
    [dict(path="app.txt", content="", run=True)], [dict(path="app.txt", content=123)],
    [dict(path="app.txt", content="")] * 2, [dict(path="../app.txt", content="")],
])
def test_invalid_implementation_proposals(files):
    result, body = normalize(terminal(payload("implemented", files=files)), req=dict(REQUEST, role="implementation"))
    assert body is None and result["failure"] == "invalid_response"
