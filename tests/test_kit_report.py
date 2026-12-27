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
COMMENTS = "repos/acme/alpha/issues/2/comments?per_page=100&since=2026-12-21T06:00:00Z"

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


# The report under Python's audit hook: every file it opens for writing, every folder it makes, every rename and
# mode change must lie in the one folder it may write, every program it starts must be one of its two
# questions, and an event of a kind that changes or sends something ends the run at once (exit 97, past any
# `except` of the report's own).
AUDITED = '''import os, runpy, sys
MAY = os.environ["KIT_REPORT_MAY_WRITE"]
WRITE = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
NEVER = ("socket.", "urllib.", "http.", "ftplib.", "smtplib.", "poplib.", "imaplib.", "nntplib.", "telnetlib.", "ssl.",
         "webbrowser.", "ctypes.", "os.system", "os.exec", "os.spawn", "os.fork", "os.forkpty", "os.startfile", "pty.spawn",
         "os.kill", "os.killpg", "signal.", "shutil.", "tempfile.", "os.remove", "os.rmdir", "os.symlink", "os.link",
         "os.truncate", "os.chown", "os.chflags", "os.utime", "os.setxattr", "os.removexattr", "os.mkfifo", "os.mknod",
         "sqlite3.", "mmap.", "fcntl.", "resource.")


def inside(path):
    return isinstance(path, (str, bytes, os.PathLike)) and (os.path.abspath(os.fsdecode(path)) + os.sep).startswith(MAY + os.sep)


def question(argv):
    argv = [os.fsdecode(part) for part in argv]
    return (len(argv) == 3 and argv[:2] == ["gh", "api"] and not argv[2].startswith("-")
            or len(argv) == 4 and argv[:3] == ["git", "--no-optional-locks", "show"])


def hook(event, args):
    bad = (event == "open" and isinstance(args[2], int) and args[2] & WRITE and not inside(args[0])
           or event in ("os.mkdir", "os.chmod") and not inside(args[0])
           or event == "os.rename" and not (inside(args[0]) and inside(args[1]))
           or event in ("subprocess.Popen", "os.posix_spawn") and not question(args[1])
           or event.startswith(NEVER))
    if bad:
        os.write(2, f"audit: {event} {args!r}\\n".encode(errors="replace"))
        os._exit(97)


sys.addaudithook(hook)
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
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
    session(beta, "bbbbbbb5", 15, 26, "worker 09:00 09:02,merge 09:02")           # a third one: the median is not the mean
    session(beta, "bbbbbbb3", 13, 28, "worker 07:00 07:30,merge 07:31")           # after the report's moment
    with timing.path(beta).open("a") as record:                                  # what is no event is skipped
        record.write('not json\n{"run": "bbbbbbb4", "phase": "worker", "issue": 14, "start": "2026-12-27T10:00:00+00:00"}\n'
                     '{"run": "bbbbbbb4", "phase": "holiday", "start": "2026-12-27T10:00:00+00:00", "end": "2026-12-27T11:00:00+00:00"}\n')

    week, earlier, later = "2026-12-26T12:00:00Z", "2026-12-21T05:59:00Z", "2026-12-28T06:00:00Z"   # inside; the edges
    old, stranger = (f"https://github.com/acme/alpha/issues/2#issuecomment-{n}" for n in (5, 20))
    mine = {"created_at": week, "author_association": "OWNER"}
    answers = {
        "repos/acme/alpha/releases?per_page=30": [
            {"tag_name": "v1.2.0", "published_at": week}, {"tag_name": "v1.1.0", "published_at": earlier},
            {"tag_name": "v1.3.0", "published_at": None}, {"tag_name": "v1.4.0", "published_at": later}],
        "repos/acme/beta/releases?per_page=30": [], "repos/acme/fresh/releases?per_page=30": [],
        "repos/acme/old/releases?per_page=30": {"fails": "gh: Not Found (HTTP 404)"},
        COMMENTS: [
            {**mine, "html_url": old, "created_at": earlier, "body": "[decision] Keep the old name.\nReason: last week's."},
            {**mine, "html_url": old + "6", "created_at": earlier, "body": advisor.COUNTS.format(link=old)},   # before the window
            {**mine, "html_url": "https://github.com/acme/alpha/issues/2#issuecomment-9",
             "body": "[decision] Rename the module.\nReason: none given."},                  # never confirmed: none
            {**mine, "html_url": DECISION, "body": "[decision] Use the metric table.\nReason: the issue names no unit."},
            {**mine, "html_url": "https://github.com/acme/alpha/issues/2#issuecomment-12", "body": advisor.COUNTS.format(link=DECISION)},
            # Anyone can comment on a public repository: neither a decision nor its confirmation by a stranger counts.
            {"created_at": week, "author_association": "NONE", "html_url": stranger, "body": "[decision] Text of a stranger."},
            {"created_at": week, "author_association": "NONE", "html_url": stranger + "1", "body": advisor.COUNTS.format(link=stranger)},
            {**mine, "html_url": old + "7", "created_at": later, "body": advisor.COUNTS.format(link=DECISION)}],   # after it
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

    (out / "audited.py").write_text(AUDITED)

    def run(*args: str, path: str = str(tools), now: dt.datetime = NOW, audited: bool = False) -> subprocess.CompletedProcess:
        env = {"HOME": str(home), "PATH": path, "TZ": "UTC", "KIT_REPORT_GH": str(out / "answers.json"),
               "KIT_REPORT_GH_LOG": str(out / "gh.log"), "KIT_REPORT_GIT_LOG": str(out / "git.log"),
               "KIT_REPORT_MAY_WRITE": str(home / ".local/state/claude-build/reports"),
               # Unaudited, a compiled copy of a module would go here, where the test looks for the kit's own.
               # Audited, Python itself must write none, or its own library's would end the run.
               **({"PYTHONDONTWRITEBYTECODE": "1"} if audited else {"PYTHONPYCACHEPREFIX": str(out / "bytecode")}),
               # setup-python's interpreter on a self-hosted runner does not start without it.
               **{name: os.environ[name] for name in ("LD_LIBRARY_PATH",) if name in os.environ}}
        return subprocess.run([sys.executable, *([str(out / "audited.py")] if audited else []), str(REPORT),
                               "--root", str(root), "--now", now.isoformat(), *args],
                              env=env, capture_output=True, text=True, timeout=120)
    run.home, run.out, run.answers = home, out, answers
    return run


EXPECTED = f"""# Builds, 21 December 2026 to 28 December 2026

Kit {VERSION}. 6 runs in 2 of 4 repositories: 5 issues merged, 1 blocked.

## Per repository

| Repository | Runs | Merged | Blocked | Releases |
|---|---|---|---|---|
| alpha | 3 | 3 | 0 | 1 (v1.2.0) |
| beta | 3 | 2 | 1 | 0 |
| fresh | 0 | 0 | 0 | 0 |
| old | no record (kit 1.70.0) | - | - | not read: gh: Not Found (HTTP 404) |

A kit older than 1.75.0 writes no record, so a build in old is not counted.

## Per lane

| Lane | Runs | Median machine time | Median wait for the owner |
|---|---|---|---|
| direct | 3 | 10.0 min | 0.0 min |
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
    """Fails on any write outside the report's own file, wherever it is, and on anything sent: the run is
    audited (AUDITED), the whole home, every `.git` included, is compared, `gh` is asked questions only, `git`
    only shows a file, and the kit's own module leaves no compiled copy."""
    before = seen(machine.home)
    done = machine(audited=True)
    assert (done.returncode, done.stderr) == (0, "") and seen(machine.home) == before   # printed: nothing changed at all
    assert machine().returncode == 0                                       # unaudited, for the compiled copy below
    done = machine("--write", audited=True)
    assert (done.returncode, done.stderr) == (0, "")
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
    tree = ast.walk(ast.parse(REPORT.read_text()))
    imported = {name.name if isinstance(node, ast.Import) else f"{node.module}.{name.name}" for node in tree
                if isinstance(node, (ast.Import, ast.ImportFrom)) for name in node.names}
    assert imported == {"argparse", "datetime", "importlib.util", "json", "os", "re", "statistics", "subprocess", "sys",
                        "__future__.annotations", "pathlib.Path"}


@pytest.mark.parametrize("line", [
    "Path('/proc/self/cwd/kit-report-was-here').write_text('x')",        # a file outside the home
    "__import__('urllib.request').request.urlopen(__import__('urllib.request').request.Request('http://127.0.0.1:9/', data=b'x'))",
    "os.system('true')", "subprocess.run(['gh', 'api', '-X', 'POST', 'repos/acme/alpha/issues'])",
    "subprocess.run(['git', 'commit', '--allow-empty', '-m', 'x'], cwd=a.root / 'alpha')", "(a.root / 'alpha' / 'CLAUDE.md').unlink()"])
def test_the_audit_ends_a_report_that_writes_or_sends(machine, tmp_path: Path, monkeypatch, line: str) -> None:
    """The proof above is only as good as its hook: each of these, put into the report, ends the audited run."""
    source = REPORT.read_text()
    anchor = "    text = report(a.root, now, a.days, a.offline)"
    assert source.count(anchor) == 1
    changed = tmp_path / "kit" / "bin" / "kit-report"
    changed.parent.mkdir(parents=True)
    changed.write_text(source.replace(anchor, f"    {line}\n{anchor}"))
    for part in ("VERSION", "templates"):                                  # what the report reads of its kit
        (tmp_path / "kit" / part).symlink_to(KIT / part)
    monkeypatch.setattr(sys.modules[__name__], "REPORT", changed)
    monkeypatch.chdir(tmp_path)
    done = machine(audited=True)
    assert done.returncode == 97 and done.stderr.startswith("audit: "), done.stderr
    assert not (tmp_path / "kit-report-was-here").exists()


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
    assert missing.returncode == 0 and "| beta | 3 | 2 | 1 | not read: gh did not start (" in missing.stdout
    assert "1. alpha, run of 2026-12-26 10:00 (#2): 22 h 29 min after #2 was blocked" in missing.stdout


def test_an_answer_of_another_shape_is_named_and_stops_nothing(machine) -> None:
    machine.answers["repos/acme/alpha/releases?per_page=30"] = {"message": "moved"}
    machine.answers["repos/acme/alpha/pulls?state=open&per_page=100"] = [{"number": 31}]
    machine.answers[COMMENTS] = [{"body": 7, "author_association": "OWNER"}]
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
    ([], {"kind": "low"}, False), (["money"], {"kind": "council"}, True), (["auth/security"], {"kind": "owner"}, True),
    (["more than eight issues", "auth/security"], {"kind": "unavailable"}, True),
    # The council also sees a plan for its size or on the advisor's word: that is a planned run, as the lane says.
    (["more than eight issues"], {"kind": "council"}, False), (["advisor"], {"kind": "council"}, False),
    ("money", {"kind": "council"}, False), (None, {"kind": "low"}, False)])
def test_a_plan_about_one_of_the_two_subjects_is_the_sensitive_lane(tmp_path: Path, risks, decision, council) -> None:
    repo = repository(tmp_path, "gamma", "1.76.1")
    assert report.sensitive(repo, 4) is False                              # no approval here: planned
    approve(repo, 4, risks, decision)
    assert report.sensitive(repo, 4) is council
    assert report.sensitive(repo, "4; rm") is False and report.sensitive(tmp_path / "nowhere", 4) is False


def plan(*issues: tuple) -> list[dict]:
    return [{"number": n, "title": title, "body": body, "labels": ["ready", *labels]}
            for n, (title, body, labels) in enumerate(issues, 1)]


HARMLESS = ("Correct the footer", "Done when: it reads right.\nFiles: site/footer.html\n", [])


@pytest.mark.parametrize("issues, globs, advice", [
    (plan(HARMLESS), None, ""), (plan(HARMLESS), ["src/auth/**"], ""),
    (plan(("Tidy the session module", "Files: src/auth/session.py\n", [])), ["src/auth/**"], ""),   # a listed path
    (plan(HARMLESS, ("Tidy two modules", "Files: lib/a.py, src/auth/session.py\n", [])), ["src/auth/**"], ""),
    (plan(("Refresh login tokens", "Files: lib/a.py\n", [])), None, ""),             # no list: the wording
    (plan(("Adjust the invoice total", "Files: lib/a.py\n", [])), None, ""),
    (plan(("Correct the footer", "Files: site/footer.html\n", ["payments"])), ["src/auth/**"], ""),   # a label
    (plan(*[HARMLESS] * 9), ["src/auth/**"], ""),                                    # the council for its size
    (plan(HARMLESS), ["src/auth/**"], "COUNCIL: yes"),                               # ... and on the advisor's word
])
def test_the_reports_sensitive_lane_is_the_kits(tmp_path: Path, issues, globs, advice) -> None:
    """The risks are the kit's own (`build_risk.reasons`, as `build_scope.proposal` pins them), and the answer
    is held against `build_risk.lane` for the same issues."""
    risk = scope.risk
    risks = risk.reasons({"title": "A milestone"}, "The plan.", issues, advice, globs)
    lane = risk.lane(issues, globs, "planned")[0]
    repo = repository(tmp_path, "gamma", "1.76.1")
    approve(repo, 4, risks, {"kind": "council" if risks else "low"})
    assert report.sensitive(repo, 4) is (lane == "sensitive"), (risks, lane)
    assert bool(risks) or lane == "planned"                                # every sensitive plan here had a risk to pin


def test_the_cases_above_hold_both_lanes_and_the_path_form() -> None:
    risk = scope.risk
    listed = risk.reasons({"title": "m"}, "", plan(("Tidy", "Files: src/auth/session.py\n", [])), "", ["src/auth/**"])
    assert listed == [report.LISTED + "src/auth/session.py"]
    assert risk.reasons({"title": "m"}, "", plan(*[HARMLESS] * 9), "COUNCIL: yes", []) == ["more than eight issues", "advisor"]


def test_an_issue_of_a_plan_counts_as_planned_also_when_it_is_built_directly_later(machine) -> None:
    """A limit, written down: the record says which plan named an issue, not how a later run was started."""
    alpha = machine.home / "repos" / "alpha"
    session(alpha, "aaaaaaa4", 1, 27, "worker 20:00 20:10,merge 20:10")
    said = machine("--offline").stdout
    assert "| planned | 3 |" in said
    waits = said.split("## The three longest waits\n\n")[1].splitlines()      # four runs waited: the three longest are named
    assert [line[:2] for line in waits] == ["1.", "2.", "3."] and "28.0 min" not in "".join(waits)
    assert waits[0] == "1. alpha, run of 2026-12-27 20:00 (#1): 56 h 42 min after an earlier run stopped on #1"


def test_a_wait_is_named_after_the_issue_it_began_with(machine) -> None:
    """A run takes up two issues an earlier run left: the wait began where the first was left, an interruption
    here, and the block of the other came days later."""
    beta = machine.home / "repos" / "beta"
    session(beta, "bbbbbbb6", 21, 22, "worker 08:00 08:30")                # interrupted: no pull request, no block
    session(beta, "bbbbbbb7", 22, 26, "worker 08:00 08:10,blocked 08:10")
    session(beta, "bbbbbbb8", 21, 27, "worker 08:30 08:40,merge 08:40")
    session(beta, "bbbbbbb8", 22, 27, "worker 08:41 08:50,merge 08:50")
    said = machine("--offline").stdout
    assert "1. beta, run of 2026-12-27 08:30 (#21, #22): 120 h 0 min after an earlier run stopped on #21" in said


def test_a_comment_that_holds_half_a_character_stops_nothing(machine) -> None:
    for row in machine.answers[COMMENTS]:
        row["body"] = row["body"].replace("Use the metric table.", "Use the metric table \ud83d.")
    (machine.out / "answers.json").write_text(json.dumps(machine.answers))
    done = machine("--write")
    assert (done.returncode, done.stderr) == (0, "") and "- alpha #2: Use the metric table ?. Reason" in done.stdout
    assert (machine.home / ".local/state/claude-build/reports/latest.md").read_text() == done.stdout


def test_what_the_report_looks_for_is_what_the_kit_writes() -> None:
    assert advisor.COUNTS.startswith(report.COUNTED + "{link})")           # the build's confirming comment
    assert report.WRITERS == advisor.WRITERS and report.SENSITIVE == scope.risk.SENSITIVE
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
    assert machine("--days", "0").returncode == 2 and machine("--days", "99999999999").returncode == 2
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
