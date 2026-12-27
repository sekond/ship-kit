"""bin/kit-report (#409): what the builds on a machine did in a week, read and never changed.

The records are written by the kit's own `build_timing.record`, the approvals by `build_scope`'s names and
encoding, and the markers the report looks for are held against the code that writes them. `gh` is a stand-in
that answers `api <path>` and nothing else; `git` is the real one behind a wrapper that keeps its arguments.
"""
from __future__ import annotations

import ast
import datetime as dt
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from rendered import ROOT

KIT = Path(__file__).resolve().parent.parent
REPORT = KIT / "bin" / "kit-report"
GIT = shutil.which("git")
ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
NOW = dt.datetime(2026, 12, 28, 6, 0, tzinfo=dt.timezone.utc)          # a Monday; the window begins 21 December 06:00
VERSION = (KIT / "VERSION").read_text().strip()

pytestmark = pytest.mark.skipif(GIT is None, reason="needs git")


def load(path: Path, name: str):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(module)
    return module


report = load(REPORT, "kit_report")
timing = report.timing
scope, advisor = load(ROOT / "scripts/build_scope.py", "build_scope"), load(ROOT / "scripts/build_advisor.py", "build_advisor")
DECISION = "https://github.com/acme/alpha/issues/2#issuecomment-11"

FAKE_GH = '''#!/usr/bin/env python3
import json, os, sys
argv = sys.argv[1:]
with open(os.environ["KIT_REPORT_GH_LOG"], "a") as log:
    log.write(json.dumps(argv) + "\\n")
if len(argv) != 2 or argv[0] != "api" or argv[1].startswith("-"):
    sys.exit("fake gh: only `api <path>` is a question; this would change or send something: " + " ".join(argv))
answers = json.load(open(os.environ["KIT_REPORT_GH"]))
if argv[1] not in answers:
    sys.exit("fake gh: nobody expected " + argv[1])
if isinstance(answers[argv[1]], dict) and "fails" in answers[argv[1]]:
    sys.exit(answers[argv[1]]["fails"])
print(json.dumps(answers[argv[1]]))
'''


def at(day: int, clock: str) -> dt.datetime:
    hour, minute = map(int, clock.split(":"))
    return dt.datetime(2026, 12, day, hour, minute, tzinfo=dt.timezone.utc)


def git(cwd: Path, *args: str) -> str:
    return subprocess.run([GIT, *args], cwd=cwd, env={**os.environ, **ENV}, check=True, capture_output=True, text=True).stdout


def repository(root: Path, name: str, kit: str) -> Path:
    repo = root / name
    repo.mkdir(parents=True)
    (repo / ".ship-kit.yml").write_text(f"repo: acme/{name}\nintegration_branch: main\n")
    (repo / "CLAUDE.md").write_text(f"# {name}\n\n{report_block(kit)}\n")
    git(repo, "init", "-q", "-b", "main")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "start")
    return repo


def report_block(kit: str) -> str:
    return f"<!-- ship-kit {kit} -->"


def approve(repo: Path, number: int, risks: list, decision: dict) -> None:
    """An approved plan as the kit pins it: the scope file in a commit that refs/ship-kit/approved/<n> names."""
    data = {"version": 2, "repo": f"acme/{repo.name}", "milestone": {"number": number, "title": "t"}, "name": f"m{number}",
            "documents": {}, "risks": risks, "reopened": [], "tasks": [], "decision": decision}
    path = repo / scope.filename(number)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(scope.encode(data))
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", f"plan {number}")
    git(repo, "update-ref", scope.reference(number), "HEAD")


def session(repo: Path, run: str, issue: int, day: int, steps: str) -> None:
    """`steps`: phase start end, ... ; a phase with one time is a moment."""
    for step in steps.split(","):
        phase, start, *end = step.split()
        timing.record(repo, phase, at(day, start), at(day, end[0]) if end else None, issue,
                      {"worker": "claude", "review": "codex", "advisor": "claude"}.get(phase, ""), run=run)


@pytest.fixture
def machine(tmp_path: Path, monkeypatch):
    """A home with four repositories, their records and a GitHub that answers. Returns how to run the report."""
    home, out = tmp_path / "home", tmp_path / "out"
    root = home / "repos"
    out.mkdir()
    monkeypatch.setenv("HOME", str(home))                  # build_timing.record writes under the home
    alpha, beta = repository(root, "alpha", "1.76.1"), repository(root, "beta", "1.75.0")
    repository(root, "fresh", "1.76.0")                    # on a kit that records, and never built
    repository(root, "old", "1.70.0")                      # on a kit that records nothing
    low = scope.risk.decision(alpha, "m7", "x", [], None)  # what a plan without a risk is pinned with
    approve(alpha, 7, [], low)
    approve(alpha, 8, ["money"], {"kind": "council", "report": "r", "models": []})

    # alpha, plan 7: the owner said go two hours after the checks; #2 blocked, and was taken up the next day.
    timing.record(alpha, "preflight", at(25, "09:00"), at(25, "09:01"), milestone=7, issues=[1, 2], run="000000a1")
    timing.record(alpha, "go", at(25, "11:00"), milestone=7, issues=[1, 2], run="000000a1")
    session(alpha, "aaaaaaa1", 1, 25, "worker 11:01 11:11,checks 11:11 11:13,review 11:13 11:18,merge 11:18")
    session(alpha, "aaaaaaa1", 2, 25, "worker 11:19 11:29,advisor 11:29 11:31,blocked 11:31")
    session(alpha, "aaaaaaa2", 2, 26, "worker 10:00 10:06,checks 10:06 10:08,review 10:08 10:10,merge 10:10")
    # alpha, plan 8: the council's plan.
    timing.record(alpha, "preflight", at(27, "08:00"), at(27, "08:02"), milestone=8, issues=[5], run="000000a2")
    timing.record(alpha, "go", at(27, "08:30"), milestone=8, issues=[5], run="000000a2")
    session(alpha, "aaaaaaa3", 5, 27, "worker 08:31 08:51,checks 08:51 08:54,review 08:54 09:01,merge 09:01")
    # beta, direct runs: one began before the window and merged #8 before it, #9 inside it; one blocked.
    session(beta, "bbbbbbb1", 8, 21, "worker 05:00 05:20,merge 05:25")
    session(beta, "bbbbbbb1", 9, 21, "worker 05:30 05:50,checks 05:50 06:05,review 06:05 06:15,merge 06:20")
    session(beta, "bbbbbbb2", 12, 27, "worker 14:00 14:04,checks 14:04 14:05,review 14:05 14:07,revision 14:07 14:10,blocked 14:10")
    session(beta, "bbbbbbb3", 13, 28, "worker 07:00 07:30,merge 07:31")           # after the report's moment
    with timing.path(beta).open("a") as record:                                  # what is no event is skipped
        record.write('not json\n{"run": "bbbbbbb4", "phase": "worker", "issue": 14, "start": "2026-12-27T10:00:00+00:00"}\n'
                     '{"run": "bbbbbbb4", "phase": "holiday", "start": "2026-12-27T10:00:00+00:00", "end": "2026-12-27T11:00:00+00:00"}\n')

    week = "2026-12-26T12:00:00Z"
    answers = {
        "repos/acme/alpha/releases?per_page=30": [
            {"tag_name": "v1.2.0", "published_at": week}, {"tag_name": "v1.1.0", "published_at": "2026-12-20T12:00:00Z"},
            {"tag_name": "v1.3.0", "published_at": None}],
        "repos/acme/beta/releases?per_page=30": [], "repos/acme/fresh/releases?per_page=30": [],
        "repos/acme/old/releases?per_page=30": {"fails": "gh: Not Found (HTTP 404)"},
        "repos/acme/alpha/issues/2/comments?per_page=100": [
            {"html_url": "https://github.com/acme/alpha/issues/2#issuecomment-9", "created_at": week,
             "body": "[decision] Rename the module.\nReason: none given."},                  # never confirmed: none
            {"html_url": DECISION, "created_at": week, "body": "[decision] Use the metric table.\nReason: the issue names no unit."},
            {"html_url": "https://github.com/acme/alpha/issues/2#issuecomment-12", "created_at": week,
             "body": advisor.COUNTS.format(link=DECISION)}],
        "repos/acme/alpha/pulls?state=open&per_page=100": [
            {"number": 31, "head": {"ref": "chore/ship-kit-1.76.1-main"}}, {"number": 30, "head": {"ref": "feat/x"}}],
        "repos/acme/beta/pulls?state=open&per_page=100": [], "repos/acme/fresh/pulls?state=open&per_page=100": [],
        "repos/acme/old/pulls?state=open&per_page=100": {"fails": "gh: Not Found (HTTP 404)"},
    }
    (out / "answers.json").write_text(json.dumps(answers))
    tools = out / "bin"
    tools.mkdir()
    (tools / "gh").write_text(FAKE_GH.replace("#!/usr/bin/env python3", "#!" + sys.executable))
    (tools / "git").write_text(f'#!/bin/sh\nprintf \'%s\\n\' "$*" >> "$KIT_REPORT_GIT_LOG"\nexec {GIT} "$@"\n')
    for tool in tools.iterdir():
        tool.chmod(0o755)

    def run(*args: str, path: str = str(tools), now: dt.datetime = NOW) -> subprocess.CompletedProcess:
        env = {"HOME": str(home), "PATH": path, "TZ": "UTC", "KIT_REPORT_GH": str(out / "answers.json"),
               "PYTHONPYCACHEPREFIX": str(out / "bytecode"),      # where a compiled copy of a module would go
               "KIT_REPORT_GH_LOG": str(out / "gh.log"), "KIT_REPORT_GIT_LOG": str(out / "git.log")}
        return subprocess.run([sys.executable, str(REPORT), "--root", str(root), "--now", now.isoformat(), *args],
                              env=env, capture_output=True, text=True, timeout=120)
    run.home, run.out, run.answers = home, out, answers
    return run


EXPECTED = f"""# Builds, 21 December 2026 to 28 December 2026

Kit {VERSION}. 5 runs in 2 of 4 repositories: 4 issues merged, 1 blocked.

## Per repository

| Repository | Runs | Merged | Blocked | Releases |
|---|---|---|---|---|
| alpha | 3 | 3 | 0 | 1 (v1.2.0) |
| beta | 2 | 1 | 1 | 0 |
| fresh | 0 | 0 | 0 | 0 |
| old | no record (kit 1.70.0) | - | - | not read: gh: Not Found (HTTP 404) |

A kit older than 1.75.0 writes no record, so a build in old is not counted.

## Per lane

| Lane | Runs | Median machine time | Median wait for the owner |
|---|---|---|---|
| direct | 2 | 37.5 min | 0.0 min |
| planned | 2 | 19.5 min | 12 h 14 min |
| sensitive | 1 | 30.0 min | 28.0 min |

## Decided without the owner

- alpha #2: Use the metric table. Reason: the issue names no unit. ({DECISION})

## Kit version and open sync pull requests

| Repository | Kit | Open sync pull requests |
|---|---|---|
| alpha | 1.76.1 | #31 (kit 1.76.1) |
| beta | 1.75.0 | none |
| fresh | 1.76.0 | none |
| old | 1.70.0 | not read: gh: Not Found (HTTP 404) |

## The three longest waits

1. alpha, run of 2026-12-26 10:00 (#2): 22 h 29 min after #2 was blocked
2. alpha, run of 2026-12-25 11:01 (#1, #2): 1 h 59 min for the owner's go after the plan passed its checks
3. alpha, run of 2026-12-27 08:31 (#5): 28.0 min for the owner's go after the plan passed its checks
"""


def seen(top: Path) -> dict:
    """Every file, folder and link under `top`, `.git` included, with what a write would change."""
    found = {}
    for folder, folders, files in os.walk(top):
        for name in (*folders, *files):
            path = Path(folder, name)
            info = path.lstat()
            body = hashlib.sha256(path.read_bytes()).hexdigest() if stat.S_ISREG(info.st_mode) else ""
            found[str(path.relative_to(top))] = (info.st_mode, info.st_size, info.st_mtime_ns, body)
    return found


def test_the_five_parts_from_the_records_of_two_repositories(machine) -> None:
    done = machine()
    assert (done.returncode, done.stderr) == (0, "")
    assert done.stdout == EXPECTED


def test_the_report_changes_nothing_and_sends_nothing(machine) -> None:
    """Fails on any write outside the report's own file: the whole home, every `.git` included, is
    compared, the kit's own module leaves no compiled copy, `gh` is asked questions only, and `git` only shows a file."""
    before = seen(machine.home)
    done = machine()
    assert done.returncode == 0 and seen(machine.home) == before          # printed: nothing changed at all
    done = machine("--write")
    after = seen(machine.home)
    mine = {".local/state/claude-build/reports", ".local/state/claude-build/reports/2026-12-28.md",
            ".local/state/claude-build/reports/latest.md"}
    state = ".local/state/claude-build"                                    # the new folder's parent: its time moved
    assert set(after) - set(before) == mine
    assert {k: v for k, v in after.items() if k not in mine | {state}} == {k: v for k, v in before.items() if k != state}
    folder = machine.home / ".local/state/claude-build/reports"
    assert (folder / "latest.md").read_text() == (folder / "2026-12-28.md").read_text() == done.stdout == EXPECTED
    assert all(stat.S_IMODE((folder / name).stat().st_mode) == 0o600 for name in ("latest.md", "2026-12-28.md"))
    assert not list((machine.out / "bytecode").rglob("build_timing*"))    # the kit's module is read, not compiled to a file
    asked = [json.loads(line) for line in (machine.out / "gh.log").read_text().splitlines()]
    assert asked and all(len(argv) == 2 and argv[0] == "api" and argv[1] in machine.answers for argv in asked)
    shown = set((machine.out / "git.log").read_text().splitlines())
    assert shown == {f"--no-optional-locks show {scope.reference(n)}:{scope.filename(n)}" for n in (7, 8)}
    source = REPORT.read_text()
    assert source.count("subprocess.run(") == 2                            # `gh api <path>` and `git show`, as counted above
    imported = {name.name for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Import) for name in node.names}
    assert imported == {"argparse", "datetime", "importlib.util", "json", "os", "re", "statistics", "subprocess", "sys"}


def test_a_week_without_a_run_is_one_line(machine) -> None:
    later = NOW + dt.timedelta(days=30)
    done = machine(now=later)
    assert (done.returncode, done.stderr) == (0, "")
    assert done.stdout == ("No build is recorded on this machine for the last 7 days (since 20 January 2027). "
                           "1 repository on a kit older than 1.75.0 writes no record: old.\n")
    assert not (machine.out / "gh.log").exists()                           # nothing to ask about
    shutil.rmtree(machine.home / "repos" / "old")
    done = machine("--days", "1", now=later)
    assert (done.returncode, done.stdout) == (0, "No build is recorded on this machine for the last 1 day (since 26 January 2027).\n")
    done = machine("--write", now=later)                                   # the timer's file says so too
    assert (machine.home / ".local/state/claude-build/reports/latest.md").read_text() == done.stdout


def test_without_github_the_rest_is_still_printed(machine) -> None:
    offline = machine("--offline")
    assert offline.returncode == 0 and not (machine.out / "gh.log").exists()
    assert "| alpha | 3 | 3 | 0 | not read: not asked (--offline) |" in offline.stdout
    assert "- alpha #2: the advisor was asked; the issue's comments were not read (not asked (--offline))" in offline.stdout
    assert "| planned | 2 | 19.5 min | 12 h 14 min |" in offline.stdout
    tools = machine.out / "bin"
    (tools / "gh").unlink()                                                # no gh on this machine
    missing = machine()
    assert missing.returncode == 0 and "| beta | 2 | 1 | 1 | not read: gh did not start (" in missing.stdout
    assert "1. alpha, run of 2026-12-26 10:00 (#2): 22 h 29 min after #2 was blocked" in missing.stdout


def test_an_answer_of_another_shape_is_named_and_stops_nothing(machine) -> None:
    machine.answers["repos/acme/alpha/releases?per_page=30"] = {"message": "moved"}
    machine.answers["repos/acme/alpha/pulls?state=open&per_page=100"] = [{"number": 31}]
    machine.answers["repos/acme/alpha/issues/2/comments?per_page=100"] = [{"body": 7}]
    (machine.out / "answers.json").write_text(json.dumps(machine.answers))
    done = machine()
    assert (done.returncode, done.stderr) == (0, "")
    assert "| alpha | 3 | 3 | 0 | not read: an answer of another shape |" in done.stdout
    assert "| alpha | 1.76.1 | not read: an answer of another shape |" in done.stdout
    assert "- alpha #2: the advisor was asked; the issue's comments were not read\n" in done.stdout


def test_github_that_does_not_answer_is_asked_once(monkeypatch) -> None:
    calls = []

    def slow(argv, **kwargs):
        calls.append(argv)
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])
    monkeypatch.setattr(report.subprocess, "run", slow)
    hub = report.GitHub(offline=False)
    for _ in range(3):
        with pytest.raises(report.Offline):
            hub.get("repos/acme/alpha/releases?per_page=30")
    assert calls == [["gh", "api", "repos/acme/alpha/releases?per_page=30"]]


@pytest.mark.parametrize("risks, decision, council", [
    ([], {"kind": "low"}, False), (["money"], {"kind": "council"}, True), (["uncertain"], {"kind": "unavailable"}, True),
    ([], {"kind": "owner"}, True)])
def test_a_plan_that_went_to_the_council_is_the_sensitive_lane(tmp_path: Path, risks, decision, council) -> None:
    repo = repository(tmp_path, "gamma", "1.76.1")
    assert report.sensitive(repo, 4) is False                              # no approval here: planned
    approve(repo, 4, risks, decision)
    assert report.sensitive(repo, 4) is council
    assert report.sensitive(repo, "4; rm") is False and report.sensitive(tmp_path / "nowhere", 4) is False


def test_an_issue_of_a_plan_counts_as_planned_also_when_it_is_built_directly_later(machine) -> None:
    """A limit, written down: the record says which plan named an issue, not how a later run was started."""
    alpha = machine.home / "repos" / "alpha"
    session(alpha, "aaaaaaa4", 1, 27, "worker 20:00 20:10,merge 20:10")
    assert "| planned | 3 |" in machine("--offline").stdout


def test_what_the_report_looks_for_is_what_the_kit_writes() -> None:
    assert advisor.COUNTS.startswith(report.COUNTED + "{link})")           # the build's confirming comment
    assert f'f"{report.SYNC}{{version}}-{{branch}}"' in (KIT / "bin" / "kit-update").read_text()
    assert (scope.reference(7), scope.filename(7)) == ("refs/ship-kit/approved/7", "docs/prd/milestone-7.scope.json")
    assert scope.risk.decision(Path("/nonexistent"), "m", "x", [], None) == {"kind": "low"}
    assert set(report.LANES) == {"direct", "planned", "sensitive"}         # build_risk.lane's three words
    assert all(f'return "{lane}"' in (ROOT / "scripts/build_risk.py").read_text() for lane in report.LANES)
    first = (KIT / "CHANGELOG.md").read_text().split("\n## [")
    assert any(part.startswith("1.75.0]") and "(#405)" in part for part in first)
    assert report.RECORDS_FROM == (1, 75, 0)
    assert timing.path(Path("x")).parents[1] == Path.home() / ".local/state/claude-build"
    assert report.STAMP.search(report_block("1.2.3")).group(1) == "1.2.3"


def test_wrong_arguments_end_with_2(machine) -> None:
    assert machine("--days", "0").returncode == 2
    assert machine(now=NOW.replace(tzinfo=None)).returncode == 2
    assert machine("--post").returncode == 2


def test_the_timer_runs_the_report_weekly_and_its_install_command_is_written_down() -> None:
    host = KIT / "host"
    service, timer, readme = ((host / name).read_text() for name in ("kit-report.service", "kit-report.timer", "README.md"))
    assert "ExecStart=%h/repos/ship-kit/bin/kit-report --write\n" in service and "StandardOutput=null" in service
    assert "OnCalendar=Mon 06:40\n" in timer and "Persistent=true" in timer and "WantedBy=timers.target" in timer
    assert "install -m 0644 -D -t ~/.config/systemd/user ~/repos/ship-kit/host/kit-report.service" in readme
    assert "systemctl --user enable --now kit-report.timer" in readme
    assert os.access(REPORT, os.X_OK)
