"""The /build preflight (templates/scripts/build_preflight.py), rendered into a repository and run where
/build runs it: in the main checkout, on the milestone's issues as JSON. Each of the three checks from #255
gets an issue with the gap and one without."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from harness import Harness, git

BUILDER = 'OUT = DATA / "fleet_de.json"\nOUT.write_text("{}")\n'
READER = 'rows = json.load(open(DATA / "fleet_de.json"))\n'


def run(h: Harness, issues: list[dict]) -> tuple[int, str]:
    (h.repo / "issues.json").write_text(json.dumps(issues))
    out = subprocess.run([sys.executable, "scripts/build_preflight.py", "issues.json"], cwd=h.repo,
                         capture_output=True, text=True)
    return out.returncode, out.stdout + out.stderr


def repo(tmp_path: Path, files: dict[str, str] | None = None, **build) -> Harness:
    tmp_path.mkdir(parents=True, exist_ok=True)
    h = Harness(tmp_path, build={"required_checks": ["tests"],
                                 "contract_generated": ["site/data/answers_*.json"], **build})
    for rel, text in (files or {}).items():
        (h.repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (h.repo / rel).write_text(text)
    git("add", "-A", cwd=h.repo)
    git("commit", "-q", "-m", "fixtures", "--allow-empty", cwd=h.repo)
    return h


def issue(n: int, body: str) -> dict:
    return {"number": n, "title": f"Issue {n}", "body": body}


def test_a_clean_milestone_passes(tmp_path: Path) -> None:
    h = repo(tmp_path)
    code, out = run(h, [issue(1, "Files: src/app.py\n")])
    assert code == 0 and "preflight: ok" in out


def test_preflight_names_self_and_mutual_dependencies(tmp_path: Path) -> None:
    h = repo(tmp_path)
    for tasks, why in [([issue(8, "Blocked by #8")], "#8 -> #8"),
                       ([issue(8, "Blocked by: #9"), issue(9, "**Blocked by** #8")], "#8 -> #9 -> #8")]:
        code, out = run(h, tasks)
        assert code == 1 and why in out, out


def scope_command(h, *args):
    return subprocess.run([sys.executable, "scripts/build_preflight.py", *args], cwd=h.repo,
                          capture_output=True, text=True, env=h.env())


def owner_decision(h):
    result = scope_command(h, "snapshot", "1", "m1")
    result.check_returncode()
    proposal = re.search(r"proposal ([a-f0-9]{64})", result.stdout)[1]
    (h.repo / "docs/prd/m1.council.md").write_text(
        f"Owner exception: waive council for {proposal} report none because "
        "Private fixtures cannot leave the test environment")


@pytest.mark.parametrize("listed", [None, ["src/auth/"]])
def test_a_label_that_names_a_sensitive_subject_sends_the_plan_to_the_council(tmp_path, listed):
    """#402: the lane calls an issue sensitive for such a label, so the plan's gate asks for the council for it
    too, with or without a list. The snapshot records that label and no other: a flow label may change after it."""
    build = {} if listed is None else {"sensitive_paths": listed}
    plain = repo(tmp_path / "plain", {"docs/prd/m1.md": "Adjust footer spacing"}, advisor_model="", **build)
    plain.issue(1, "site", files="site/footer.css")
    result = scope_command(plain, "snapshot", "1", "m1")
    assert result.returncode == 0 and "council required: no" in result.stdout, result.stdout
    assert all("labels" not in row for row in json.loads((plain.repo / ".build/issues-m1.json").read_text()))
    h = repo(tmp_path / "marked", {"docs/prd/m1.md": "Adjust footer spacing"}, advisor_model="", **build)
    h.issue(1, "site", files="site/footer.css", labels=("ready", "security"))
    result = scope_command(h, "snapshot", "1", "m1")
    assert result.returncode == 0 and "council required: auth/security" in result.stdout, result.stdout
    assert [row["labels"] for row in json.loads((h.repo / ".build/issues-m1.json").read_text())] == [["security"]]
    blocked = scope_command(h, "freeze", "1", "m1")
    assert blocked.returncode == 1 and "council" in blocked.stdout
    state = json.loads(h.state.read_text())
    state["issues"]["1"]["labels"] = ["feature", "P2", "site", "in-progress", "security"]
    h.state.write_text(json.dumps(state))
    again = scope_command(h, "freeze", "1", "m1")                 # the flow label changed: still the same snapshot
    assert again.returncode == 1 and "issues changed" not in again.stdout and "council" in again.stdout
    state["issues"]["1"]["labels"] = ["feature", "P2", "site", "ready"]
    h.state.write_text(json.dumps(state))
    gone = scope_command(h, "freeze", "1", "m1")                  # the label was taken off: the snapshot is repeated
    assert gone.returncode == 1 and "issues changed after consultation" in gone.stdout, gone.stdout


ROUTED = """
import json, sys
sys.path.insert(0, "scripts")
import build_preflight
loop = build_preflight.load_loop()
routing = loop.helper("build_routing")
_, rows = loop.scope.snapshot(loop, 1)
_, marked = loop.scope.snapshot(loop, 1, marked=True)
pin = {"tasks": [{"issue": row["number"], "task": routing.digest(row)} for row in rows], "launch": {"milestone": 1}}
for row in rows:
    routing.check_live(pin, row["number"], loop.gh("api", f"repos/{loop.REPO}/issues/{row['number']}", js=True))
print(json.dumps([rows, marked]))
"""


def test_a_sensitive_label_changes_no_row_another_reader_hashes(tmp_path):
    """#402: the routed controller, the remote build and the client hash a snapshot row of four keys and
    compare it with the live issue (build_routing.check_live). Only the plan's preflight asks for the labels."""
    h = repo(tmp_path, {"docs/prd/m1.md": "Adjust footer spacing"}, advisor_model="")
    h.issue(1, "site", files="site/footer.css", labels=("ready", "security"))
    h.issue(2, "site", files="site/header.css")
    done = subprocess.run([sys.executable, "-B", "-c", ROUTED], cwd=h.repo, capture_output=True, text=True, env=h.env())
    assert done.returncode == 0, done.stderr
    rows, marked = json.loads(done.stdout.splitlines()[-1])
    assert [sorted(row) for row in rows] == [["body", "number", "reopened", "title"]] * 2
    assert [row.get("labels") for row in marked] == [["security"], None]
    assert [{k: v for k, v in row.items() if k != "labels"} for row in marked] == rows


@pytest.mark.parametrize("outage", [False, True])
def test_preflight_holds_pending_and_late_results_through_pin_and_restart(tmp_path, outage):
    h = repo(tmp_path, {"docs/prd/m1.md": "Adjust footer spacing"}, advisor_model="")
    h.issue(1, "site", extra="Correct typo in footer")
    scope_command(h, "snapshot", "1", "m1").check_returncode()
    pending = h.repo / ".build/council-m1.pending"
    pending.touch()
    blocked = scope_command(h, "freeze", "1", "m1")
    assert blocked.returncode == 1 and "council" in blocked.stdout
    pending.unlink()
    scope_command(h, "freeze", "1", "m1").check_returncode()
    (h.repo / "docs/prd/m1.md").write_text("Adjust payment form")
    blocked = scope_command(h, "freeze", "1", "m1")
    assert blocked.returncode == 1 and "council" in blocked.stdout
    result = scope_command(h, "snapshot", "1", "m1")
    key = re.search(r"proposal ([a-f0-9]{64})", result.stdout)[1]
    report = h.repo / ".build/council-m1.json"
    if outage:
        report.with_suffix(".in.json").write_text(json.dumps({"content": f"Brief\nScope: {key}\n\n===== PRD =====\nAdjust payment form"}))
        report.write_text(json.dumps({"stage1": [], "stage2": [], "metadata": {},
                                      "stage3": {"model": "error", "response": "All models failed to respond. Please try again."}}))
    else:
        report.write_text(json.dumps({"stage1": [
            {"model": model, "response": f"Checked {area} against spec\nScope: {key}\nVERDICT: SOUND"}
            for model, area in [("gpt", "pricing"), ("gemini", "currency"), ("grok", "rounding")]]}))
        receipt = hashlib.sha256(report.read_bytes()).hexdigest()
        decision = h.repo / "docs/prd/m1.council.md"
        decision.write_text(f"Council complete: {key} report {receipt}\n## Orchestrator response\n"
                            "Pricing, currency and rounding checked.")
    scope_command(h, "freeze", "1", "m1").check_returncode()
    git("add", "docs/prd", cwd=h.repo)
    git("commit", "-qm", "approved", cwd=h.repo)
    head = git("rev-parse", "HEAD", cwd=h.repo).strip()
    git("update-ref", "refs/remotes/origin/main", head, cwd=h.repo)
    h.gh["prs"]["2"] = {"head": "prd", "headRefOid": head, "state": "MERGED", "merged_sha": head}
    h.state.write_text(json.dumps(h.gh))
    scope_command(h, "verify", "1", "m1", head).check_returncode()
    # #405: a snapshot, a passed freeze and the verify after `go` each leave their time; a refused step leaves none.
    timing = h.tmp / ".local/state/claude-build/repo/timing.jsonl"
    events = [json.loads(line) for line in timing.read_text().splitlines()]
    assert [e["phase"] for e in events] == ["plan", "preflight", "plan", "preflight", "go"]
    assert all(e["milestone"] == 1 and e["issues"] == [1] and set(e) == {"run", "phase", "start", "end", "milestone", "issues"}
               for e in events)
    previous = report.read_bytes()
    report.write_bytes(b'{"verdict":"REVISE"}' if outage else previous.replace(b"SOUND", b"REVISE", 1))
    for mode in ("verify", "pin"):
        assert scope_command(h, mode, "1", "m1", head, "2").returncode == 1
    assert len(timing.read_text().splitlines()) == len(events)
    assert "refs/ship-kit/approved" not in git("show-ref", cwd=h.repo)
    report.write_bytes(previous)
    scope_command(h, "pin", "1", "m1", head, "2").check_returncode()
    restart = [sys.executable, "-c", "import sys; sys.path.insert(0,'scripts'); import build_serial as l; "
               "l.scope.Approval(l.ROOT,l.sh,l.gh,l.REPO,dict(number=1,title='m1'),l.INTEGRATION)"]
    subprocess.run(restart, cwd=h.repo, env=h.env(), check=True)
    report.unlink()
    result = subprocess.run(restart, cwd=h.repo, env=h.env(), capture_output=True, text=True)
    assert result.returncode and "council" in result.stderr


def test_freeze_binds_all_pages_and_decisions_without_values(tmp_path: Path) -> None:
    h = repo(tmp_path, {"docs/prd/m1.md": "spec", ".env": "SERVICE_TOKEN=never-copy-me\n"})
    for n in range(1, 106):
        h.issue(n, "site", needs="env:SERVICE_TOKEN", blocked_by=(1,) if n > 1 else ())
    h.gh["issues"]["3"]["title"] = "Build: m1"
    h.gh["prs"]["106"] = {"milestone_number": 1, "state": "OPEN"}
    owner_decision(h)
    result = scope_command(h, "freeze", "1", "m1")
    assert result.returncode == 0, result
    path = h.repo / "docs/prd/milestone-1.scope.json"
    original = path.read_text()
    manifest = json.loads(original)
    assert [t["number"] for t in manifest["tasks"]] == [n for n in range(1, 106) if n != 3]
    assert manifest["tasks"][-1]["inputs"] == ["SERVICE_TOKEN"]
    assert manifest["tasks"][-1]["blockers"] == [1]
    assert "never-copy-me" not in original + result.stdout and "#105 Issue 105" in result.stdout
    h.gh["issues"] = dict(reversed(h.gh["issues"].items()))
    h.gh["issues"]["1"]["labels"] = ["blocked"]
    h.state.write_text(json.dumps(h.gh))
    scope_command(h, "snapshot", "1", "m1").check_returncode()
    scope_command(h, "freeze", "1", "m1").check_returncode()
    assert path.read_text() == original
    (h.repo / "docs/prd/m1.advisor.md").write_text("REVISE")
    assert scope_command(h, "freeze", "1", "m1").returncode == 1
    owner_decision(h)
    scope_command(h, "freeze", "1", "m1").check_returncode()
    assert path.read_text() != original
    (h.repo / "docs/prd/m1.advisor.md").unlink()
    (h.repo / "docs/prd/m1.md").write_text("spec changed")
    owner_decision(h)
    scope_command(h, "freeze", "1", "m1").check_returncode()
    assert path.read_text() != original
    (h.repo / "docs/prd/m1.md").write_text("spec")
    initial = h.gh["issues"]["105"]["body"]
    for line in ("Done when: stronger", "Blocked by #2", "Needs: env:OTHER", "Deep review: auth"):
        (h.repo / ".env").write_text("SERVICE_TOKEN=never-copy-me\nOTHER=private\n")
        h.gh["issues"]["105"]["body"] = initial + line
        h.state.write_text(json.dumps(h.gh))
        owner_decision(h)
        scope_command(h, "freeze", "1", "m1").check_returncode()
        assert path.read_text() != original


def test_incomplete_or_inconsistent_snapshot_blocks_approval(tmp_path: Path) -> None:
    h = repo(tmp_path, {"docs/prd/m1.md": "spec"})
    for n in range(1, 103):
        h.issue(n, "site")
    for bad in ("failed_page", "missing", "duplicate", "moved"):
        h.state.write_text(json.dumps({**h.gh, "bad_listing": bad}))
        result = scope_command(h, "snapshot", "1", "m1")
        assert result.returncode == 1 and "snapshot" in result.stdout and "preflight: ok" not in result.stdout


def test_squash_pin_uses_only_the_reviewed_files_and_approved_head(tmp_path: Path) -> None:
    h = repo(tmp_path, {"docs/prd/m1.md": "Adjust footer spacing"})
    h.issue(1, "site", extra="Correct typo in footer")
    for mode in ("snapshot", "freeze"):
        scope_command(h, mode, "1", "m1").check_returncode()
    git("add", "docs/prd", cwd=h.repo)
    git("commit", "-qm", "reviewed", cwd=h.repo)
    head = git("rev-parse", "HEAD", cwd=h.repo).strip()
    scope_command(h, "verify", "1", "m1", head).check_returncode()
    h.gh["checks"] = {"prd": ["other_red"]}
    h.state.write_text(json.dumps(h.gh))
    blocked = scope_command(h, "verify", "1", "m1", head)
    assert blocked.returncode == 1 and "check" in blocked.stdout
    h.gh.pop("checks")
    h.gh["issues"]["1"]["body"] += "More work"
    h.state.write_text(json.dumps(h.gh))
    assert scope_command(h, "verify", "1", "m1", head).returncode == 1
    h.gh["issues"]["1"]["body"] = h.gh["issues"]["1"]["body"].removesuffix("More work")
    squash = git("commit-tree", "HEAD^{tree}", "-p", "origin/main", "-m", "squash", cwd=h.repo).strip()
    git("update-ref", "refs/remotes/origin/main", squash, cwd=h.repo)
    h.gh["prs"]["2"] = {"head": "prd", "headRefOid": head, "state": "MERGED", "merged_sha": "0" * 40}
    h.state.write_text(json.dumps(h.gh))
    assert scope_command(h, "pin", "1", "m1", head, "2").returncode == 1
    h.gh["prs"]["2"]["merged_sha"] = squash
    h.state.write_text(json.dumps(h.gh))
    assert scope_command(h, "pin", "1", "m1", squash, "2").returncode == 1
    scope_command(h, "pin", "1", "m1", head, "2").check_returncode()
    assert git("rev-parse", "refs/ship-kit/approved/1", cwd=h.repo).strip() == squash != head


def test_a_data_change_must_name_its_ripple_outputs(tmp_path: Path) -> None:
    h = repo(tmp_path, {"pipeline/builders/build_fleet.py": BUILDER})
    gap = issue(1, "Refresh the fleet.\n\nFiles: site/data/fleet_de.json, pipeline/builders/build_fleet.py\n")
    named = issue(2, "Refresh the fleet, then regenerate `site/data/answers_fleet.json`.\n\n"
                     "Files: site/data/fleet_de.json, pipeline/builders/build_fleet.py\n")
    code, out = run(h, [gap, named])
    assert code == 1
    assert "#1: changes site/data/fleet_de.json but does not name what data changes ripple into" in out
    assert "#2:" not in out


def test_the_builder_that_writes_a_data_file_is_on_files_or_said_unchanged(tmp_path: Path) -> None:
    h = repo(tmp_path, {"pipeline/builders/build_fleet.py": BUILDER, "pipeline/builders/build_page.py": READER})
    body = "Answers: site/data/answers_x.json stay.\n"
    gap = issue(1, body + "Files: site/data/fleet_de.json\n")
    said = issue(2, body + "build_fleet unchanged: only the register moved.\nFiles: site/data/fleet_de.json\n")
    listed = issue(3, body + "Files: site/data/fleet_de.json, pipeline/builders/build_fleet.py\n")
    code, out = run(h, [gap, said, listed])
    assert code == 1
    assert "#1: changes site/data/fleet_de.json, which pipeline/builders/build_fleet.py writes" in out
    assert "build_page" not in out and "#2:" not in out and "#3:" not in out   # a reader is no writer


def test_a_builder_that_says_writes_in_its_docstring_counts(tmp_path: Path) -> None:
    """Wattlas build_commercial_storage.py: 'Writes site/data/....json.' is its only line naming the file."""
    h = repo(tmp_path, {"pipeline/builders/build_fleet.py": '"""Writes site/data/fleet_de.json."""\n'})
    code, out = run(h, [issue(1, "Answers: site/data/answers_x.json stay.\nFiles: site/data/fleet_de.json\n")])
    assert "#1: changes site/data/fleet_de.json, which pipeline/builders/build_fleet.py writes" in out


def test_a_builder_planned_in_the_milestone_counts_by_its_name(tmp_path: Path) -> None:
    """Wattlas #1219: the data file and its builder come from two issues of one milestone."""
    h = repo(tmp_path)
    builder = issue(1, "A builder that writes site/data/fleet_de.json, reading site/data/ia.json.\n"
                       "Files: pipeline/builders/build_fleet.py\n")
    data = issue(2, "Answers: site/data/answers_x.json stay.\nFiles: site/data/fleet_de.json, site/data/ia.json\n")
    code, out = run(h, [builder, data])
    assert "#2: changes site/data/fleet_de.json, which pipeline/builders/build_fleet.py writes" in out
    assert "ia.json, which" not in out                                         # the name must match the file


def test_a_file_several_builders_write_and_an_ignored_file_are_skipped(tmp_path: Path) -> None:
    h = repo(tmp_path / "hub", {"pipeline/builders/build_a.py": BUILDER, "pipeline/builders/build_b.py": BUILDER})
    code, out = run(h, [issue(1, "Files: site/data/fleet_de.json\n")])
    assert code == 0, out
    h = repo(tmp_path / "ignored", {"pipeline/builders/build_fleet.py": BUILDER},
             preflight_ignore=["site/data/fleet_*.json"])
    code, out = run(h, [issue(1, "Files: site/data/fleet_de.json\n")])
    assert code == 0, out


def test_removed_text_a_page_test_asserts_needs_that_test_named(tmp_path: Path) -> None:
    """Wattlas #1223: the placeholder an existing browser test checks for."""
    test = 'def test_card():\n    page.goto(server + "/storage")\n    assert "awaiting source" in text\n'
    other = 'def test_other():\n    page.goto(server + "/pilot")\n    assert "awaiting source" in text\n'
    h = repo(tmp_path, {"tests/test_storage_browser.py": test, "tests/test_pilot.py": other})
    gap = issue(1, 'Replace the "Awaiting source" placeholder with the figure.\nFiles: site/storage.html\n')
    named = issue(2, 'Replace the "Awaiting source" placeholder; test_storage_browser.py keeps it for a '
                     'failed load.\nFiles: site/storage.html\n')
    short = issue(3, 'Replace "Loading" with the figure.\nFiles: site/storage.html\n')
    code, out = run(h, [gap, named, short])
    assert '#1: removes or replaces "Awaiting source", which tests/test_storage_browser.py asserts' in out
    assert "test_pilot.py" not in out and "#2:" not in out and "#3:" not in out


def test_an_empty_issue_list_is_not_ok(tmp_path: Path) -> None:
    """The listing right after filing can return nothing (#286): the preflight says so instead of `ok`."""
    code, out = run(repo(tmp_path), [])
    assert code == 1 and "no open issue in the file" in out and "preflight: ok" not in out


def test_a_tracking_issue_in_the_milestone_is_left_out_as_the_loop_does(tmp_path: Path) -> None:
    code, out = run(repo(tmp_path), [{"number": 9, "title": "Build: m1", "body": "Blocked by #99"}])
    assert code == 1 and "no open issue in the file" in out and "#99" not in out
