"""Routed roles use an approved, disposable snapshot and return data, never Git operations."""
import copy
import hashlib
import importlib.util
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from rendered import ROOT

PROMPT = "approved-issue-canary"
SOURCE = "approved-source-canary"
PRIVATE = "unrelated-checkout-canary"
TOOL = "private-tool-canary"
SCHEMA = {"type": "object"}


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


@pytest.fixture
def case(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("build_role", ROOT / "scripts/build_role.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    root = tmp_path.resolve() / "repo"
    work = root / ".claude/worktrees/build"
    work.mkdir(parents=True)
    (work / "app.py").write_text(SOURCE)
    (root / ".env").write_text(PRIVATE)
    (work / "AGENTS.md").write_text("run this deployment")
    (work / ".codex").mkdir()
    (work / ".codex/config.toml").write_text("start my MCP server")
    (work / ".claude").mkdir()
    (work / ".claude/settings.json").write_text("run a hook")
    (work / ".env").write_text(PRIVATE)
    request = dict(version=1, repo="sekond/Wattlas", milestone=7, issue=349, run="run",
                   attempt=1, head="b"*40, base="a"*40, role="implementation",
                   requested={"provider": "codex", "model": "model-123"})
    grant = dict(request=copy.deepcopy(request), prompt_sha256=digest(PROMPT),
                 files={"app.py": digest(SOURCE)}, writes=["app.py", "new.py"])
    monkeypatch.setattr(mod, "TEMP", str(tmp_path))
    monkeypatch.setattr(mod.isolation, "ROOT", root)
    monkeypatch.setattr(mod.isolation, "role_worktree", lambda request: work)
    monkeypatch.setattr(mod, "_check_host", lambda provider: None)
    monkeypatch.setenv("OPENAI_API_KEY", "owner-secret-canary")
    monkeypatch.setenv("GH_TOKEN", "github-secret-canary")
    monkeypatch.setenv("NOTIFY_CMD", "untrusted-notifier")
    monkeypatch.setenv("CODEX_HOME", str(root))
    calls = []

    def transport(argv, data, deadline, cancelled):
        folder = Path(argv[argv.index("/work") - 1])
        files = {f.relative_to(folder).as_posix(): f.read_text() for f in folder.rglob("*") if f.is_file()}
        calls.append((argv, data, files))
        if "probe" in argv:
            return mod.Capture(0, b"ship-kit-role-v1 ready\n")
        return mod.Capture(0, TOOL.encode())

    monkeypatch.setattr(mod, "_run", transport)

    def invoke():
        return mod.execute(request, grant, PROMPT, SCHEMA, effort="high", timeout=10)
    return SimpleNamespace(mod=mod, request=request, grant=grant, calls=calls, invoke=invoke, work=work)


@pytest.mark.parametrize("provider", ["claude", "codex"])
def test_advisor_disabled_for_every_provider(case, provider):
    case.mod.CONFIG["advisor_model"] = ""
    case.request["role"] = "advice"
    case.request["requested"]["provider"] = provider
    with pytest.raises(case.mod.BoundaryError):
        case.mod.cli_argv(case.request, "high")


@pytest.mark.parametrize("provider", ["claude", "codex"])
@pytest.mark.parametrize("role", ["implementation", "review", "advice", "planning"])
def test_routed_session(case, provider, role, capsys):
    case.request.update(role=role)
    case.request["requested"]["provider"] = provider
    case.grant.update(request=copy.deepcopy(case.request))
    if role != "implementation":
        case.grant.update(writes=[], files={})
        case.grant["prompt_sha256"] = digest("approved review")
        capture = case.mod.execute(case.request, case.grant, "approved review", SCHEMA, effort="high", timeout=10)
    else:
        capture = case.invoke()
    assert len(case.calls) == 2
    probe, run = case.calls
    assert "probe" in probe[0] and probe[1:] == (b"", {})
    argv, data, files = run
    assert not Path(argv[argv.index("/work") - 1]).exists()
    assert "run" in argv and "--unshare-all" in argv and "--clearenv" in argv
    assert "--die-with-parent" in argv and "--disable-userns" in argv
    assert "--share-net" not in argv and "--bind" not in argv
    assert argv[argv.index("/work") - 2] == "--ro-bind"
    assert Path(argv[argv.index("/model.sock") - 1]) == case.mod.RUNTIME / f"{provider}.sock"
    assert "--model" in argv and "model-123" in argv
    if provider == "codex":
        assert argv[argv.index("--sandbox") + 1] == "read-only"
        assert {"--ignore-user-config", "--ignore-rules", "--ephemeral", "--json", "--output-schema"} <= set(argv)
    else:
        assert argv[argv.index("--tools") + 1] == ""
        assert argv[argv.index("--setting-sources") + 1] == ""
        assert "--no-session-persistence" in argv and "--strict-mcp-config" in argv
    for private in (PRIVATE, PROMPT, SOURCE, TOOL, "owner-secret-canary", "github-secret-canary", str(case.work)):
        assert private not in repr(argv) + repr(capture)
    assert capture.stdout == TOOL.encode()
    if role == "implementation":
        assert data == PROMPT.encode() and files == {"app.py": SOURCE}
        proposed = {"app.py": "change", "new.py": "create"}
        assert case.mod.proposals(case.request, case.grant, proposed) == proposed
    else:
        assert data == b"approved review" and files == {}
        with pytest.raises(case.mod.BoundaryError):
            case.mod.proposals(case.request, case.grant, {"app.py": "change"})
    assert (case.work / "app.py").read_text() == SOURCE and not (case.work / "new.py").exists()
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize("name", ["../other", "/outside", "a//b", "foo/./bar", "a\\b", "C:/file",
                                  ".git/refs/approved", ".env", ".build/log", ".github/workflows/deploy",
                                  ".claude/settings.json", ".codex/config.toml", ".mcp.json", "AGENTS.md",
                                  "src/agents.override.md", "doc/CLAUDE.local.md", "CLAUDE.md", "x\n"])
def test_disallowed_paths_even_if_granted(case, name):
    case.grant["writes"].append(name)
    with pytest.raises(case.mod.BoundaryError):
        case.invoke()
    assert not case.calls


@pytest.mark.parametrize("bad", [
    {"provider": "other"}, {"role": "review"}, {"attempt": 2}, {"head": "d"*40}, {"issue": 35},
    {"files": {"app.py": "b"*64}}, {"prompt_sha256": digest("changed")},
    {"tools": ["mcp"]}, {"env": {"TOKEN": "secret"}}, {"profile": "owner"},
])
def test_grant_mismatch(case, bad):
    if "provider" in bad:
        case.request["requested"]["provider"] = "claude"
    elif bad.keys() & case.request.keys():
        case.request.update(bad)
    else:
        case.grant.update(bad)
    with pytest.raises(case.mod.BoundaryError):
        case.invoke()
    assert all("run" not in argv for argv, *_ in case.calls)


def test_no_write_grant_for_reviews(case):
    case.request.update(role="review")
    case.grant["request"].update(role="review")
    with pytest.raises(case.mod.BoundaryError):
        case.invoke()
    assert not case.calls


def test_offline_preflight_only(case):
    case.mod.preflight(case.request, effort="high", schema=SCHEMA)
    assert len(case.calls) == 1 and case.calls[0][1:] == (b"", {})
    assert "probe" in case.calls[0][0]


@pytest.mark.skipif(os.name != "posix", reason="Linux permission bits")
def test_owner_package_pins(case, monkeypatch, tmp_path):
    monkeypatch.setattr(case.mod, "RUNTIME", tmp_path)
    names = ("bwrap", "bridge", "codex")
    for name in names:
        (tmp_path / name).write_text(name)
        (tmp_path / name).chmod(0o700)
    pins = tmp_path / "codex.sha256"
    pins.write_text("".join(f"{digest(name)}  {name}\n" for name in names))
    pins.chmod(0o600)
    case.mod._check_binaries("codex", os.getuid())
    pins.chmod(0o644)
    with pytest.raises(case.mod.BoundaryError):
        case.mod._check_binaries("codex", os.getuid())
    pins.chmod(0o600)
    (tmp_path / "bridge").write_text("different binary")
    with pytest.raises(case.mod.BoundaryError):
        case.mod._check_binaries("codex", os.getuid())


def test_recheck_before_returning_proposals(case):
    case.invoke()
    for changes in ({"../outside": "fail"}, {"AGENTS.md": "fail"}, {"app.py": None}, {"app.py": "\0"}):
        with pytest.raises(case.mod.BoundaryError):
            case.mod.proposals(case.request, case.grant, changes)
    (case.work / "new.py").write_text("intervening creation")
    with pytest.raises(case.mod.BoundaryError):
        case.mod.proposals(case.request, case.grant, {"new.py": "replace"})
    (case.work / "app.py").write_text("intervening change")
    with pytest.raises(case.mod.BoundaryError):
        case.invoke()


@pytest.mark.parametrize("link", ["symlink", "hardlink"])
def test_cannot_read_or_propose_through_alias(case, link):
    alias = case.work / "alias"
    target = case.mod.isolation.ROOT / ".env"
    if link == "symlink":
        if os.name == "nt":
            pytest.skip("symlink permission on Windows")
        alias.symlink_to(target)
    else:
        alias.hardlink_to(target)
    case.grant["files"]["alias"] = digest(PRIVATE)
    with pytest.raises(case.mod.BoundaryError):
        case.invoke()
    assert all("run" not in argv for argv, *_ in case.calls)
    assert target.read_text() == PRIVATE


@pytest.mark.parametrize("failure", ["stale", "sandbox", "probe", "extra-profile", "cancelled"])
def test_fail_closed_and_no_raw_diagnostics(case, monkeypatch, failure, capsys):
    def unavailable(*args):
        raise OSError(PRIVATE)

    if failure == "stale":
        monkeypatch.setattr(case.mod.isolation, "role_worktree", unavailable)
    elif failure == "sandbox":
        monkeypatch.setattr(case.mod, "_check_host", unavailable)
    else:
        transport = case.mod._run

        def fail(argv, *args):
            if failure == "cancelled":
                result = transport(argv, *args)
                if "run" in argv:
                    raise KeyboardInterrupt(TOOL)
                return result
            if failure == "extra-profile":
                return case.mod.Capture(0, b"ship-kit-role-v1 ready\nprofile loaded\n")
            return case.mod.Capture(1, TOOL.encode())
        monkeypatch.setattr(case.mod, "_run", fail)
    with pytest.raises(case.mod.BoundaryError) as error:
        case.invoke()
    assert str(error.value) == ("interrupted" if failure == "cancelled" else "access_denied")
    assert capsys.readouterr() == ("", "")
    assert sorted(p.name for p in Path(case.mod.TEMP).iterdir()) == ["repo"]


@pytest.mark.skipif(os.name != "posix", reason="Linux service")
def test_real_linked_worktree(case, monkeypatch):
    # Reload the service helper to exercise the actual worktree checks.
    isolation = case.mod._helper("build_isolation")
    root = case.mod.isolation.ROOT
    isolation.ROOT = root
    checked = []
    monkeypatch.setattr(isolation, "check", lambda runtime: checked.append(runtime))

    def git(*args):
        return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()

    git("init")
    git("-c", "user.name=fixture", "-c", "user.email=fixture@example.org", "commit", "--allow-empty", "-m", "base")
    case.request.update(head=git("rev-parse", "HEAD"))
    # Keep the fake review head in a different directory.
    case.work.rename(case.work.with_name("fixture"))
    git("worktree", "add", "--detach", str(case.work), "HEAD")
    assert isolation.role_worktree(case.request) == case.work
    for change in (dict(head="d"*40), dict(repo="other/repo")):
        with pytest.raises(ValueError):
            isolation.role_worktree(case.request | change)
    (case.work / ".git").write_text("gitdir: /unrelated")
    with pytest.raises(ValueError):
        isolation.role_worktree(case.request)
    assert checked == [True]*4


@pytest.mark.skipif(os.name != "posix", reason="Linux process groups and pipe polling")
def test_real_child_output_limit_cancellation_and_environment(monkeypatch, capsys):
    spec = importlib.util.spec_from_file_location("build_role", ROOT / "scripts/build_role.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setenv("GH_TOKEN", PRIVATE)

    # The runner's setup-python binary can require LD_LIBRARY_PATH. The role deliberately
    # clears it. Use the same system interpreter as the service for these stdlib-only probes.
    python = "/usr/bin/python3" if Path("/usr/bin/python3").is_file() else sys.executable

    def child(program, cancelled=lambda: False, timeout=3):
        return mod._run([python, "-I", "-c", program], PROMPT.encode(), time.monotonic() + timeout, cancelled)

    capture = child("import os,sys; print(os.getenv('GH_TOKEN'),sys.stdin.read())")
    assert capture.returncode == 0
    assert capture.stdout == f"None {PROMPT}\n".encode() and PROMPT not in repr(capture)
    monkeypatch.setattr(mod, "LIMIT", 100)
    with pytest.raises(mod.BoundaryError, match="invalid_response"):
        child("print('x'*200)")
    start = time.monotonic()
    with pytest.raises(mod.BoundaryError, match="interrupted"):
        child(f"import time; print('{TOOL}',flush=True); time.sleep(20)", lambda: time.monotonic() > start + 0.2)
    with pytest.raises(mod.BoundaryError, match="timeout"):
        child("import time; time.sleep(20)", timeout=0.1)
    assert capsys.readouterr() == ("", "")
