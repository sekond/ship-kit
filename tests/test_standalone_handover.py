"""A pull request written outside the loop, handed to it for review and merge (#412).

The standalone merge cannot start a Codex session: Codex runs with its own sandbox off, which the owner allows
inside the build unit only. So where Codex is the reviewer the pull request goes to the loop, by a direct run
on its issue after the author is recorded. This file holds the loop's half of that.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness import Harness, git
from test_build_provider import AUTHORS, _tool, starts
from test_build_serial import _fakes_executable, direct_run, direct_summaries, prs_of  # noqa: F401 — the fixture applies here too


def outside(h: Harness, n: int, draft: bool = False) -> str:
    """What a session of the owner's leaves at the end of a standalone /issue: the branch pushed from a
    worktree of the main checkout, which still has it checked out, a ready pull request that closes the
    issue, and the issue labelled `in-progress`. The loop knows nothing of it."""
    tree = h.tmp / "by-hand"
    git("worktree", "add", "-q", "-b", f"issue-{n}", str(tree), "origin/main", cwd=h.repo)
    (tree / "work").mkdir(exist_ok=True)
    (tree / "work" / f"issue-{n}.txt").write_text("done by hand\n")
    git("add", "-A", cwd=tree)
    git("commit", "-q", "-m", f"[#{n}] work", cwd=tree)
    git("push", "-q", "-u", "origin", f"issue-{n}", cwd=tree)
    head = git("rev-parse", "HEAD", cwd=tree).strip()
    number = str(max(int(k) for k in h.gh["issues"]) + 1)
    h.gh["prs"][number] = {"head": f"issue-{n}", "state": "OPEN", "isDraft": draft, "reviewDecision": None, "files": [],
                           "renamed": {}, "lines": {}, "comments": [], "headRefOid": head, "issue": n,
                           "url": f"https://github.com/example/repo/pull/{number}",
                           "body": f"Closes #{n}\n\n## Changelog line\n\nA line."}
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
