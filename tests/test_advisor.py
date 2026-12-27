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


def loop_for(advisor, issue, config=None):
    """What `closed` and `about` read of the loop: the risk screen, the configuration and the issue as it reads now."""
    spec = importlib.util.spec_from_file_location("build_risk", ROOT / "scripts/build_risk.py")
    risk = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(risk)
    return SimpleNamespace(scope=SimpleNamespace(risk=risk), CONFIG=config or {"sensitive_paths": []},
                           live_issue=lambda n: issue)


def row(body, who="OWNER"):
    return {"body": body, "authorAssociation": who}


@pytest.mark.parametrize("text, subject", [
    ("How much should the export cost? Recommended: 5 euros per month.", "money"),
    ("Which fee applies per export?", "money"), ("Free or 5 EUR a month?", "money"),
    ("What discount do annual customers get?", "money"), ("CSV, and it costs $5.", "money"),
    ("Wie hoch ist der Preis?", "money"), ("Quel est le prix ?", "money"), ("Kostet der Export etwas?", "money"),
    ("Which private key signs the file?", "authentication or secrets"),
    ("Should users stay logged in for 30 days?", "authentication or secrets"),
    ("Soll der Nutzer angemeldet bleiben?", "authentication or secrets"),
    ("Who may see it: only admins?", "authentication or secrets"),
    ("Should the export keep the API token in a cookie?", "authentication or secrets"),
    # #427, the plain questions the second review of #404 still got through
    ("Should the export be free?", "money"), ("The first export is free, right?", "money"),
    ("Should it stay free for members?", "money"), ("Est-ce que ça coûte quelque chose ?", "money"),
    ("Does the user log on with a code?", "authentication or secrets"),
    ("Should the shop accept credit cards?", "money"), ("Which VAT rate applies?", "money"),
    ("5EUR or 6EUR?", "money"), ("10usd per seat?", "money"), ("Combien coûte l'export ?", "money"),
    ("Mit oder ohne MwSt?", "money"),
    ("Should a visitor need an account?", "authentication or secrets"),
    ("Must the user log on again?", "authentication or secrets"), ("Should users log on at start?", "authentication or secrets"),
    ("Are members logged off after 30 minutes?", "authentication or secrets"),
    ("Should we create an account for each visitor?", "authentication or secrets"),
    ("Need an account for exports?", "authentication or secrets"), ("A one-time code or a link?", "authentication or secrets"),
    ("Wie soll der Kontoname lauten?", "authentication or secrets"),
    ("Is it free to use?", "money"), ("Is the export free for members?", "money"), ("5euro or EUR6?", "money"),
    ("USD10 per seat?", "money"), ("Nur mit Kreditkarte?", "money"), ("Mit Umsatzsteuer?", "money"),
    ("Which OTP provider?", "authentication or secrets"), ("Braucht man ein Benutzerkonto?", "authentication or secrets")])
def test_a_question_about_money_or_a_login_in_everyday_words_is_the_owners(advisor, text, subject):
    """The review of #404: the plan's word signals know `price` and `token`, and a question asks in other words."""
    assert advisor.about(loop_for(advisor, {}), text) == [subject]


@pytest.mark.parametrize("text", [
    "CSV or Parquet? Recommended: CSV.", "Should the sign of a negative value be kept?", "Use $HOME in the pattern?",
    "Should I pin the dependency or keep the function signature?", "Sort key ascending or descending?",
    "What is the refresh rate, 5 per minute?", "Should --units print one line or one unit per line?",
    # #427: the new words leave these to the advisor
    "Should the note be free text or a list?", "Is the queue free of duplicates?", "Should the cache be free to grow?",
    "Should the parser take the offset into account?", "Does the total account for skipped rows?",
    "Should errors go to the log on the server or to stderr?", "Keep the log on disk?", "Use the lock-free queue?",
    "5 EUROPEAN formats or 6?", "Is the vatican list needed?", "Should free space be checked first?",
    "Should the port be free before start?", "Should logging on Windows use CRLF?", "Log off-by-one errors?",
    "Should it log on every request?", "Should the couture page stay?", "Is the slot free after the test?",
    "Turn the log off.", "Should it log on after each run?", "Is logging off by default?",
    "Does the total account for skipped rows?", "Is the slot free for the next job?"])
def test_an_ordinary_question_is_not_taken_for_one_about_money_or_a_login(advisor, text):
    assert advisor.about(loop_for(advisor, {}), text) == []


def test_a_comment_the_build_did_not_post_never_stands_for_its_own(advisor):
    """#427: after a failed call only a new comment by a writer with exactly the posted text counts, and a read
    that fails says no."""
    text, rows = "**The build goes on.** token-1", []
    loop = SimpleNamespace(asked=lambda n: {"comments": rows}, redact=lambda s: s.replace("token-1", "[redacted]"))
    said = "**The build goes on.** [redacted]"
    rows[:] = [{"id": "c1", "body": said, "authorAssociation": "OWNER"}]
    assert advisor.stands(loop, 1, text, set()) and not advisor.stands(loop, 1, text, {"c1"}), "an older comment is none"
    for other in ({"id": "c2", "body": said, "authorAssociation": "NONE"}, {"id": "c2", "body": said + " And more.", "authorAssociation": "OWNER"},
                  {"id": "c2", "body": text, "authorAssociation": "OWNER"}, {"id": "c2", "body": "> " + said, "authorAssociation": "MEMBER"}):
        rows[:] = [other]
        assert not advisor.stands(loop, 1, text, set()), other
    for error in (advisor.subprocess.CalledProcessError(1, ["gh"]), advisor.subprocess.TimeoutExpired(["gh"], 1),
                  ValueError("no JSON"), OSError("no gh")):
        def fails(n, error=error):
            raise error
        assert not advisor.stands(SimpleNamespace(asked=fails, redact=str), 1, text, set())
    assert not advisor.stands(SimpleNamespace(asked=lambda n: [], redact=str), 1, text, set())


def test_an_issue_that_is_sensitive_by_its_label_stays_with_the_owner(advisor):
    """#402: the plan sent this issue to the council for its label, so the advisor decides nothing on it."""
    plain = "[question] CSV or Parquet?"
    for labels in (["ready", "security"], [{"name": "ready"}, {"name": "billing"}]):
        issue = {"title": "Export", "body": "Files: src/export.py\n", "labels": labels}
        assert advisor.closed(loop_for(advisor, issue), 1, [row(plain)]).startswith("the issue is sensitive: ")
    issue = {"title": "Export", "body": "Files: src/export.py\n", "labels": [{"name": "ready"}, {"name": "site"}]}
    assert advisor.closed(loop_for(advisor, issue), 1, [row(plain)]) == ""


def test_every_question_by_someone_with_write_access_is_screened_and_nobody_elses(advisor):
    issue = {"title": "Export", "body": "Files: src/export.py\n"}
    loop = loop_for(advisor, issue)
    price, plain = "[question] What price should the export have?", "[question] CSV or Parquet?"
    assert advisor.closed(loop, 1, [row(plain)]) == ""
    assert advisor.closed(loop, 1, [row(price), row(plain)]) == "a question on the issue is about money"
    assert advisor.closed(loop, 1, [row(price), row(plain, "NONE")]) == "a question on the issue is about money"
    assert advisor.closed(loop, 1, [row(price, "NONE"), row(plain)]) == "", "an outsider's words close nothing"
    assert advisor.closed(loop, 1, [row(plain, "NONE")]) == "the worker left no `[question]` comment"
    assert advisor.closed(loop, 1, [row("Thanks. [question] is a tag.")]) == "the worker left no `[question]` comment"
    assert advisor.closed(loop_for(advisor, {}), 1, [row(plain)]) == "the issue could not be read"
    sensitive = loop_for(advisor, issue, {"sensitive_paths": ["src/export.py"]})
    assert advisor.closed(sensitive, 1, [row(plain)]).startswith("the issue is sensitive: ")
