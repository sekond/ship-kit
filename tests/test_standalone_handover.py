"""A pull request written outside the loop, handed to it for review and merge (#412).

The standalone merge cannot start a Codex session: Codex runs with its own sandbox off, which the owner allows
inside the build unit only. So where Codex is the reviewer the pull request goes to the loop, by a direct run
on its issue after the author is recorded. This file holds the loop's half of that.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from harness import Harness, git
from test_build_provider import AUTHORS, _tool, starts
from test_build_serial import _fakes_executable, direct_run, direct_summaries, prs_of  # noqa: F401 — the fixture applies here too


def outside(h: Harness, n: int, draft: bool = False, also: str = "", more: str = "") -> str:
    """What a session of the owner's leaves at the end of a standalone /issue: the branch pushed from a
    worktree of the main checkout, which still has it checked out, a ready pull request that closes the
    issue, and the issue labelled `in-progress`. The loop knows nothing of it."""
    tree = h.tmp / "by-hand"
    git("worktree", "add", "-q", "-b", f"issue-{n}", str(tree), "origin/main", cwd=h.repo)
    (tree / "work").mkdir(exist_ok=True)
    (tree / "work" / f"issue-{n}.txt").write_text("done by hand\n")
    if also:
        (tree / also).parent.mkdir(parents=True, exist_ok=True)
        (tree / also).write_text("on: push\n")
    git("add", "-A", cwd=tree)
    git("commit", "-q", "-m", f"[#{n}] work", cwd=tree)
    git("push", "-q", "-u", "origin", f"issue-{n}", cwd=tree)
    head = git("rev-parse", "HEAD", cwd=tree).strip()
    number = str(max(int(k) for k in h.gh["issues"]) + 1)
    h.gh["prs"][number] = {"head": f"issue-{n}", "state": "OPEN", "isDraft": draft, "reviewDecision": None, "files": [],
                           "renamed": {}, "lines": {}, "comments": [], "headRefOid": head, "issue": n,
                           "url": f"https://github.com/example/repo/pull/{number}",
                           "body": f"Closes #{n}\n\n## Changelog line\n\nA line.{more}"}
    return head


@pytest.mark.parametrize("author, reviewer", [("claude", "codex"), ("codex", "claude")])
def test_the_loop_reviews_a_pull_request_it_did_not_write_with_the_other_provider_and_merges_it(
        tmp_path: Path, monkeypatch, author: str, reviewer: str) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline", labels=("in-progress",))        # as /issue leaves it: not `ready`
    h.codex()
    head = outside(h, 1)
    h.env()                                                # the fake GitHub's state, as the test made it
    assert not (tmp_path / AUTHORS).exists()
    assert _tool(h, "wrote", "1", author).returncode == 0  # what the standalone merge records before it hands over
    assert direct_run(h, monkeypatch, 1, config={"reviewer_provider": "other"})[0] == 0
    assert h.starts("worker") == 0                         # nothing is written again
    assert starts(h, "reviewer") == [reviewer]
    [pr] = prs_of(h, 1)
    assert pr["state"] == "MERGED" and pr["headRefOid"] == head            # the head the session pushed, reviewed as it was
    issue = h.github()["issues"]["1"]
    assert issue["state"] == "CLOSED" and "in-progress" not in issue["labels"]
    assert "**1 merged, 0 blocked, 0 waiting.**" in direct_summaries(h)[0]
    assert not (tmp_path / AUTHORS).exists() or json.loads((tmp_path / AUTHORS).read_text()) == {}   # forgotten with the merge
    assert git("rev-parse", "HEAD", cwd=tmp_path / "by-hand").strip() == head   # the owner's worktree is as it was


def test_without_a_recorded_author_the_loop_does_not_guess(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline", labels=("in-progress",))
    h.codex()
    outside(h, 1)
    assert direct_run(h, monkeypatch, 1, config={"reviewer_provider": "other"})[0] == 0
    assert not h.starts("worker") and not h.starts("reviewer") and prs_of(h, 1)[0]["state"] == "OPEN"
    assert "python3 scripts/build_session.py wrote 1 claude" in h.comments(1)[-1]


def asked_by_the_merge(h: Harness, n: int, config: dict):
    """The question the standalone merge asks before it hands a pull request over: the kit's own, as rendered."""
    def load(name):
        spec = importlib.util.spec_from_file_location(name, h.repo / f"scripts/{name}.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    scope, review = load("build_scope"), load("build_review")
    row, tree = h.gh["issues"][str(n)], h.tmp / "by-hand"
    changed = git("diff", "--name-only", "origin/main...HEAD", cwd=tree).split()
    [pr] = [pr for pr in h.gh["prs"].values() if pr["head"] == f"issue-{n}"]

    def done(b):                                  # as standalone_review.completed answers: None for what cannot be read
        other = h.gh["issues"].get(str(b))
        return None if other is None else (other["state"], other.get("state_reason")) == ("CLOSED", "COMPLETED")
    return scope.refused({"number": n, "title": row["title"], "body": row["body"], "labels": row["labels"]},
                         config.get("sensitive_paths"), changed, done, review.closes(pr["body"], n))


@pytest.mark.parametrize("case, why", [
    ("taken", ""), ("in review", ""), ("sensitive", "#1 is sensitive (auth/security)"),
    ("needs", "has a `Needs:` line, and a direct run hands no input to a session. Plan it with /build"),
    ("no label", "not labelled `ready`. Label it, or plan it with /build"), ("blocked", "labelled `blocked`"),
    ("blocker", "waiting for #3"), ("blocker done", ""),
    ("workflow", "its pull request changes .github/workflows/x.yml, and a direct run pushes no workflow file"),
    ("tracking title", "its title begins with `Build: `, which the build reads as one of its own tracking issues"),
    ("second closing word", "its pull request does not close #1 alone, and the build reviews a pull request that "
                            "closes its issue and no other"),
    ("blocker missing", "#7, which it is blocked by, could not be read")])
def test_the_merge_hands_over_what_a_direct_run_goes_on_with(tmp_path: Path, monkeypatch, capsys,
                                                            case: str, why: str) -> None:
    """First review of #444: the merge sent the owner to `/build N` for issues the direct run refuses at its
    start or holds at their turn. Both now ask the same question, and here both answer it for the same issue.
    The last three cases are #446's. Not asked by the merge: what the loop finds only when it prepares the
    branch (a conflict with the integration branch, `generated_check`, `verify_affected`)."""
    h, config = Harness(tmp_path), {"reviewer_provider": "other"}
    labels = {"no label": (), "blocked": ("in-progress", "blocked"), "in review": ("in-review",)}.get(case, ("in-progress",))
    h.issue(1, "pipeline", labels=labels, needs="MAP_URL" if case == "needs" else "",
            blocked_by=(7,) if case == "blocker missing" else (3,) if case.startswith("blocker") else (),
            extra="Reword the login and session sentences.\n" if case == "sensitive" else "")
    if case == "tracking title":
        h.gh["issues"]["1"]["title"] = "Build: a page"
    if case in ("blocker", "blocker done"):       # second review of #444: not named in the run, so it is not built in it
        h.issue(3, "data")
        if case == "blocker done":
            h.gh["issues"]["3"].update(state="CLOSED", state_reason="COMPLETED")
    if case == "sensitive":                       # with a list, an issue without a `Files:` line is judged by its words
        config["sensitive_paths"] = ["functions/auth/"]
    h.codex()
    outside(h, 1, also=".github/workflows/x.yml" if case == "workflow" else "",
            more="\n\nThis also fixes #5." if case == "second closing word" else "")
    h.env()
    assert _tool(h, "wrote", "1", "claude").returncode == 0
    assert asked_by_the_merge(h, 1, config) == why
    code = direct_run(h, monkeypatch, 1, config=config)[0]
    merged = prs_of(h, 1)[0]["state"] == "MERGED"
    assert merged is (not why) and h.starts("worker") == 0
    assert code == (5 if case in ("sensitive", "tracking title") else 0) and starts(h, "reviewer") == (["codex"] if merged else [])
    if case == "workflow":
        assert "a direct run pushes no workflow file" in h.comments(1)[-1]
    elif case == "second closing word":
        assert "PR must close only the approved issue #1" in h.comments(1)[-1]
    elif case == "blocker missing":
        assert "#7 does not exist" in h.comments(1)[-1]
    elif why and case not in ("sensitive", "blocked", "tracking title"):
        assert why.split(". ")[0] in direct_summaries(h)[0]


@pytest.mark.parametrize("added", ["functions/auth/s.py", ".github/workflows/x.yml"])
def test_a_head_the_loop_did_not_push_is_judged_as_its_own_push_is(tmp_path: Path, monkeypatch, added: str) -> None:
    """First review of #444: the standalone merge judged one head and recorded only the author. A commit pushed
    after that reached Codex's review and the merge unjudged, because the loop compared the changed paths only
    where it pushed itself. It now asks the same two questions of a ready head it found."""
    h = Harness(tmp_path)
    h.issue(1, "pipeline", labels=("in-progress",), files="work/issue-1.txt")
    h.codex()
    outside(h, 1)
    h.env()
    assert _tool(h, "wrote", "1", "claude").returncode == 0
    tree = tmp_path / "by-hand"                    # after the hand-over: one more commit on the branch
    (tree / added).parent.mkdir(parents=True, exist_ok=True)
    (tree / added).write_text("on: push\n" if added.endswith(".yml") else "KEY = 1\n")
    git("add", "-A", cwd=tree)
    git("commit", "-q", "-m", "[#1] one more", cwd=tree)
    git("push", "-q", "origin", "issue-1", cwd=tree)
    state = json.loads(h.state.read_text())
    [number] = [k for k, pr in state["prs"].items() if pr["head"] == "issue-1"]
    state["prs"][number]["headRefOid"] = git("rev-parse", "HEAD", cwd=tree).strip()
    h.state.write_text(json.dumps(state))
    assert direct_run(h, monkeypatch, 1, config={"reviewer_provider": "other", "sensitive_paths": ["functions/auth/"]})[0] == 0
    assert not h.starts("worker") and not h.starts("reviewer") and prs_of(h, 1)[0]["state"] == "OPEN"
    assert "**0 merged, 1 blocked, 0 waiting.**" in direct_summaries(h)[0]
    assert "issue-1 changes" in h.comments(1)[-1] and added in h.comments(1)[-1]
