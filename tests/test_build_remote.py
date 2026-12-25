"""Exercise routed side effects against a real file-only Git remote and a simulated GitHub."""
import copy
import importlib.util
import re
import shutil
import subprocess
from collections import Counter

import pytest
from rendered import ROOT

spec = importlib.util.spec_from_file_location("build_remote", ROOT / "scripts/build_remote.py")
remote = importlib.util.module_from_spec(spec)
spec.loader.exec_module(remote)

RUN = "d"*32
BODY = """Requirements for the approved task.

## Changelog line

Fix the fixture behavior.

## Verification

Red: pytest tests/test_fixture.py failed on missing behavior
Green: pytest tests/test_fixture.py passed after the repair"""
LINK = "ship-kit-issue-link"


class Fixture:
    REPO, INTEGRATION = "example/app", "main"

    def __init__(self, path):
        self.ROOT, self.origin = path / "repo", path / "origin"
        self.WT = self.ROOT / ".claude/worktrees/serial"         # the serial loop's checkout: never the controller's
        self.work = self.ROOT / ".claude/worktrees/build"
        self.ROOT.mkdir()
        self.git("init", "--bare", "-b", "main", str(self.origin))
        self.git("init", "-b", "main")
        self.git("config", "user.name", "Controller")
        self.git("config", "user.email", "controller@example.org")
        self.git("config", "core.autocrlf", "false")
        self.git("remote", "add", "origin", str(self.origin))
        (self.ROOT / "scripts").mkdir()
        shutil.copy(ROOT / "scripts/check_commit.py", self.ROOT / "scripts")
        (self.ROOT / "app.txt").write_text("before")
        self.git("add", "app.txt", "scripts")
        self.git("commit", "-m", "approved scope")
        self.scope = self.git("rev-parse", "HEAD")
        self.git("update-ref", "refs/ship-kit/approved/7", self.scope)
        self.git("push", "origin", "main")
        self.tasks, self.pulls, self.tracking, self.comments = {}, {}, [], []
        self.pin = dict(launch={"milestone": 7}, repo=self.REPO, checks=["tests", LINK], tasks=[])
        for n in (10, 11):
            task = dict(number=n, title=f"Task {n}", body=BODY, reopened=False)
            self.pin["tasks"].append(dict(issue=n, task=remote._digest(task)))
            self.tasks[n] = dict(task, milestone={"number": 7}, state="open", labels=[{"name": "bug"}])
        self.jobs, self.writes, self.lose, self.drop = [], Counter(), set(), set()
        self.controller = remote.Remote(self, self.pin, self.scope, RUN)

    def sh(self, args, cwd=None):
        return subprocess.run(args, cwd=cwd or self.ROOT, check=True, capture_output=True, text=True, timeout=30)

    def git(self, *args):
        return self.sh(["git", *args]).stdout.strip()

    def branch(self, n):
        return self.git("--git-dir", str(self.origin), "rev-parse", f"refs/heads/issue-{n}")

    def check_runs(self, sha):
        self.jobs = [dict(id=i, name=name, status="completed", conclusion="success",
                          head_sha=sha, app={"slug": "github-actions"})
                     for i, name in enumerate(self.pin["checks"], 1)]

    def gh(self, api, *args, js=False):
        assert api == "api"
        if args[0] == "user":
            return {"id": 123}
        writing = args[0] == "-X"
        prefix = "repos/" + self.REPO + "/"
        target = args[2] if writing else args[0]
        assert target.startswith(prefix)
        path = target[len(prefix):]
        if writing:
            assert not js
            self.writes[path] += 1
            if path in self.drop:
                raise subprocess.TimeoutExpired("gh", 5)
            fields = dict(arg.split("=", 1) for arg in args[4::2])
            self.write(path, fields, args[1])
            if path in self.lose:
                raise subprocess.TimeoutExpired("gh", 5)
            return ""
        assert js
        result = self.read(path)
        if isinstance(result, list):
            assert args[1:] == ("--paginate", "--slurp")
            return [copy.deepcopy(result)]
        return copy.deepcopy(result)

    def read(self, path):
        if path.startswith("issues?"):
            return self.tracking
        if path.startswith("issues/777/comments"):
            return self.comments
        if path.startswith("issues/"):
            return self.tasks[int(path.split("/")[1])]
        if path == "milestones/7":
            return {"title": "Testing"}
        if path.startswith("pulls?"):
            n = int(re.search(r"example:issue-(\d+)", path)[1])
            return [self.pulls[n]] if n in self.pulls else []
        if path.startswith("pulls/"):
            n = int(path.split("/")[1]) - 100
            row = self.pulls[n]
            row["head"]["sha"] = self.branch(n)
            return row
        if path.startswith("commits/"):
            assert "?filter=all" in path
            return dict(total_count=len(self.jobs), check_runs=self.jobs)
        raise AssertionError(path)

    def write(self, path, fields, method):
        if path == "issues":
            self.tracking.append(dict(number=777, user={"id": 123}, **fields))
        elif path == "issues/777/comments":
            url = f"https://github.com/{self.REPO}/issues/777#issuecomment-1"
            self.comments.append(dict(id=1, html_url=url, user={"id": 123}, **fields))
        elif path == "issues/10":
            assert method == "PATCH" and fields == {"state": "closed", "state_reason": "completed"}
            self.tasks[10].update(fields)
        elif path == "pulls":
            assert method == "POST" and "draft" not in fields
            n = int(fields["head"].split("-")[-1])
            assert n not in self.pulls
            repo = {"full_name": self.REPO}
            self.pulls[n] = dict(number=100+n, body=fields["body"], user={"id": 123},
                                 head=dict(ref=fields["head"], sha=self.branch(n), repo=repo),
                                 base=dict(ref=fields["base"], sha=self.controller.base(), repo=repo),
                                 state="open", draft=False, merged=False)
        elif path.endswith("/merge"):
            assert method == "PUT"
            row = self.pulls[int(path.split("/")[1])-100]
            head = row["head"]["sha"]
            assert fields == {"sha": head, "merge_method": "squash"} and not row["merged"]
            sha = self.git("commit-tree", head + "^{tree}", "-p", row["base"]["sha"], "-m", "squash")
            self.git("push", "origin", sha + ":refs/heads/main")
            row.update(merged=True, state="closed", merge_commit_sha=sha)
            if getattr(self, "auto_close", True):
                self.tasks[int(path.split("/")[1])-100].update(state="closed", state_reason="completed")
        else:
            raise AssertionError(path)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "empty"))
    return Fixture(tmp_path.resolve())


def test_changes_new_head_one_ready_pr_merge_and_recovery(repo):
    c = repo.controller
    base = c.base()
    c.prepare(10, base, base)
    c.prepare(10, base, base)
    assert c.checkpoint(10, base, base) == c.checkpoint(10, base, base)
    first = c.apply(10, base, base, {"app.txt": "new", "tests/file.txt": "test"})
    assert c.remote(10) is None
    c.push(10, base, first)
    c.push(10, base, first)
    repo.lose.update({"pulls", "pulls/110/merge"})
    initial = c.publish(10, base, first)
    assert initial["body"].startswith("Closes #10\n")
    assert c.checks(first) == "pending"
    with pytest.raises(ValueError):
        c.merge(10, base, first)
    repo.check_runs(first)
    assert c.checks(first) == "green"
    old = c.checkpoint(10, base, first)
    second = c.apply(10, base, first, {"app.txt": "revision"})
    c.push(10, base, second)
    assert c.publish(10, base, second) == dict(initial, head=second)
    assert c.checks(second) == "ambiguous"
    repo.check_runs(second)
    assert old != c.checkpoint(10, base, second)
    with pytest.raises(ValueError):
        c.merge(10, base, first)
    repo.pulls[10]["body"] += "\nCloses #11"
    with pytest.raises(ValueError):
        c.merge(10, base, second)
    repo.pulls[10]["body"] = initial["body"]
    repo.auto_close = False
    repo.lose.add("issues/10")
    merged = c.merge(10, base, second)
    assert repo.tasks[10]["state_reason"] == "completed"
    recovered = remote.Remote(repo, repo.pin, repo.scope, RUN)
    assert recovered.merge(10, base, second) == merged == c.base()
    assert repo.writes == {"pulls": 1, "pulls/110/merge": 1, "issues/10": 1}
    unknown = repo.work / "manual.txt"
    unknown.write_text("unchanged")
    with pytest.raises(ValueError):
        recovered.retire(10, second, merged)
    assert unknown.read_text() == "unchanged"
    unknown.unlink()
    recovered.retire(10, second, merged)
    recovered.retire(10, second, merged)
    assert not repo.work.exists()
    next_run = remote.Remote(repo, repo.pin, repo.scope, "b"*32)
    next_run.prepare(11, merged, merged)
    assert next_run.checkpoint(11, merged, merged)
    assert (repo.work / "app.txt").read_text() == "revision"


def test_reject_unverified_or_dirty_work(repo):
    c = repo.controller
    base = c.base()
    c.prepare(10, base, base)
    for path in ("../escape", ".git/config", "scripts/check_commit.py", "docs/prd/milestone-7.scope.json"):
        with pytest.raises(ValueError):
            c.apply(10, base, base, {"app.txt": "partial", path: "wrong"})
        assert (repo.work / "app.txt").read_text() == "before"
    with pytest.raises(ValueError):
        c.prepare(11, base, base)
    lock = repo.ROOT / ".git/worktrees/build/index.lock"
    lock.write_text("interrupt")
    with pytest.raises(ValueError):
        c.checkpoint(10, base, base)
    assert lock.read_text() == "interrupt"
    lock.unlink()
    (repo.work / "dirty").write_text("preserve")
    with pytest.raises(ValueError):
        c.prepare(10, base, base)
    with pytest.raises(ValueError):
        c.checkpoint(10, base, base)
    assert (repo.work / "dirty").read_text() == "preserve" and not repo.writes


def test_lost_write_without_visible_effect_holds_even_on_restart(repo):
    c, base = repo.controller, repo.scope
    c.prepare(10, base, base)
    head = c.apply(10, base, base, {"app.txt": "revision"})
    c.push(10, base, head)
    repo.drop.add("pulls")
    for _ in range(2):
        with pytest.raises(ValueError):
            remote.Remote(repo, repo.pin, repo.scope, RUN).publish(10, base, head)
    assert repo.writes["pulls"] == 1


def test_checks_and_summary(repo):
    c, head = repo.controller, repo.scope
    repo.check_runs(head)
    for job in repo.jobs[:]:
        repo.jobs.append(dict(job, id=22))
        assert c.checks(head) == "ambiguous"
        repo.jobs.pop()
        job["conclusion"] = "skipped"
        assert c.checks(head) == "red"
        job["conclusion"] = "success"
    repo.jobs[-1]["app"]["slug"] = "other"
    assert c.checks(head) == "ambiguous"
    events = [dict(run=RUN, version=1, id="f"*64, issue=10, attempt=2, reason="secret-canary",
                   role="review", provider="codex", outcome="merged")]
    repo.lose.update({"issues", "issues/777/comments"})
    url = c.summary(RUN, events)
    assert remote.Remote(repo, repo.pin, repo.scope, RUN).summary(RUN, events) == url
    assert repo.writes == {"issues": 1, "issues/777/comments": 1}
    assert "secret-canary" not in repo.comments[0]["body"]
    assert "merged" in repo.comments[0]["body"] and "review codex" in repo.comments[0]["body"]
    repo.comments[0]["user"]["id"] = 666
    with pytest.raises(ValueError):
        c.summary(RUN, events)


@pytest.mark.parametrize("body", ["", BODY.replace("fix", "Closes #12"), BODY.replace("failed", "passed"),
                                  BODY.replace("Green:", "Red:"), BODY + "\n@owner", BODY + "\n## Verification\n"])
def test_verification_cannot_be_fabricated(body):
    with pytest.raises(ValueError):
        remote._evidence(dict(body=body, labels=[]))
