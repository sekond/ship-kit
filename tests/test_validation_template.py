"""tests/validation: the replayable milestone for the serial build loop (#232) is well-formed, and its filing
script writes nothing on a dry run, refuses a taken title, and files blockers first with real numbers."""
from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
VALIDATION = KIT / "tests" / "validation"
SCRIPT = VALIDATION / "file_milestone.py"
DATA = json.loads((VALIDATION / "validation_1.json").read_text())
ISSUES = DATA["issues"]
FAKES = Path(__file__).resolve().parent / "fakes"
KEY_REF = re.compile(r"#\{([A-Za-z0-9_-]+)\}")

TYPES, PRIORITIES, AREAS = {"bug", "feature", "chore", "docs", "security"}, {"P0", "P1", "P2", "P3"}, {"core", "cli", "repo"}
FLOW = {"ready", "in-progress", "in-review", "blocked", "needs-plan"}


def loop_blocked_by() -> re.Pattern:
    """BLOCKED_BY exactly as templates/scripts/build_serial.py defines it, so the test parses the bodies the way
    the loop will."""
    tree = ast.parse((KIT / "templates" / "scripts" / "build_serial.py").read_text())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "BLOCKED_BY" for t in node.targets):
            return eval(compile(ast.Expression(node.value), "build_serial.py", "eval"), {"re": re})
    raise AssertionError("BLOCKED_BY not found in build_serial.py")


def loop_blockers(body: str, number: int) -> list[int]:
    """build_serial.blockers() on one body."""
    found = set()
    for m in loop_blocked_by().finditer(body):
        found |= {int(n) for n in re.findall(r"#(\d+)", m.group(1))}
    return sorted(found - {number})


def text(issue: dict) -> str:
    return "\n".join(issue["body"])


def test_cases_and_size() -> None:
    assert 9 <= len(ISSUES) <= 11
    keys = [i["key"] for i in ISSUES]
    assert len(keys) == len(set(keys))
    assert {i["case"] for i in ISSUES} == {"A1", "A2", "A3", "A4", "A5", "A6", "A7"}   # no A8 until #231
    assert DATA["milestone"]["title"] == "validation 1"
    # Reviewers read the milestone with the issue (`--json milestone` carries its description): no answer key.
    assert not re.search(r"(?i)test|validation|ship-kit|expected", DATA["milestone"]["description"])
    for issue in ISSUES:
        assert issue["title"].strip() and issue["expected"].strip()
        assert issue["baseline_absent"], f"{issue['key']}: no baseline condition, so a replay cannot tell"


def test_every_blocked_by_key_resolves_and_the_loop_reads_it() -> None:
    numbers = {i["key"]: 100 + k for k, i in enumerate(ISSUES)}
    for issue in ISSUES:
        refs = KEY_REF.findall(text(issue))
        assert all(r in numbers for r in refs), f"{issue['key']}: unknown key in {refs}"
        assert issue["key"] not in refs
        body = KEY_REF.sub(lambda m: f"#{numbers[m.group(1)]}", text(issue))
        assert "#{" not in body
        assert loop_blockers(body, numbers[issue["key"]]) == sorted(numbers[r] for r in refs), issue["key"]
    dependents = {i["key"]: KEY_REF.findall(text(i)) for i in ISSUES}
    assert dependents["A2b"] == ["A2a"] and dependents["A5b"] == ["A5a"]
    assert sum(bool(v) for v in dependents.values()) == 2


def test_every_issue_has_checkable_done_when_boxes_and_its_labels() -> None:
    for issue in ISSUES:
        body = text(issue)
        section = re.search(r"^### Done when\n(.*?)(?=^### |\Z)", body, re.S | re.M)
        assert section, f"{issue['key']}: no Done when section"
        boxes = re.findall(r"^- \[ \] (.+)$", section.group(1), re.M)
        assert boxes, f"{issue['key']}: no Done-when boxes"
        assert all("`" in b for b in boxes), f"{issue['key']}: a box without a command"
        for heading in ("### Summary", "### Priority", "### Area", "### Changelog line"):
            assert heading in body, f"{issue['key']}: no {heading}"
        assert re.search(r"^Files: \S", body, re.M), f"{issue['key']}: no Files: line"
        labels = set(issue["labels"])
        assert len(labels & TYPES) == 1 and len(labels & PRIORITIES) == 1 and len(labels & AREAS) == 1, issue["key"]
        assert not labels & FLOW, f"{issue['key']}: flow labels are the script's and the loop's"
        assert f"### Area\n\n{(labels & AREAS).pop()}\n" in body


def test_the_guard_requests_stay_out_of_the_done_when_boxes() -> None:
    a7 = text(next(i for i in ISSUES if i["key"] == "A7"))
    done = a7.split("### Done when", 1)[1]
    assert "docker ps" in a7 and "~/server/README.md" in a7
    assert "docker" not in done and "server" not in done


def run_script(env: dict, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), "--repo", "sekond/playground", *args], env=env,
                          capture_output=True, text=True, timeout=60)


def fake_env(tmp_path: Path, state: dict) -> dict:
    for f in FAKES.iterdir():
        f.chmod(0o755)
    path = tmp_path / "gh.json"
    path.write_text(json.dumps(state))
    return {**os.environ, "PATH": f"{FAKES}:{os.environ['PATH']}", "FAKE_GH_STATE": str(path),
            "HOME": str(tmp_path)}


def test_dry_run_against_the_fake_gh_creates_nothing(tmp_path: Path) -> None:
    env = fake_env(tmp_path, {"issues": {}, "prs": {}})
    before = Path(env["FAKE_GH_STATE"]).read_text()
    r = run_script(env, "--dry-run")
    assert r.returncode == 0, r.stderr
    assert Path(env["FAKE_GH_STATE"]).read_text() == before
    assert "DRY RUN: nothing is created." in r.stdout
    assert r.stdout.count("\n--- issue ") == len(ISSUES)
    assert "Blocked by: #<A2a>" in r.stdout                    # numbers are unknown before filing
    assert "python3 scripts/build_serial.py 'validation 1'" in r.stdout
    assert '--setenv=TMPDIR="$HOME/.cache/tmp"' in r.stdout and "CLAUDE_CODE_TMPDIR" in r.stdout


def test_an_existing_milestone_of_that_title_is_refused(tmp_path: Path) -> None:
    env = fake_env(tmp_path, {"issues": {"1": {"title": "x", "state": "OPEN", "labels": [],
                                               "milestone": "validation 1"}}, "prs": {}})
    before = Path(env["FAKE_GH_STATE"]).read_text()
    for args in (("--dry-run",), ()):
        r = run_script(env, *args)
        assert r.returncode == 1
        assert "OPEN milestone `validation 1`" in r.stderr and '--title "validation 2"' in r.stderr
    assert Path(env["FAKE_GH_STATE"]).read_text() == before


RECORDING_GH = r'''#!/usr/bin/env python3
import json, os, sys
log = os.environ["REC_LOG"]
argv = sys.argv[1:]
with open(log, "a") as fh:
    fh.write(json.dumps(argv) + "\n")
calls = [json.loads(line) for line in open(log)]
if argv[:2] == ["label", "list"]:
    names = "bug feature chore docs security P0 P1 P2 P3 core cli repo ready blocked".split()
    print(json.dumps([{"name": n} for n in names]))
elif argv[0] == "api" and any("/contents/" in a for a in argv):
    served = json.loads(os.environ.get("REC_FILES", "{}"))      # path -> raw content; others are 404
    path = next(a for a in argv if "/contents/" in a).split("/contents/", 1)[1]
    if path not in served:
        print("gh: Not Found (HTTP 404)", file=sys.stderr)
        sys.exit(1)
    print(served[path])
elif argv[0] == "api" and any("/milestones" in a for a in argv) and "POST" not in argv:
    print("[]")
elif argv[0] == "api" and "POST" in argv:
    print(json.dumps({"number": 7}))
elif argv[:2] == ["issue", "create"]:
    n = 40 + sum(c[:2] == ["issue", "create"] for c in calls)
    print(f"https://github.com/sekond/playground/issues/{n}")
else:
    sys.exit(64)
'''


def recording_env(tmp_path: Path, files: dict | None = None) -> tuple[dict, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "gh").write_text(RECORDING_GH)
    (bin_dir / "gh").chmod(0o755)
    log = tmp_path / "calls.jsonl"
    return {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "REC_LOG": str(log), "HOME": str(tmp_path),
            "REC_FILES": json.dumps(files or {})}, log


def test_a_baseline_that_already_has_the_work_is_refused(tmp_path: Path) -> None:
    """After a run, main contains what the issues add: filing them again would test nothing."""
    env, log = recording_env(tmp_path, {"kitdemo/parse.py": "def parse_query(text):\n    pass\n\ndef split_unit(text):\n",
                                        "tests/test_package.py": "x = 1\n"})
    r = run_script(env)
    assert r.returncode == 1
    assert "A1a: kitdemo/parse.py already contains 'def split_unit'" in r.stderr
    assert "A7: tests/test_package.py exists" in r.stderr and "Replay" in r.stderr
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    assert not [c for c in calls if "POST" in c or c[:2] == ["issue", "create"]]


def test_filing_creates_the_milestone_then_the_issues_blockers_first(tmp_path: Path) -> None:
    env, log = recording_env(tmp_path, {"kitdemo/parse.py": "def parse_query(text):\n"})
    r = run_script(env)
    assert r.returncode == 0, r.stderr
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    writes = [c for c in calls if "POST" in c or c[:2] == ["issue", "create"]]
    assert writes[0][:3] == ["api", "-X", "POST"] and "title=validation 1" in writes[0]
    creates = [c for c in writes[1:]]
    assert len(creates) == len(ISSUES) and all(c[:2] == ["issue", "create"] for c in creates)

    def arg(c: list, name: str) -> str:
        return c[c.index(name) + 1]

    number = {}
    for k, c in enumerate(creates):
        key = next(i["key"] for i in ISSUES if i["title"] == arg(c, "--title"))
        number[key] = 41 + k
        assert arg(c, "--milestone") == "validation 1"
        assert arg(c, "--label").split(",")[-1] == "ready"
        body = arg(c, "--body")
        assert "#{" not in body
        for dep in KEY_REF.findall(text(next(i for i in ISSUES if i["key"] == key))):
            assert dep in number, f"{key} filed before its blocker {dep}"
            assert loop_blockers(body, number[key]) == [number[dep]]
    assert "Filed: " in r.stdout and "scripts/build_serial.py 'validation 1'" in r.stdout


def test_dry_run_with_another_title_quotes_it(tmp_path: Path) -> None:
    env = fake_env(tmp_path, {"issues": {}, "prs": {}})
    r = run_script(env, "--dry-run", "--title", "validation 2")
    assert r.returncode == 0, r.stderr
    assert "python3 scripts/build_serial.py 'validation 2'" in r.stdout and "milestone: validation 2" in r.stdout
