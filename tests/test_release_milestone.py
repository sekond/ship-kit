"""Run the rendered release reconciliation against disposable Git history and fake GitHub pages."""
import importlib.util
import subprocess

import pytest
import yaml

from rendered import PROMOTING, ROOT, render
from test_release_tag import _git


def load(promoting=False):
    root = render(PROMOTING) if promoting else ROOT
    job = yaml.safe_load((root / ".github/workflows/release.yml").read_text())["jobs"]["milestone"]
    assert {"tag", "smoke"} <= set(job["needs"])
    assert job["steps"][-1]["run"].strip() == "python3 scripts/release_milestone.py"
    spec = importlib.util.spec_from_file_location("file_release", root / "scripts/release_milestone.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Github:
    def __init__(self, fail=""):
        self.calls, self.members, self.fail, self.state = [], set(), fail, "open"

    def __call__(self, path, *args):
        self.calls.append((path, args))
        if path == "graphql" or "/pulls/" in path:
            pr = int(next(a.split("=")[1] for a in args if a.startswith("number="))
                     if path == "graphql" else path.rsplit("/", 1)[1])
            if pr == 41 and self.fail == "lookup":
                raise subprocess.CalledProcessError(1, ["gh"])
            if path != "graphql":
                return {"merged": True, "body": ("Closes #7, fixes #9\r\nSee #12, `closes #13`\n"
                                                  "```\nCloses #14\n```" if pr == 40 else "Resolves: #8")}
            assert "--paginate" in args and "--slurp" in args

            def page(n, more):
                node = {"number": n, "repository": {"nameWithOwner": "o/r"}}
                refs = {"nodes": [node], "pageInfo": {"hasNextPage": more}}
                return {"data": {"repository": {"pullRequest": {"merged": True, "closingIssuesReferences": refs}}}}
            if self.fail == "truncated":
                return [page(7, True)]
            return [page(7, True), page(8, False)] if pr == 40 else [page(8, False)]
        if "milestones?" in path:
            return [[], [{"number": 5, "title": "v1.0.0", "state": self.state}]]
        if "issues?" in path:
            rows = [{"number": n, "state": "closed", "state_reason": "completed"} for n in self.members]
            return [rows[:-1] if self.fail == "membership" else rows]
        if "/issues/" in path:
            n = int(path.rsplit("/", 1)[1])
            if "-X" in args:
                if self.fail == "write" and n == 8:
                    raise subprocess.CalledProcessError(1, ["gh"])
                self.members.add(n)
            return {"number": n, "state": "closed", "state_reason": "completed"}
        assert path == "repos/o/r/milestones/5" and "state=closed" in args
        self.state = "closed"
        return {"number": 5, "state": "closed"}


@pytest.mark.parametrize("promoting", [False, True])
def test_file_complete_set_only_once(promoting):
    mod, gh = load(promoting), Github()
    mod.file_issues("o/r", "v1.0.0", [40, 41], gh)
    assert gh.state == "closed" and gh.members == ({7, 8, 9} if promoting else {7, 8})
    writes = [(p, args) for p, args in gh.calls if "-X" in args and "/issues/" in p]
    assert len(writes) == len(gh.members)
    assert all("milestone=5" in a and ("state=closed" in a) == promoting for _, a in writes)
    gh.calls.clear()
    mod.file_issues("o/r", "v1.0.0", [40, 41], gh)
    assert not any("-X" in args for _, args in gh.calls)


@pytest.mark.parametrize("fail", ["lookup", "truncated", "write", "membership"])
def test_failed_reconciliation_keeps_milestone_open(fail):
    mod, gh = load(), Github(fail)
    with pytest.raises((ValueError, subprocess.CalledProcessError)):
        mod.file_issues("o/r", "v1.0.0", [40, 41], gh)
    assert gh.state == "open"
    if fail in {"lookup", "truncated"}:
        assert not any("-X" in args for _, args in gh.calls)
    gh.fail = ""
    mod.file_issues("o/r", "v1.0.0", [40, 41], gh)
    assert gh.state == "closed" and gh.members == {7, 8}


def test_empty_release_requires_successful_listing():
    mod, gh = load(), Github()
    mod.file_issues("o/r", "v1.0.0", [], gh)
    assert gh.state == "closed"
    assert any("issues?" in p for p, _ in gh.calls)


def test_log_range_uses_only_this_release(tmp_path, monkeypatch):
    mod = load()
    monkeypatch.chdir(tmp_path)
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "commit", "--allow-empty", "-qm", "Older (#1)")
    older = _git(tmp_path, "rev-parse", "HEAD")
    _git(tmp_path, "tag", "v0.9.0")
    _git(tmp_path, "commit", "--allow-empty", "-qm", "[#7] Implement export")
    custom = _git(tmp_path, "rev-parse", "HEAD")
    _git(tmp_path, "commit", "--allow-empty", "-qm", "Merge pull request #41 from staging (#40)")
    sha = _git(tmp_path, "rev-parse", "HEAD")
    _git(tmp_path, "commit", "--allow-empty", "-qm", "Future (#51)")
    future = _git(tmp_path, "rev-parse", "HEAD")

    def page(rows, more):
        nodes = [{"number": n, "mergeCommit": {"oid": commit}} for n, commit in rows]
        result = {"totalCount": 4, "nodes": nodes, "pageInfo": {"hasNextPage": more}}
        return {"data": {"repository": {"pullRequests": result}}}

    data = [page([(1, older), (39, custom)], True), page([(41, sha), (51, future)], False)]

    def lookup(path, *args):
        assert path == "graphql" and "--paginate" in args and "--slurp" in args
        return data

    assert mod.pull_requests("o/r", older, lookup) == [1]
    assert mod.pull_requests("o/r", sha, lookup) == [39, 41]
    with pytest.raises(ValueError):
        mod.pull_requests("o/r", sha, lambda *_: data[:1])
    with pytest.raises(ValueError):
        mod.pull_requests("o/r", sha, lambda *_: [data[0], page([(1, older), (41, sha)], False)])
    with pytest.raises(ValueError):
        mod.pull_requests("o/r", sha, lambda *_: [data[0], page([(40, older), (51, future)], False)])
