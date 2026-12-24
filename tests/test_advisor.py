"""The recovery advisor can recommend, never reconcile or launch."""
import importlib.util
import json
import subprocess
from types import SimpleNamespace

import pytest

from rendered import ROOT


@pytest.fixture
def advisor():
    spec = importlib.util.spec_from_file_location("build_advisor", ROOT / "scripts/build_advisor.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


FABLE, OPUS = "claude-fable-5-2", "claude-opus-5-6"
CFG = {"advisor_model": FABLE, "advisor_timeout_min": 1, "max_budget_usd": 25}
RUN = "a" * 32


def state(tmp_path):
    (tmp_path / "pending-run").write_text(RUN)
    (tmp_path / "current-run.json").write_text(json.dumps({"repo": "o/r", "run_id": RUN, "invocation_id": "b"*32}))


@pytest.mark.parametrize("first,expected", [
    ("Fable 5.2 requires usage credits.", [FABLE, OPUS]),
    ("Model unavailable", [FABLE, OPUS]),
    ("timeout", [FABLE, OPUS]),
    ("ESCALATE", [FABLE]),
    ("SAFE_TO_RESUME", [FABLE]),
    ("invalid verdict", [FABLE]),
])
def test_recovery_is_read_only(tmp_path, advisor, monkeypatch, first, expected):
    state(tmp_path)
    calls = []

    def run(cmd, **kw):
        model = cmd[cmd.index("--model") + 1]
        calls.append(model)
        assert cmd[cmd.index("--tools") + 1] == ""
        assert "--no-session-persistence" in cmd and "--strict-mcp-config" in cmd
        assert "--disable-slash-commands" in cmd and kw["timeout"] <= 60
        assert kw["cwd"] != tmp_path and "TOKEN" not in kw["env"]
        if first == "timeout" and model == FABLE:
            raise subprocess.TimeoutExpired(cmd, 60)
        text = first if model == FABLE else "ESCALATE"
        failed = text.startswith(("Fable", "Model"))
        payload = dict(is_error=failed, result=text, modelUsage={model: {}})
        return SimpleNamespace(returncode=int(failed), stdout=json.dumps(payload))

    monkeypatch.setenv("TOKEN", "must-stay-local")
    monkeypatch.setattr(advisor.subprocess, "run", run)
    reply = advisor.assess(tmp_path, RUN, "o/r", CFG, "Stopped at CI. Both branches clean.")
    assert calls == expected
    assert (tmp_path / "pending-run").read_text() == RUN
    assert ("SAFE_TO_RESUME" in reply) == (first == "SAFE_TO_RESUME")
    assert expected[-1] in reply


def test_reject_wrong_attempt_and_disabled_advisor(tmp_path, advisor, monkeypatch):
    state(tmp_path)
    monkeypatch.setattr(advisor.subprocess, "run", lambda *a, **k: pytest.fail("unexpected call"))
    for run, repo in [("c"*32, "o/r"), (RUN, "another/repo")]:
        with pytest.raises(ValueError):
            advisor.assess(tmp_path, run, repo, CFG, "Stopped at CI.")
    assert "off" in advisor.assess(tmp_path, RUN, "o/r", dict(CFG, advisor_model=""), "Stopped at CI.")
    assert (tmp_path / "pending-run").read_text() == RUN


def test_fallback_is_bounded(advisor):
    assert advisor.fallback(CFG) == OPUS
    assert not advisor.fallback(dict(CFG, advisor_model=""))
    assert not advisor.fallback(dict(CFG, advisor_model=OPUS))
    assert not advisor.fallback(dict(CFG, advisor_model="custom"))
    assert not advisor.unavailable("the advisor session broke")
    assert advisor.unavailable("Fable 5.2 requires usage credits.")


@pytest.mark.parametrize("error", [
    {"error": "Fable 5.2 requires usage credits."},
    {"errors": ["Fable 5.2 requires usage credits."]},
    {"error": {"message": "Model is unavailable"}},
])
def test_error_fields_and_exhausted_fallback(tmp_path, advisor, monkeypatch, error):
    state(tmp_path)
    calls = []

    def refuse(cmd, **kw):
        calls.append(cmd[cmd.index("--model") + 1])
        return SimpleNamespace(returncode=1, stdout=json.dumps(dict(is_error=True, **error)))

    monkeypatch.setattr(advisor.subprocess, "run", refuse)
    reply = advisor.assess(tmp_path, RUN, "o/r", CFG, "Stopped before review.")
    assert calls == [FABLE, OPUS]
    assert "unavailable" in reply and (tmp_path / "pending-run").read_text() == RUN


def test_changed_marker_invalidates_advice(tmp_path, advisor, monkeypatch):
    state(tmp_path)

    def replace(cmd, **kw):
        (tmp_path / "pending-run").write_text("f"*32)
        payload = dict(is_error=False, result="SAFE_TO_RESUME", modelUsage={FABLE: {}})
        return SimpleNamespace(returncode=0, stdout=json.dumps(payload))

    monkeypatch.setattr(advisor.subprocess, "run", replace)
    with pytest.raises(ValueError, match="mismatch"):
        advisor.assess(tmp_path, RUN, "o/r", CFG, "Stopped at CI.")


def test_no_fallback_after_negative_assessment_even_on_nonzero_exit(tmp_path, advisor, monkeypatch):
    state(tmp_path)
    calls = []

    def run(cmd, **kw):
        calls.append(cmd[cmd.index("--model") + 1])
        payload = dict(is_error=True, result="ESCALATE\nModel unavailable during a push.")
        return SimpleNamespace(returncode=1, stdout=json.dumps(payload))

    monkeypatch.setattr(advisor.subprocess, "run", run)
    assert "Escalate to owner" in advisor.assess(tmp_path, RUN, "o/r", CFG, "Stopped at CI.")
    assert calls == [FABLE]
