"""Use the rendered scope gate with local council service responses and no network."""
import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

from harness import KIT, EXAMPLE


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def scripts(tmp_path_factory):
    repo = tmp_path_factory.mktemp("render")
    shutil.copy(EXAMPLE, repo / ".ship-kit.yml")
    subprocess.run([sys.executable, str(KIT / "sync.py"), str(repo)], check=True)
    return repo / "scripts"


@pytest.fixture
def plan(tmp_path, scripts):
    docs = tmp_path / "docs/prd"
    docs.mkdir(parents=True)
    (docs / "ui.md").write_text("Adjust footer spacing")
    (tmp_path / ".build").mkdir()
    scope = load(scripts / "build_scope.py")
    loop = SimpleNamespace(ROOT=tmp_path, REPO="example/app", scope=scope, TRACKING_PREFIX="Build: ",
                           CONFIG={"advisor_model": "", "required_checks": ["tests"]},
                           blockers=lambda i: [], input_names=lambda i: [], needs_env=lambda i: [], NEEDS=None)
    rows = [{"number": 2, "title": "Correct typo in footer", "body": "Files: app/auth.py"}]
    milestone = {"number": 1, "title": "UI"}
    return SimpleNamespace(loop=loop, scope=scope, milestone=milestone, rows=rows,
                           prd=docs / "ui.md", decision=docs / "ui.council.md",
                           report=tmp_path / ".build/council-ui.json",
                           manifest=lambda: scope.manifest(loop, milestone, "ui", rows))


def proposal(p):
    return p.scope.proposal_id(p.scope.proposal(p.loop, p.milestone, "ui", p.rows))


def record(p, change=lambda members: None, **extra):
    key = proposal(p)
    members = [{"model": name, "response": f"Checked {area} against the tests.\nScope: {key}\nVERDICT: SOUND"}
               for name, area in zip(["openai/gpt", "google/gemini", "xai/grok"], ["login", "timeouts", "forms"])]
    change(members)
    p.report.write_text(json.dumps({"stage1": members, **extra}))
    report = hashlib.sha256(p.report.read_bytes()).hexdigest()
    p.decision.write_text(f"Council complete: {key} report {report}\n## Orchestrator response\n"
                          "No revisions requested for the login form.")


@pytest.mark.parametrize("body", [
    "Update payments", "Files: src/auth/Login.tsx", "Change access control", "Write stored data",
    "Save user preferences", "Files: data/migrations/next.sql", "Use a new data source", "Source: partner",
    "Fix checkout", "Files: src/importer.py", "unknown risk",
])
def test_sensitive_issue_with_advisor_off_cannot_freeze(plan, body):
    plan.rows[0]["body"] = body
    with pytest.raises(ValueError, match="council"):
        plan.manifest()


def test_cosmetic_plan_is_lightweight_until_advisor_escalates_or_prd_changes(plan):
    plan.rows[0]["body"] = "Files: styles.css"
    assert plan.manifest()["decision"]["kind"] == "low"
    advisor = plan.prd.with_suffix(".advisor.md")
    advisor.write_text("COUNCIL: yes — check impact")
    with pytest.raises(ValueError, match="council"):
        plan.manifest()
    advisor.write_text("Advisor not reached")
    plan.prd.write_text("Adjust footer spacing and rotate credentials")
    with pytest.raises(ValueError, match="council"):
        plan.manifest()


@pytest.mark.parametrize("change", [
    lambda m: m.pop(), lambda m: m[1].update(model="other/GPT"), lambda m: m[1].update(model=" "),
    lambda m: m[1].update(response=None), lambda m: m[1].update(response="VERDICT: SOUND"),
    lambda m: m[1].update(response=m[0]["response"]), lambda m: m[1].update(error="timeout"),
    lambda m: m[1].update(status="pending"), lambda m: m[1].update(model="bad model/gemini"),
    lambda m: m[1].update(response=m[1]["response"].replace("SOUND", "REVISE")),
    lambda m: m[1].update(response="VERDICT: REVISE\n" + m[1]["response"]),
    lambda m: m[1].update(response=m[1]["response"].replace("Scope: ", "Scope: stale")),
    lambda m: m.append({"model": "extra", "response": "pending"}),
])
def test_partial_duplicate_unresolved_or_stale_council_is_held(plan, change):
    record(plan, change)
    with pytest.raises(ValueError, match="council"):
        plan.manifest()


@pytest.mark.parametrize("extra", [
    {"status": "pending"}, {"stage3": {"response": "New blocker.\nVERDICT: REVISE"}},
    {"stage3": {"error": "unavailable"}}, {"stage3": None},
])
def test_unresolved_report_holds_even_with_three_complete_responses(plan, extra):
    record(plan, **extra)
    with pytest.raises(ValueError, match="council"):
        plan.manifest()


def test_changed_decision_or_late_result_invalidates_owner_exception(plan):
    record(plan, stage3={"response": "Resubmit with corrected prices.\nVERDICT: REVISE"})
    key = hashlib.sha256(plan.report.read_bytes()).hexdigest()
    plan.decision.write_text(f"Owner exception: waive council for {proposal(plan)} report {key} because "
                             "Production prices remain unchanged by the typo fix.")
    assert plan.manifest()["decision"]["kind"] == "owner"
    plan.report.write_text("changed")
    with pytest.raises(ValueError, match="council"):
        plan.manifest()


def test_unresolved_or_truncated_orchestrator_response_is_held(plan):
    record(plan)
    header = plan.decision.read_text().split("No revisions")[0]
    for incomplete in ("", "pending", "left for the owner: confirm account handling"):
        plan.decision.write_text(header + incomplete)
        with pytest.raises(ValueError, match="council"):
            plan.manifest()


def test_council_binds_prd_issues_and_report_without_copying_private_text(plan):
    record(plan)
    data = plan.manifest()
    assert data["decision"]["kind"] == "council"
    assert "Checked login" not in json.dumps(data) and "Files: app/auth.py" not in json.dumps(data)
    plan.rows[0]["body"] += " plus a test"
    with pytest.raises(ValueError, match="council"):
        plan.manifest()
    record(plan)
    plan.prd.write_text("New billing form")
    with pytest.raises(ValueError, match="council"):
        plan.manifest()


def test_only_explicit_owner_exception_for_this_proposal_with_rationale(plan):
    prefix = f"Owner exception: waive council for {proposal(plan)} report none because "
    for bad in ["go", prefix, prefix + "go", prefix + "pending", prefix + "approved", prefix + "yes just go"]:
        plan.decision.write_text(bad)
        with pytest.raises(ValueError, match="council"):
            plan.manifest()
    plan.decision.write_text(prefix + "Council service outage during urgent login repair")
    assert plan.manifest()["decision"]["kind"] == "owner"
    plan.milestone["number"] = 2
    with pytest.raises(ValueError, match="council"):
        plan.manifest()
