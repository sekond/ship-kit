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
