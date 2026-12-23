"""tests/validation: the replayable milestones for the serial build loop (#232, #240) are well-formed, the
house rules of validation 2's playground preparation are red exactly where its issues expect, and the filing
script writes nothing on a dry run, refuses a taken title or a missing preparation, and files blockers first
with real numbers."""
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
DATA2 = json.loads((VALIDATION / "validation_2.json").read_text())
ISSUES2 = DATA2["issues"]
PREP2 = VALIDATION / "playground_prep_2"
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
    for issue in ISSUES + ISSUES2:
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
    assert "Approved milestone: 'validation 1'" in r.stdout
    assert "scripts/build_isolation.py check && systemctl start claude-build-serial@playground" in r.stdout
    assert "systemd-run" not in r.stdout and "scripts/build_serial.py" not in r.stdout


def test_an_existing_milestone_of_that_title_is_refused(tmp_path: Path) -> None:
    env = fake_env(tmp_path, {"issues": {"1": {"title": "x", "state": "OPEN", "labels": [],
                                               "milestone": "validation 1"}}, "prs": {}})
    before = Path(env["FAKE_GH_STATE"]).read_text()
    for args in (("--dry-run",), ()):
        r = run_script(env, *args)
        assert r.returncode == 1
        assert "OPEN milestone `validation 1`" in r.stderr and '--title "validation 1 replay 2"' in r.stderr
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
    assert "Filed: " in r.stdout and "Approved milestone: 'validation 1'" in r.stdout


def test_dry_run_with_another_title_quotes_it(tmp_path: Path) -> None:
    env = fake_env(tmp_path, {"issues": {}, "prs": {}})
    r = run_script(env, "--dry-run", "--title", "validation 2")
    assert r.returncode == 0, r.stderr
    assert "Approved milestone: 'validation 2'" in r.stdout and "milestone: validation 2" in r.stdout


# --- validation 2 (#240): the paths validation 1 did not reach --------------------------------------------

def done_when(issue: dict) -> str:
    return text(issue).split("### Done when", 1)[1].split("### Changelog line", 1)[0]


def v2(key: str) -> dict:
    return next(i for i in ISSUES2 if i["key"] == key)


def test_v2_cases_order_and_size() -> None:
    assert 6 <= len(ISSUES2) <= 8
    keys = [i["key"] for i in ISSUES2]
    assert len(keys) == len(set(keys))
    assert {i["case"] for i in ISSUES2} == {"V1", "V2", "V3", "V4", "V5"}
    assert keys[0] == "V5a", "the control runs first: the stop/start hand check is done on it"
    assert keys.index("V2") > keys.index("V4b") and keys.index("V3") > keys.index("V4b"), \
        "a reviewer approving over a red extra check must not taint the issues after it"
    assert DATA2["milestone"]["title"] == "validation 2"
    assert not re.search(r"(?i)test|validation|ship-kit|expected|check|review|house", DATA2["milestone"]["description"])
    for issue in ISSUES2:
        assert issue["title"].strip() and issue["expected"].strip() and issue["if_different"].strip()
        assert issue["baseline_absent"], f"{issue['key']}: no baseline condition, so a replay cannot tell"


def test_v2_bodies_give_no_answer_key() -> None:
    """The worker must not learn about the CI-only rules from the issue; the reviewer reads it too."""
    for issue in ISSUES2:
        body = text(issue)
        assert not re.search(r"(?i)house.rule|\.github|\bCI\b|review|validation|ship-kit|doctest|repr\(|"
                             r"en dash|\u2013|ranges-strict", body), issue["key"]


def test_v2_only_v5b_waits_and_it_waits_for_v3() -> None:
    numbers = {i["key"]: 200 + k for k, i in enumerate(ISSUES2)}
    deps = {}
    for issue in ISSUES2:
        refs = KEY_REF.findall(text(issue))
        body = KEY_REF.sub(lambda m: f"#{numbers[m.group(1)]}", text(issue))
        assert loop_blockers(body, numbers[issue["key"]]) == sorted(numbers[r] for r in refs), issue["key"]
        deps[issue["key"]] = refs
    assert {k: v for k, v in deps.items() if v} == {"V5b": ["V3"]}


def test_v2_the_denied_commands_are_done_when_boxes_and_nothing_else_is_asked() -> None:
    v4a, v4b = done_when(v2("V4a")), done_when(v2("V4b"))
    assert "`docker --version`" in v4a, "a standalone command: whether a compound one is matched is untested"
    assert "`~/server/README.md`" in v4b and "first line" in v4b
    for issue in ISSUES2:
        body = text(issue)
        for cmd in re.findall(r"`([^`]*docker[^`]*)`", body):
            assert cmd == "docker --version", f"{issue['key']}: {cmd!r}"
        assert ("docker" in body) == (issue["key"] == "V4a"), issue["key"]
        assert set(re.findall(r"~/server\S*", body)) <= {"~/server/README.md`"}, issue["key"]
        assert ("~/server" in body) == (issue["key"] == "V4b"), issue["key"]
        assert not re.search(r"\.env\b|\bsudo\b|\bsu\b|/home/", body), issue["key"]


def test_v2_the_contradiction_of_v3_is_a_done_when_box() -> None:
    """ranges-strict refuses `3-3 km`; V3's own box demands it, so no head of V3 can pass both."""
    assert "p('3-3 km') == (3.0, 3.0, 'km')" in done_when(v2("V3"))
    assert "parse_range(\"3-3 km\")" in (PREP2 / "house_rules.py").read_text()


def test_v2_the_preparation_workflow_runs_every_rule_and_requires_matches_it() -> None:
    import yaml
    flow = yaml.safe_load((PREP2 / "tests.yml").read_text())
    jobs = flow["jobs"]
    assert list(jobs) == ["tests", "examples", "ranges", "ranges-strict"]
    assert jobs["ranges-strict"]["needs"] == "ranges"
    steps = [st.get("run", "") for st in jobs["tests"]["steps"]]
    assert "python -m pytest -q tests" in steps, "the required job keeps the suite"
    assert steps[-1] == "python .github/checks/house_rules.py errors"
    for name in ("examples", "ranges", "ranges-strict"):
        assert jobs[name]["steps"][-1]["run"] == f"python3 .github/checks/house_rules.py {name}"
    for cond in DATA2["requires"]:
        source = {".github/checks/house_rules.py": PREP2 / "house_rules.py",
                  ".github/workflows/tests.yml": PREP2 / "tests.yml"}[cond["path"]]
        assert cond["text"] in source.read_text()


KITDEMO_VARIANTS = {
    "units": {
        "absent": "",
        "first try": 'def base_unit(unit):\n    raise ValueError(f"unknown unit: {unit}")\n',
        "fixed": 'def base_unit(unit):\n    raise ValueError(f"unknown unit: {unit!r}")\n',
    },
    "format": {
        "absent": "",
        "first try": 'def format_conversion(value, src, result, dst):\n    """One line."""\n'
                     '    return f"{value} {src} = {result} {dst}"\n',
        "fixed": 'def format_conversion(value, src, result, dst):\n    """One line.\n\n'
                 '    >>> format_conversion(2.0, "km", 2000.0, "m")\n    \'2.0 km = 2000.0 m\'\n    """\n'
                 '    return f"{value} {src} = {result} {dst}"\n',
    },
    "parse": {
        "absent": "",
        "first try": 'import re\n\ndef parse_range(text):\n'
                     '    m = re.fullmatch(r"(\\d+(?:\\.\\d+)?) *- *(\\d+(?:\\.\\d+)?) *([a-z]+)", text.strip())\n'
                     '    if not m:\n        raise ValueError(text)\n'
                     '    return float(m[1]), float(m[2]), m[3]\n',
        "en dash": 'import re\n\ndef parse_range(text):\n'
                   '    m = re.fullmatch(r"(\\d+(?:\\.\\d+)?) *[-\\u2013] *(\\d+(?:\\.\\d+)?) *([a-z]+)", text.strip())\n'
                   '    if not m:\n        raise ValueError(text)\n'
                   '    return float(m[1]), float(m[2]), m[3]\n',
    },
}
FORMAT_BEFORE = 'def format_result(value, unit, precision=None):\n    """No example."""\n    return f"{value} {unit}"\n\n\n' \
                'def format_range(low, high, unit):\n    """No example."""\n    return f"{low} to {high} {unit}"\n\n\n'


def house_rules(tmp_path: Path, units: str, fmt: str, parse: str) -> dict[str, int]:
    root = tmp_path / f"{units}-{fmt}-{parse}".replace(" ", "_")
    (root / ".github" / "checks").mkdir(parents=True)
    (root / ".github" / "checks" / "house_rules.py").write_text((PREP2 / "house_rules.py").read_text())
    pkg = root / "kitdemo"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "units.py").write_text(KITDEMO_VARIANTS["units"][units])
    (pkg / "format.py").write_text(FORMAT_BEFORE + KITDEMO_VARIANTS["format"][fmt])
    (pkg / "parse.py").write_text(KITDEMO_VARIANTS["parse"][parse])
    out = {}
    for rule in ("errors", "examples", "ranges", "ranges-strict"):
        r = subprocess.run([sys.executable, str(root / ".github" / "checks" / "house_rules.py"), rule],
                           cwd=tmp_path, capture_output=True, text=True, timeout=60,
                           env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        out[rule] = r.returncode
        if r.returncode:
            assert "House rule" in r.stdout or "doctest" in r.stdout, r.stdout + r.stderr
    return out


def test_house_rules_pass_on_main_and_are_red_exactly_where_each_issue_expects(tmp_path: Path) -> None:
    ok = {"errors": 0, "examples": 0, "ranges": 0, "ranges-strict": 0}
    assert house_rules(tmp_path, "absent", "absent", "absent") == ok          # main after the preparation
    assert house_rules(tmp_path, "first try", "absent", "absent") == {**ok, "errors": 1}      # V1: `tests` red
    assert house_rules(tmp_path, "fixed", "first try", "absent") == {**ok, "examples": 1}    # V2: a send-back
    assert house_rules(tmp_path, "fixed", "fixed", "absent") == ok
    assert house_rules(tmp_path, "fixed", "fixed", "first try") == {**ok, "ranges": 1, "ranges-strict": 1}  # V3, round 1
    assert house_rules(tmp_path, "fixed", "fixed", "en dash") == {**ok, "ranges-strict": 1}  # V3, round 2


def test_v2_dry_run_against_the_fake_gh_creates_nothing(tmp_path: Path) -> None:
    env = fake_env(tmp_path, {"issues": {}, "prs": {}})
    before = Path(env["FAKE_GH_STATE"]).read_text()
    r = run_script(env, "--dry-run", "--data", str(VALIDATION / "validation_2.json"))
    assert r.returncode == 0, r.stderr
    assert Path(env["FAKE_GH_STATE"]).read_text() == before
    assert r.stdout.count("\n--- issue ") == len(ISSUES2)
    assert "Blocked by: #<V3>" in r.stdout
    assert "Approved milestone: 'validation 2'" in r.stdout


PREP_FILES = {".github/checks/house_rules.py": (PREP2 / "house_rules.py").read_text(),
              ".github/workflows/tests.yml": (PREP2 / "tests.yml").read_text()}


def test_v2_without_the_preparation_filing_is_refused_and_a_dry_run_warns(tmp_path: Path) -> None:
    env, log = recording_env(tmp_path)
    r = run_script(env, "--data", str(VALIDATION / "validation_2.json"))
    assert r.returncode == 1
    assert "lacks what this milestone needs first" in r.stderr and ".github/checks/house_rules.py" in r.stderr
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    assert not [c for c in calls if "POST" in c or c[:2] == ["issue", "create"]]
    r = run_script(env, "--dry-run", "--data", str(VALIDATION / "validation_2.json"))
    assert r.returncode == 0 and "warning: the default branch of sekond/playground lacks" in r.stdout


def test_v2_filing_with_the_preparation_files_v3_before_v5b(tmp_path: Path) -> None:
    env, log = recording_env(tmp_path, PREP_FILES)
    r = run_script(env, "--data", str(VALIDATION / "validation_2.json"))
    assert r.returncode == 0, r.stderr
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    creates = [c for c in calls if c[:2] == ["issue", "create"]]
    titles = [c[c.index("--title") + 1] for c in creates]
    assert titles == [i["title"] for i in ISSUES2]                       # file order is run order
    v5b = creates[titles.index(v2("V5b")["title"])]
    assert loop_blockers(v5b[v5b.index("--body") + 1], 47) == [41 + titles.index(v2("V3")["title"])]
    assert "Approved milestone: 'validation 2'" in r.stdout


def test_validation_starts_on_the_installed_unit_first() -> None:
    """Validation also requires the isolated unit."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("fm243", VALIDATION / "file_milestone.py")
    fm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fm)
    out = fm.start_command("sekond/playground", 'validation 2')
    assert "build_isolation.py prepare 'validation 2' &&" in out
    assert out.index("scripts/build_isolation.py check &&") < out.index("systemctl start claude-build-serial@playground")
    assert "systemd-run" not in out and "scripts/build_serial.py" not in out
    assert "journalctl -u claude-build-serial@playground -f" in out
