"""Replay captured event shapes against the installed Claude adapter, without provider access."""
import importlib.util
import json

import pytest

from rendered import ROOT

spec = importlib.util.spec_from_file_location("build_claude", ROOT / "scripts/build_claude.py")
claude = importlib.util.module_from_spec(spec)
spec.loader.exec_module(claude)
MODEL = "claude-sonnet-5-6"


def terminal(**fields):
    return json.dumps(dict(dict(type="result", is_error=False, subtype="success", modelUsage={MODEL: {}},
                                usage=dict(input_tokens=42, output_tokens=23), result="done"), **fields))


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


LIMIT, CREDITS = dict(result="Usage limit reached", is_error=True), dict(result="Fable requires usage credits", is_error=True)


@pytest.mark.parametrize("before, after", [
    ("{bad event}", ""), ('{"type":"assistant","message":{"content":[42]}}', ""),
    ('{"type":"assistant","message":{"content":[{}]}}', ""),
    ('{"type":"assistant","message":{"content":[{"type":"text","text":7}]}}', ""),
    ('{"type":"assistant","message":{"content":"text"}}', ""), ('{"type":"surprise"}', ""), ("[1]", ""),
    ('{"type":"system","subtype":"init","model":"no such model!"}', ""),
    (terminal(), ""),                             # two results
    ("", '{"type":"assistant","message":{"content":[]}}'), ("", '{"type":"result"}'),      # anything after the result
])
def test_malformed_output_is_invalid_and_never_replayed(before, after):
    """What the reader cannot place makes the whole output invalid: a session whose output is invalid is not
    started again for a usage limit and not given to another model for a refusal."""
    for failure in (LIMIT, CREDITS):
        raw = "\n".join(part for part in (before, terminal(**failure), after) if part)
        stream = claude.Stream(raw)
        assert stream.invalid, raw
        assert not stream.diagnostics(1, 5, str)[1] and not stream.refused(1), raw
    assert not claude.Stream(terminal(**LIMIT)).invalid and claude.Stream(terminal(**LIMIT)).diagnostics(1, 5, str)[1]
    assert claude.Stream(terminal(**CREDITS)).refused(1)


def test_what_a_session_did_and_which_models_answered_are_read():
    tool = '{"type":"assistant","message":{"model":"other","content":[{"type":"tool_use","name":"Edit"}]}}'
    stream = claude.Stream(tool + "\n" + terminal(permission_denials=[dict(tool_name="Bash")]))
    assert stream.acted and stream.denials == 1 and stream.models == {"other", MODEL} and not stream.invalid
    assert claude.Stream(terminal(modelUsage={})).models == set()
    assert claude.Stream(terminal(modelUsage={MODEL: 1})).invalid
    assert claude.Stream("").results == [] and not claude.Stream("").invalid
