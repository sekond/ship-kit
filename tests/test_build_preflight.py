"""The /build preflight (templates/scripts/build_preflight.py), rendered into a repository and run where
/build runs it: in the main checkout, on the milestone's issues as JSON. Each of the three checks from #255
gets an issue with the gap and one without."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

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
