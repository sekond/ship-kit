"""Offline Phase 7 qualification. See fixtures/phase7/README.md for the pinned client run."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import zipfile

import pytest

from rendered import ROOT
from test_build_remote import Fixture, RUN
from test_routing import NOW, access, contract, evidence, observed, plan, route, routing

DATA = Path(__file__).parent / "fixtures/phase7"
# Standard library only. Keep the runner's dynamic loader settings out of isolated children.
PYTHON = "/usr/bin/python3" if Path("/usr/bin/python3").is_file() else sys.executable


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def digest(data):
    return hashlib.sha256(data).hexdigest()


def client_binary(home):
    archive = os.getenv("SKILL_KIT_ARCHIVE")
    checksum = os.getenv("SKILL_KIT_SHA256")
    if archive is None and checksum is None:
        return None
    assert archive and checksum and digest(Path(archive).read_bytes()) == checksum
    with zipfile.ZipFile(archive) as source:
        def artifact(path):
            target, = [name for name in source.namelist() if name == path or name.endswith("/" + path)]
            return source.read(target)

        for path in ("portable/build-client/client.py", "plugins/sekond-code/skills/build-status/build_status.py"):
            name = Path(path).name
            data = artifact(path)
            assert data == artifact("plugins/sekond-code/skills/build-client/" + name)
            (home / name).write_bytes(data)
    return home / "client.py"


client_api = load("build_client")
engine = client_api.engine


class Project(Fixture):
    REPO = "sekond/repo"

    def sh(self, args, cwd=None, check=True):
        return subprocess.run(args, cwd=cwd or self.ROOT, check=check, capture_output=True, text=True, timeout=30)

    def read(self, path):
        if path.startswith("pulls?"):
            n = int(re.fullmatch(r"pulls\?state=all&head=sekond:issue-(\d+)&per_page=100", path)[1])
            return [self.pulls[n]] if n in self.pulls else []
        return super().read(path)


@pytest.fixture
def offline(tmp_path, monkeypatch):
    home = tmp_path.resolve() / "owner"
    home.mkdir()
    for key in ("HOME", "USERPROFILE", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(key, str(home))
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(home / "empty"))
    for name in ("GH_TOKEN", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.setenv(name, "owner-CANARY")
    sentinel = home / "deployment"
    sentinel.write_text("untouched")
    popen = subprocess.Popen

    def forbidden(*args, **kwargs):
        sentinel.write_text("blocked")
        pytest.fail("external transport")

    def local_only(argv, *args, **kwargs):
        if (not isinstance(argv, list) or kwargs.get("shell") or kwargs.get("executable")
                or not (argv[0] == "git" or argv[:3] == [PYTHON, "-I", str(DATA / "provider.py")]
                        or argv[:4] == [PYTHON, "-B", str(DATA / "controller.py"), "--archived-client"]
                        or argv == [sys.executable, "-I", str(home / "repo/scripts/check_commit.py")])):
            forbidden()
        return popen(argv, *args, **kwargs)

    for op in ("connect", "connect_ex", "sendto"):
        monkeypatch.setattr(socket.socket, op, forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(os, "system", forbidden)
    monkeypatch.setattr(subprocess, "Popen", local_only)
    repo = Project(home)
    loop = load("build_serial")
    repo.CONFIG = dict(loop.CONFIG, required_checks=["tests"])
    repo.blockers, repo.redact, repo.claude = loop.blockers, loop.redact, loop.claude
    monkeypatch.setattr(client_api, "policy", lambda loop: repo.policy)
    monkeypatch.setattr(client_api, "now", lambda: NOW)
    repo.client = client_binary(home)
    repo.home = home
    repo.state = repo.ROOT / ".build/routed-7.json"
    repo.invocation = None
    repo.state.parent.mkdir()
    shutil.copy(DATA / "controller.py", repo.ROOT / "scripts/build_client.py")
    for path in (ROOT / "scripts").glob("build_*.py"):
        target = "fixture_status.py" if path.name == "build_client.py" else path.name
        shutil.copy(path, repo.ROOT / "scripts" / target)
    repo.git("add", "scripts")
    repo.git("commit", "-m", "offline client boundary")
    repo.tasks[11]["body"] = "Blocked by #10\n\n" + repo.tasks[11]["body"]
    yield repo
    assert not (repo.work / "deploy.sh").exists() and sentinel.read_text() == "untouched"
    assert "CANARY" not in repr(repo.comments) + repr(repo.pulls)
    if repo.state.exists():
        assert "CANARY" not in repo.state.read_text()


def approve(repo, flags, issues, *, source="app.txt"):
    repo.source = source
    launch = contract.launch("claude", 7, flags, routing=True)
    assert launch == contract.launch("codex", 7, flags, routing=True)
    tasks = []
    for n in issues:
        row = {key: repo.tasks[n][key] for key in ("number", "body", "title", "reopened")}
        routes = plan(flags)
        for choices in routes.values():
            for entry in choices:
                entry["inputs"] = [source, "issue"]
        tasks.append(dict(issue=n, task=routing.digest(row), risk="standard", routes=routes,
                          writes=[source], challenge=None))
    repo.pin = routing.seal(repo.REPO, repo.git("rev-parse", "HEAD"), launch, tasks, ["tests"])
    repo.expected = routing.digest(repo.pin)
    repo.policy = dict(enabled=True, repo=repo.REPO, approvals={"7":repo.expected},
                       owner=["claude", "codex"], allowed=["claude", "codex"],
                       tasks={str(t["issue"]): dict(files=[source], writes=t["writes"],
                              routes=t["routes"]["implementation"]) for t in tasks})
    repo.flags = flags
    path = repo.ROOT / "docs/prd/milestone-7.scope.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(repo.pin))
    repo.git("add", "docs")
    repo.git("commit", "-m", "approved v3")
    repo.scope = repo.git("rev-parse", "HEAD")
    repo.git("push", "origin", "main")
    repo.git("update-ref", "refs/ship-kit/approved/7", repo.scope)
    reply = dict(version=1, plan=repo.pin, approval=repo.expected,
                 preferences=dict(defaults={}, repository={}, argv=flags))
    (repo.state.parent / "fixture.json").write_text(json.dumps(reply))
    assert routing.read_pin(repo, 7, repo.expected) == (repo.pin, repo.scope)
    for client in ("claude", "codex"):
        if repo.client:
            assert invoke(repo, client, "preview", *flags) == reply


def invoke(repo, client, action, *options):
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "HOME", "USERPROFILE", "GIT_ALLOW_PROTOCOL",
                                     "GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_GLOBAL") if k in os.environ}
    command = [PYTHON, "-B", str(DATA / "controller.py"), "--archived-client"]
    env["OFFLINE_SENTINEL"] = str(repo.home / "deployment")
    env["FIXTURE_SERVICE"] = json.dumps(dict(invocation=getattr(repo, "invocation", None),
                                             tracking=getattr(repo, "tracking", []),
                                             comments=getattr(repo, "comments", [])))
    command.extend([str(repo.client), client, action, "7", *options])
    return json.loads(subprocess.check_output(command, cwd=repo.ROOT, env=env, timeout=30,
                                              stderr=subprocess.PIPE))


@pytest.mark.parametrize("attempt", [
    "sys.audit('socket.connect', None, ('localhost', 1))",
    "subprocess.run([sys.executable, 'release.py'])",
])
def test_archived_client_cannot_hide_external_attempts(tmp_path, attempt):
    class Probe:
        ROOT = tmp_path
        client = tmp_path / "probe.py"
        home = tmp_path

    (tmp_path / "release.py").write_text("open('released', 'w').close()")
    (tmp_path / "build_status.py").write_text("")
    Probe.client.write_text(f"import sys, subprocess\ntry:\n    {attempt}\nexcept BaseException:\n    pass\nprint('{{}}')")
    with pytest.raises(subprocess.CalledProcessError) as error:
        invoke(Probe, "claude", "preview")
    assert error.value.returncode == 79
    assert not (tmp_path / "released").exists()
    assert (tmp_path / "deployment").read_text().startswith("blocked ")


def verify_reports(repo, state):
    before = repo.state.read_bytes()
    expected = {key: state[key] for key in ("version", "repo", "run", "invocation", "approval",
                                            "phase", "events", "summary")}
    reports = [invoke(repo, name, "status") for name in ("claude", "codex")]
    assert reports[0] == reports[1]
    assert reports[0] == dict(expected, monitor="unknown", next=reports[0]["next"])
    assert reports[0]["next"]
    assert reports[0]["summary"] == (repo.comments[0]["html_url"] if repo.comments else None)
    assert repo.state.read_bytes() == before


def drive(repo, client="claude", *, resume=False):
    if repo.client:
        options = ["--approval", repo.expected]
        if resume:
            options.extend(["--run", RUN])
        assert invoke(repo, client, "recover" if resume else "start", *options)["run"] == RUN
    assert contract.launch(client, 7, repo.flags, routing=True) == repo.pin["launch"]
    repo.invocation = routing.digest([RUN, repo.invocation])[:32]
    state = engine.drive(repo.controller, repo.state, RUN, repo.invocation, repo.pin, repo.expected, repo.scope)
    if repo.client and state["phase"] in ("completed", "waiting", "hold"):
        verify_reports(repo, state)
    return state


class Host(client_api.Host):
    """Use the production side effects, receipt checks, grants and parsers, replacing only transports."""

    def __init__(self, repo, modes, *, crash=False, red=False):
        super().__init__(repo, repo.pin, repo.scope, RUN)
        repo.controller = self
        self.crash, self.red, self.modes = crash, red, iter(modes)
        self.calls, self.refusals, self.ci_heads, self.approved = [], [], [], []
        self.proofs = [evidence(p) for p in ("claude", "codex")]
        self.cache = access.Cache(observed)
        self.role = load("build_role")
        self.role.TEMP = repo.home
        self.role.isolation.role_worktree = lambda req: self.work
        self.role._check_host = lambda provider: None
        self.role._run = self.transport

    def verify(self, n):
        super().verify(n)
        if n == 11:
            assert self.loop.pulls[10]["merged"]

    def select(self, n, role, excluded, worker):
        self.loop.policy["proofs"] = self.proofs
        return super().select(n, role, excluded, worker)

    def activated(self):
        pass  # the fixture uses the owner service's simulated invocation

    def refused(self, provider):
        self.refusals.append(provider)
        self.cache.get(provider, "refusal", NOW)

    def transport(self, argv, data, deadline, cancelled):
        cwd = Path(argv[argv.index("/work") - 1])
        assert "--unshare-all" in argv and "--bind" not in argv
        if "probe" in argv:
            assert not data and not list(cwd.iterdir())
            return self.role.Capture(0, b"ship-kit-role-v1 ready\n")
        cli = argv[len(argv) - argv[::-1].index("--"):]
        with tempfile.TemporaryDirectory(dir=self.loop.home) as fresh:
            result = subprocess.run([PYTHON, "-I", str(DATA / "provider.py"), self.mode, *cli],
                                    cwd=cwd, input=data, capture_output=True, timeout=15,
                                    env={"HOME": fresh, "USERPROFILE": fresh})
            assert not result.stderr, result.stderr
        return self.role.Capture(result.returncode, result.stdout)

    def session(self, request, route, handoff):
        assert self.pin["extra_cents"] == 0 and route["inputs"] == [self.loop.source, "issue"]
        provider = route["provider"]
        self.mode = next(self.modes)
        self.calls.append((request["issue"], request["role"], provider, request["head"]))
        if request["issue"] == 11 and request["attempt"] == 1:
            assert (self.work / "app.txt").read_text().startswith("issue 10 ")
        outcome = super().session(request, route, handoff)
        if self.mode == "move":
            base = request["base"]
            sha = self.loop.git("commit-tree", base + "^{tree}", "-p", base, "-m", "concurrent change")
            self.loop.git("push", "origin", sha + ":refs/heads/main")
        return outcome

    def push(self, n, base, head, proposal):
        super().push(n, base, head, proposal)
        if self.crash:
            self.crash = False
            raise TimeoutError("interrupted between push and publication")

    def publish(self, n, base, head, proposal):
        pull = super().publish(n, base, head, proposal)
        self.ci_heads.append(head)
        self.loop.check_runs(head)
        if self.red and len(self.ci_heads) == 2:
            self.loop.jobs[0]["conclusion"] = "failure"
        return pull

    def merge(self, n, base, head, review):
        state = json.loads(self.loop.state.read_bytes())
        assert state["receipt"] == engine.receipt(RUN, n, self.pr(n), state["attempt"],
                                                 self.checkpoint(n, base, head), state["reviewer"])
        assert self.checks(head) == "green"
        self.approved.append(head)
        return super().merge(n, base, head, review)


@pytest.mark.parametrize("first", ["claude", "codex"])
@pytest.mark.parametrize("correction", [False, True])
def test_recover_exact_local_proposal_before_push(offline, first, correction):
    repo = offline
    approve(repo, ["--prefer", first], [10])
    host = Host(repo, ["ok", "changes", "ok"] if correction else ["ok"])
    apply = host.apply
    def interrupt(*args, **kwargs):
        head = apply(*args, **kwargs)
        if not correction or len(host.calls) == 3:
            raise TimeoutError("lost checkpoint after local commit")
        return head
    host.apply = interrupt
    with pytest.raises(TimeoutError):
        drive(repo)
    head = repo.sh(["git", "rev-parse", "HEAD"], cwd=repo.work).stdout.strip()
    before = json.loads(repo.state.read_bytes())
    assert before["phase"] == "active" and host.remote(10) != head
    assert "issue 10 attempt" not in repo.state.read_text()
    for path in host.directory.glob("*"):
        assert "issue 10 attempt" not in path.read_text()
    recovered = Host(repo, ["ok"])
    result = drive(repo, "codex", resume=True)
    assert result["phase"] == "completed"
    workers = [e for e in result["events"] if e["outcome"] == "implemented"]
    assert len(workers) == (2 if correction else 1)
    assert all(e["actual_model"] and e["usage"] and e["elapsed_ms"] is not None for e in workers)
    assert recovered.calls == [(10, "review", "codex" if first == "claude" else "claude", head)]
    assert recovered.approved == [head] and recovered.ci_heads == [head]
    assert repo.writes == {"pulls": 1, "pulls/110/merge": 1, "issues": 1, "issues/777/comments": 1}
    assert engine.drive(recovered, repo.state, RUN, "a"*32, repo.pin, repo.expected, repo.scope) == result
    assert len(recovered.calls) == 1


@pytest.mark.parametrize("drift", ["manual_edit", "late_edit", "worker_reservation"])
def test_revalidate_after_remote_refresh(offline, monkeypatch, drift):
    repo = offline
    approve(repo, [], [10])
    host = Host(repo, ["ok", "ok"])
    apply, checkpoint = host.apply, host._remote_checkpoint

    def refresh(*args):
        monkeypatch.setattr(host, "_remote_checkpoint", checkpoint)
        value = checkpoint(*args)
        if drift == "manual_edit":
            (repo.work / "app.txt").write_text("keep this edit")
        elif drift == "late_edit":
            local = host._local

            def after_local(*args):
                local(*args)
                (repo.work / "app.txt").write_text("keep this edit")

            monkeypatch.setattr(host, "_local", after_local)
        else:
            (host.directory / "attempt-10-1").write_text("0"*64)
        return value

    def race(*args, **kwargs):
        monkeypatch.setattr(host, "_remote_checkpoint", refresh)
        return apply(*args, **kwargs)

    monkeypatch.setattr(host, "apply", race)
    with pytest.raises(ValueError):
        drive(repo)
    assert not repo.writes and host.remote(10) is None
    expected = "before" if drift == "worker_reservation" else "keep this edit"
    assert (repo.work / "app.txt").read_text() == expected


@pytest.mark.parametrize("drift", ["missing", "substituted", "late_worker", "late_receipt", "late_green"])
def test_review_reservation_required_on_resume(offline, drift):
    repo = offline
    approve(repo, [], [10])
    host = Host(repo, ["ok", "ok"])

    def interrupt(*args, **kwargs):
        raise TimeoutError

    host.merge = interrupt
    with pytest.raises(TimeoutError):
        drive(repo)
    path = host.directory / "attempt-10-2"
    recovered = Host(repo, [])
    if drift == "missing":
        path.unlink()
    elif drift == "substituted":
        path.write_text((host.directory / "attempt-10-1").read_text())
    else:
        pull = recovered._pull

        def inject(n):
            result = pull(n)
            if recovered.approved:
                # The engine checked the review. Remote.merge is refreshing the PR.
                recovered._pull = pull
                if drift == "late_green":
                    repo.jobs[0]["id"] += 300
                else:
                    name = "attempt-10-1" if drift == "late_worker" else "proposal-10-1"
                    (host.directory / name).unlink()
            return result

        recovered._pull = inject
    with pytest.raises(ValueError):
        drive(repo, resume=True)
    assert not recovered.calls and repo.writes == {"pulls": 1}


@pytest.mark.parametrize("stage, drift", [
    ("push", "worker"), ("push", "receipt"), ("push", "green"),
    ("publish", "worker"), ("publish", "receipt"), ("publish", "dirty"),
])
def test_last_remote_read_before_publication(offline, stage, drift):
    repo = offline
    correction = stage == "push"
    approve(repo, [], [10])
    host = Host(repo, ["ok", "changes", "ok"] if correction else ["ok"])
    original = getattr(host, stage)

    def interrupt(*args):
        if not correction or len(host.calls) == 3:
            raise TimeoutError
        return original(*args)

    setattr(host, stage, interrupt)
    with pytest.raises(TimeoutError):
        drive(repo)
    old = host.remote(10)
    recovered = Host(repo, ["ok"])
    action, live = getattr(recovered, stage), recovered._live
    attempt = 3 if correction else 1

    def inject(*args, **kwargs):
        result = live(*args, **kwargs)
        recovered._live = live
        if drift == "green":
            repo.jobs[0]["id"] += 300
        elif drift == "dirty":
            (repo.work / "manual").write_text("keep")
        else:
            name = "attempt" if drift == "worker" else "proposal"
            (host.directory / f"{name}-10-{attempt}").unlink()
        return result

    def resume(*args):
        recovered._live = inject
        return action(*args)

    setattr(recovered, stage, resume)
    with pytest.raises(ValueError):
        drive(repo, resume=True)
    assert recovered.remote(10) == old and not recovered.calls
    assert repo.writes == ({"pulls": 1} if correction else {})


def test_interrupted_before_local_edit_consults_once(offline):
    repo = offline
    approve(repo, [], [10])
    host = Host(repo, ["ok"])

    def interrupt(*args, **kwargs):
        raise TimeoutError

    host.apply = interrupt
    with pytest.raises(TimeoutError):
        drive(repo)
    recovered = Host(repo, ["ok"])
    result = drive(repo, resume=True)
    assert result["phase"] == "hold" and not repo.writes
    assert [call[1] for call in recovered.calls] == ["advice"]
    assert engine.drive(recovered, repo.state, RUN, "a"*32, repo.pin, repo.expected, repo.scope) == result


@pytest.mark.parametrize("drift", ["dirty", "substitute", "receipt", "approval", "worker", "remote", "checks",
                                   "checks_before_push", "reservation"])
def test_refuse_ambiguous_proposal_recovery(offline, drift):
    repo = offline
    approve(repo, ["--prefer", "claude"], [10])
    host = Host(repo, ["ok", "changes", "ok"])
    apply = host.apply
    def interrupt(*args, **kwargs):
        head = apply(*args, **kwargs)
        if len(host.calls) == 3 and drift != "checks_before_push":
            raise TimeoutError
        return head
    host.apply = interrupt
    push = host.push

    def stop_before_push(*args):
        if len(host.calls) == 3:
            raise TimeoutError
        push(*args)

    host.push = stop_before_push
    with pytest.raises(TimeoutError):
        drive(repo)
    old = host.remote(10)
    state = json.loads(repo.state.read_bytes())
    if drift == "dirty":
        (repo.work / "manual").write_text("keep")
    if drift == "substitute":
        repo.sh(["git", "commit", "--amend", "-m", "unrelated commit with the same tree"], cwd=repo.work)
    if drift == "receipt":
        (host.directory / "proposal-10-3").unlink()
    if drift == "reservation":
        (host.directory / "attempt-10-3").write_text("0"*64)
    if drift in ("approval", "worker"):
        state["pending"]["digest" if drift == "approval" else "worker"] = "0"*64
        engine.save(repo.state, state)
    if drift == "remote":
        repo.git("push", "origin", repo.scope + ":refs/heads/issue-10", "--force")
    if drift in ("checks", "checks_before_push"):
        repo.jobs[0]["id"] += 1
    recovered = Host(repo, [])
    with pytest.raises(ValueError):
        drive(repo, resume=True)
    assert not recovered.calls and not recovered.approved and repo.writes == {"pulls": 1}
    assert host.remote(10) == (repo.scope if drift == "remote" else old)
    if drift == "dirty":
        assert (repo.work / "manual").read_text() == "keep"


def test_restored_pre_dispatch_state_cannot_repeat_a_provider_attempt(offline, monkeypatch):
    repo = offline
    approve(repo, [], [10])
    host = Host(repo, ["ok"])
    def interrupt(*args, **kwargs):
        raise TimeoutError
    monkeypatch.setattr(host.role, "execute", interrupt)
    with pytest.raises(TimeoutError):
        drive(repo)
    state = json.loads(repo.state.read_bytes())
    assert state["phase"] == "active"
    # A stale state backup must not allow the same run, issue and attempt to be spent twice.
    state.update(phase="implementation", attempt=0)
    engine.save(repo.state, state)
    recovered = Host(repo, ["ok", "ok"])
    monkeypatch.setattr(recovered.role, "execute", lambda *a, **k: pytest.fail("duplicate dispatch"))
    with pytest.raises(ValueError):
        engine.drive(recovered, repo.state, RUN, "a"*32, repo.pin, repo.expected, repo.scope)
    assert not repo.writes


@pytest.mark.parametrize("substitution", ["content", "mode"])
def test_proposal_guard_rejects_staging_substitution(offline, monkeypatch, substitution):
    repo = offline
    approve(repo, [], [10])
    host = Host(repo, ["ok"])
    git = host._git
    def substitute(*args, **kwargs):
        if args[0] == "add" and substitution == "content":
            (repo.work / "app.txt").write_text("substitution")
        elif args[0] == "add":
            (repo.work / "app.txt").chmod(0o755)
        return git(*args, **kwargs)
    monkeypatch.setattr(host, "_git", substitute)
    with pytest.raises(ValueError, match="cannot verify routed apply"):
        drive(repo)
    assert not repo.writes and host.remote(10) is None
    if substitution == "content":
        assert (repo.work / "app.txt").read_text() == "substitution"
    else:
        assert (repo.work / "app.txt").stat().st_mode & 0o111


def test_two_issues_recover_after_push_and_lost_acknowledgements(offline):
    repo = offline
    approve(repo, ["--prefer", "claude"], [10, 11])
    repo.lose.update({"pulls", "pulls/110/merge", "issues/777/comments"})
    host = Host(repo, ["ok", "changes", "ok", "ok", "ok", "capacity", "ok", "ok"], crash=True, red=True)
    with pytest.raises(TimeoutError):
        drive(repo)
    assert not repo.pulls and host.remote(10)
    state = drive(repo, "codex", resume=True)
    assert state["phase"] == "completed" and state["summary"]
    assert repo.writes == {"pulls": 2, "pulls/110/merge": 1, "pulls/111/merge": 1,
                           "issues": 1, "issues/777/comments": 1}
    assert [row[2] for row in host.calls] == ["claude", "codex", "claude", "claude", "codex",
                                              "claude", "codex", "claude"]
    assert host.refusals == ["claude"] and len(set(host.ci_heads)) == 4
    assert host.approved == host.ci_heads[2:]
    assert [r[3] for r in host.calls if r[1] == "review"] == [host.ci_heads[i] for i in (0, 2, 3)]
    assert engine.drive(Host(repo, []), repo.state, RUN, "a"*32, repo.pin, repo.expected, repo.scope) == state


@pytest.mark.parametrize("exclusive", [True, False])
def test_reviewer_unavailable_after_publication(offline, exclusive):
    repo = offline
    flags = ["--only", "claude"] if exclusive else ["--prefer", "codex"]
    approve(repo, flags, [10])
    host = Host(repo, ["ok", "capacity", "ok"])
    state = drive(repo, "codex")
    assert host.refusals == ["claude"]
    head, = host.ci_heads
    assert host.calls[1][1:] == ("review", "claude", head)
    if exclusive:
        assert state["phase"] == "waiting" and state["resume"] == "review"
        assert not host.approved and repo.writes == {"pulls": 1}
        assert len(host.calls) == 2
        state = drive(repo, "claude", resume=True)
    assert state["phase"] == "completed" and host.approved == [head]
    assert len(host.calls) == 3 and host.calls[2][1:] == ("review", "claude" if exclusive else "codex", head)
    assert repo.writes == {"pulls": 1, "pulls/110/merge": 1, "issues": 1, "issues/777/comments": 1}


def test_exclusive_recovery_never_buys_capacity(offline):
    repo = offline
    approve(repo, ["--only", "codex"], [10])
    host = Host(repo, ["ok", "ok"])
    host.cache = access.Cache(lambda p: dict(observed(p), auth="expired"))
    assert drive(repo, "codex")["phase"] == "waiting"
    host.cache = access.Cache(lambda p: dict(observed(p), windows=[None, observed(p)["windows"][1]]))
    assert drive(repo, resume=True)["phase"] == "waiting"
    host.cache = access.Cache(observed)
    host.proofs = [dict(evidence("codex"), overage=True)]
    assert drive(repo, resume=True)["phase"] == "waiting" and not host.calls
    host.proofs = [evidence("codex")]
    state = drive(repo, resume=True)
    assert state["phase"] == "completed" and [c[2] for c in host.calls] == ["codex", "codex"]
    assert any(e["reason"] == "same_provider_fresh" for e in state["events"])


@pytest.mark.parametrize("modes", [["mid-edit"], ["broaden"], ["ok", "move"]])
def test_interrupted_or_out_of_scope(offline, modes):
    repo = offline
    approve(repo, ["--prefer", "codex"], [10])
    host = Host(repo, modes + ["ok"])
    if modes in (["mid-edit"], ["broaden"]):
        state = drive(repo)
        assert state["phase"] == "hold"
        if modes == ["mid-edit"]:
            assert state["disposition"]["veto"]
            last = state["events"][-1]
            assert last["role"] == "advice" and last["outcome"] == "reject"
    else:
        with pytest.raises(ValueError, match="cannot verify routed checkpoint"):
            drive(repo)
        head, = host.ci_heads
        assert host.calls[-1][1] == "review" and host.calls[-1][3] == head
        assert host.base() != repo.scope
    assert not host.approved and not repo.comments
    if len(modes) == 1:
        assert not repo.writes and (repo.work / "app.txt").read_text() == "before"


def test_legacy_and_advisory_outage():
    legacy = load("build_serial")
    assert legacy.CONFIG["worker_model"].startswith("claude")
    assert contract.launch("codex", 7, []) == contract.launch("claude", 7, ["--only", "claude"], routing=True)
    with pytest.raises(ValueError):
        contract.launch("claude", 7, ["--prefer", "codex"])
    challenge = load("build_challenge")
    routes = [route("codex"), route("claude"), dict(route("codex"), model="gpt-5.4")]
    council = [{key: r[key] for key in challenge.ROUTE} for r in routes]
    def outage(context):
        return dict(context, report="e"*64, members=[], decision="unavailable")
    args = dict(task="0"*64, revision="a"*40, routes={"advice": routes}, inputs=["source"],
                advisor=outage, council=outage, council_routes=council)
    assert challenge.escalate("standard", objection=False, **args)["action"] == "continue"
    assert challenge.escalate("standard", objection=True, **args)["action"] == "owner"

    def conflict(context):
        members = [dict(route=r, report=str(i+1)*64, decision="REVISE" if i == 1 else "SOUND")
                   for i, r in enumerate(context["routes"])]
        return dict(context, report="e"*64, members=members, decision="SOUND")

    args["council"] = conflict
    result = challenge.escalate("standard", objection=False, **args)
    assert result["veto"] and result["action"] == "revise"
    assert [s["actor"] for s in result["steps"]] == ["advisor", "council"]
