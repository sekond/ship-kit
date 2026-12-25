"""Probe every serial-loop subprocess boundary with harmless values, including interrupted runs."""
import importlib.util
import json
import os
import sys
from unittest.mock import Mock

import pytest

from rendered import ROOT


@pytest.fixture
def loop(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("loop", ROOT / "scripts/build_serial.py")
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "fcntl", Mock())
    monkeypatch.delenv("NOTIFY_CMD", raising=False)
    spec.loader.exec_module(mod)
    mod.ROOT = mod.WT = tmp_path
    mod.LOG_DIR = tmp_path / "logs"
    mod.LOG_DIR.mkdir()
    monkeypatch.setenv("PARENT_ONLY", "not-for-children")
    monkeypatch.setenv("GH_TOKEN", "ambient-canary")
    monkeypatch.setenv("ISSUE_INPUT", 'issued-"canary')
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".env").write_text("EXTRA_INPUT=file-canary\n")
    mod.issue_env = mod.needs_env({"body": "Needs: env:ISSUE_INPUT"})
    mod.handed.update(mod.issue_env.values())
    mod.kill_group = Mock()
    # These tests replace every subprocess and look at what a Claude Code session is given: who runs a
    # role (a git call, and by default Codex for a review) is tests/test_build_provider.py's.
    monkeypatch.setattr(mod.sessions, "provider_of", lambda loop, kind, n: "claude")
    return mod


@pytest.mark.parametrize("role", ["worker", "reviewer", "advisor", "command", "notify", "git", "gh"])
def test_only_worker_and_checks_receive_the_selected_input(loop, monkeypatch, role):
    spawn = Mock()
    spawn.return_value.wait.return_value = 0
    spawn.return_value.returncode = 0
    monkeypatch.setattr(loop.subprocess, "Popen", spawn)
    monkeypatch.setattr(loop.subprocess, "run", spawn)
    if role == "command":
        loop.run_cmd("verify")
    elif role == "notify":
        loop.NOTIFY_CMD = "notice"
        loop.notify("test", "link")
    elif role in ("git", "gh"):
        loop.sh([role, "version"])
    else:
        loop.one_session(role, 1, "prompt")
    env = spawn.call_args.kwargs["env"]
    session = role in ("worker", "reviewer", "advisor")     # its gh and git come first: the loop's GitHub filter
    assert env["PATH"] == (f"{loop.SHIM}{os.pathsep}" if session else "") + os.environ["PATH"]
    assert env["HOME"] == str(loop.ROOT) and ("SHIP_KIT_BROKER" in env) == session
    if role != "notify":                                     # everything but the owner's notice hook is confined
        argv = spawn.call_args.args[0]
        assert (argv[1].endswith("build_boundary.py") and argv[3] == "--") == (role not in ("git", "gh"))
    assert not {"PARENT_ONLY", "GH_TOKEN", "EXTRA_INPUT", "NOTIFY_CMD"} & env.keys()
    assert env.get("ISSUE_INPUT") == ('issued-"canary' if role in ("worker", "command") else None)


@pytest.mark.parametrize("role", ["worker", "command", "notify"])
@pytest.mark.parametrize("ending", ["success", "failure", "interrupt"])
def test_no_raw_output_in_named_logs_or_notices(loop, monkeypatch, capsys, role, ending):
    value = 'issued-"canary'
    emitted = f"{value} file-canary ambient-canary"
    proc = Mock()

    def spawn(*args, stdout, **kwargs):
        os.write(stdout.fileno(), (json.dumps({"raw": emitted}) + "\n" + emitted + "\n").encode())
        assert all("canary" not in p.read_text() for p in loop.LOG_DIR.glob("*.log"))
        if ending == "interrupt":
            proc.wait.side_effect = loop.Stopped(15)
        else:
            proc.wait.return_value = int(ending == "failure")
        return proc

    monkeypatch.setattr(loop.subprocess, "Popen", spawn)
    monkeypatch.setattr(loop.sessions, "ready", Mock())      # the scratch folders: not what this test looks at
    loop.NOTIFY_CMD = "notice"

    def run():
        if role == "command":
            return loop.run_cmd("check")
        if role == "notify":
            return loop.notify(emitted, f"link/{value}", milestone=value)
        return loop.one_session("worker", 1, "prompt")

    if ending == "interrupt":
        with pytest.raises(loop.Stopped):
            run()
    else:
        assert "canary" not in str(run())
    loop.kill_group.assert_called_once_with(proc)
    if role == "notify":
        assert "canary" not in proc.stdin.write.call_args.args[0].decode()
    assert "canary" not in capsys.readouterr().out
    logs = [p.read_text() for p in loop.LOG_DIR.glob("*.log")]
    assert all("canary" not in text for text in logs)
    if ending != "interrupt":
        assert len(logs) == 1 and "[redacted]" in logs[0]


def test_notification_tail_cannot_start_inside_a_secret(loop, monkeypatch):
    # Unicode and many repeated inputs shrink when decoded and masked. A byte overlap
    # followed by taking the final 4096 characters could still expose a partial value.
    loop.NOTIFY_CMD = "notice"
    loop.handed.add("q" * 100 + "sensitive-tail")

    def spawn(*args, stdout, **kwargs):
        os.write(stdout.fileno(), (("q" * 100 + "sensitive-tail") * 60 + "END").encode())
        proc = Mock()
        proc.wait.return_value = 0
        return proc

    monkeypatch.setattr(loop.subprocess, "Popen", spawn)
    loop.notify("test", "link")
    text = (loop.LOG_DIR / "notify.log").read_text()
    assert "sensitive-tail" not in text and text.endswith("[redacted]END")
