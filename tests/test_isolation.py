"""Exercise the same service checks the rendered kit uses, without needing a live host."""
import importlib.util
import os
import sys
from types import SimpleNamespace
import pytest
from rendered import ROOT


def load():
    script = ROOT / "scripts/build_isolation.py"
    assert script.is_file(), "missing isolation check"
    spec = importlib.util.spec_from_file_location("isolation", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fixture(mod, tmp_path):
    account = SimpleNamespace(pw_name="owner", pw_uid=501, pw_gid=501, pw_dir=str(tmp_path))
    root = tmp_path / "repos" / mod.NAME
    script = root / "scripts/build_serial.py"
    env = tmp_path / ".config/claude-build" / (mod.NAME + ".env")
    unit = dict(User="owner", Group="", LoadState="loaded", NoNewPrivileges="yes",
                WorkingDirectory=str(root), SupplementaryGroups="", ActiveState="inactive",
                Restart="no", NeedDaemonReload="no", PrivatePIDs="yes", Type="exec", PrivateTmp="yes",
                KillMode="control-group", FragmentPath="/etc/systemd/system/claude-build-serial@.service",
                EnvironmentFiles=f"{env} (ignore_errors=no)", TasksMax="1024", MemoryMax="3221225472",
                MemorySwapMax="536870912",
                ExecStart=("{ path=/usr/bin/python3 ; argv[]=/usr/bin/python3 /usr/local/libexec/"
                           "claude-build-init /usr/bin/python3 " + str(script) + " $"+"{MILESTONE} ; ignore_errors=no ; pid=0 }"),
                ReadOnlyPaths=f"{tmp_path}/repos/claude-config -{tmp_path}/.config/systemd",
                InaccessiblePaths=("/run/docker.sock -/run/containerd -/run/lxd-installer.socket "
                                   f"-/var/snap/lxd/common/lxd {tmp_path}/server /run/user/501 "
                                   f"-{tmp_path}/.ssh -{tmp_path}/.orca -{tmp_path}/.orca-remote"))
    return account, root, unit


@pytest.mark.parametrize("change", [
    {"User": "other"}, {"Group": "docker"}, {"SupplementaryGroups": "sudo"},
    {"WorkingDirectory": "/owner/repo"}, {"LoadState": "not-found"}, {"ActiveState": "activating"},
    {"NoNewPrivileges": "no"}, {"Restart": "always"}, {"PrivatePIDs": "no"},
    {"ExecStart": "other"}, {"EnvironmentFiles": ""}, {"FragmentPath": "/tmp/fake"},
    {"ReadOnlyPaths": ""}, {"InaccessiblePaths": "/run/docker.sock"}, {"TasksMax": "infinity"},
    {"MemoryMax": "infinity"}, {"MemorySwapMax": ""}, {"KillMode": "process"}, {"PrivateTmp": "no"},
    {"NeedDaemonReload": "yes"},
])
def test_preflight_refuses_invalid_service_metadata(tmp_path, change):
    mod = load()
    account, root, unit = fixture(mod, tmp_path)
    mod.validate(account, unit)
    with pytest.raises(ValueError):
        mod.validate(account, unit | change)


def test_owner_only(tmp_path):
    mod = load()
    account, _, unit = fixture(mod, tmp_path)
    account.pw_uid = 0
    with pytest.raises(ValueError):
        mod.validate(account, unit)


def test_prepare_only_replaces_managed_title(tmp_path, monkeypatch):
    # Exercise the legacy route independent of the test runner's migration state.
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    mod = load()
    account, root, _ = fixture(mod, tmp_path)
    account.pw_uid = root.parent.parent.stat().st_uid
    monkeypatch.setattr(mod, "ROOT", root)
    monkeypatch.setattr(mod, "check", lambda: account)
    path = tmp_path / ".config/claude-build" / (mod.NAME + ".env")
    mod.prepare("Previous")
    assert path.read_bytes() == b'MILESTONE="Previous"\n'
    mod.main(["prepare", "A test milestone"])
    assert path.read_bytes() == b'MILESTONE="A test milestone"\n'
    if os.name == "posix":
        assert path.stat().st_mode & 0o777 == 0o600
    mod.main(["prepare", "A test milestone", "codex"])          # who implements, for this start only
    assert path.read_bytes() == b'MILESTONE="A test milestone"\nBUILD_WORKER=codex\n'
    for bad in ["gemini", "", "codex\nX=1"]:
        with pytest.raises(ValueError):
            mod.prepare("A test milestone", bad)
    assert path.read_bytes() == b'MILESTONE="A test milestone"\nBUILD_WORKER=codex\n'
    mod.prepare("A test milestone")
    assert path.read_bytes() == b'MILESTONE="A test milestone"\n'
    mod.main(["prepare", "issues 23 27 78", "codex"])           # a direct run: the issues in the title's place
    assert path.read_bytes() == b'MILESTONE="issues 23 27 78"\nBUILD_WORKER=codex\n'
    mod.prepare("A test milestone")
    for bad in ["", "-x", 'a"b', "a\nX=1", "a\\b", " a "]:
        with pytest.raises(ValueError):
            mod.prepare(bad)
    (root / ".build").mkdir(parents=True)
    (root / ".build/pending-run").touch()
    with pytest.raises(ValueError):
        mod.prepare("Retry")
    assert path.read_bytes() == b'MILESTONE="A test milestone"\n'
    (root / ".build/pending-run").unlink()
    # what the unified controller once left there when it took a repository over: a start replaces the note
    path.write_bytes(b'# Migrated to the unified owner controller. No unattended serial starts.\nMILESTONE="--retired"\n')
    mod.prepare("After the controller")
    assert path.read_bytes() == b'MILESTONE="After the controller"\n'
    path.write_bytes(b"OTHER=value\n")
    with pytest.raises(ValueError):
        mod.prepare("Next")
    assert path.read_bytes() == b"OTHER=value\n"
    path.write_bytes(b'MILESTONE="x"\n# a note after it\nOTHER=value\n')
    with pytest.raises(ValueError):
        mod.prepare("Next")
    if os.name == "posix":
        path.unlink()
        path.symlink_to(tmp_path / "missing")
        with pytest.raises(ValueError):
            mod.prepare("Next")
        assert path.is_symlink() and not path.exists()


def test_readiness_requires_reconciled_run(tmp_path, monkeypatch):
    mod = load()
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))     # the real home may hold the old controller's marker
    (tmp_path / ".build").mkdir()
    (tmp_path / ".build/pending-run").touch()
    with pytest.raises(ValueError, match="reconcile"):
        mod.main(["check"])


def test_reject_legacy_units(monkeypatch):
    mod = load()
    result = SimpleNamespace(returncode=4, stdout="inactive\ninactive\n", stderr="")
    monkeypatch.setattr(mod.subprocess, "run", lambda *a, **k: result)
    mod.check_legacy(501)
    for result.stdout in ["active\ninactive\n", "inactive\n", "failed\ninactive\n"]:
        with pytest.raises(ValueError):
            mod.check_legacy(501)


def test_private_init_preflight_before_cgroup_exists(tmp_path):
    mod = load()
    account, _, unit = fixture(mod, tmp_path)
    unit.update(PrivatePIDs="yes", Type="exec", ControlGroup="", MainPID="0")
    mod.validate(account, unit)
    del unit["Type"]
    with pytest.raises(ValueError):
        mod.validate(account, unit)


@pytest.fixture
def private_service(tmp_path, monkeypatch):
    mod = load()
    account, root, unit = fixture(mod, tmp_path)
    group = f"/system.slice/system-claude.slice/{mod.UNIT}"
    unit.update(ActiveState="active", InvocationID="b"*32, MainPID="3456",
                PrivatePIDs="yes", Type="exec", ControlGroup=group)
    runtime = dict(uid=501, checkout=root, owner=501, invocation="b"*32)
    script = str(root / "scripts/build_serial.py")
    title = "Build the café"
    monkeypatch.setattr(sys, "argv", [script, title])
    monkeypatch.setattr(os, "getpid", lambda: 2)
    monkeypatch.setattr(os, "getppid", lambda: 1)
    proc = tmp_path / "proc"
    monkeypatch.setattr(mod, "PROC", proc)
    (proc / "self").mkdir(parents=True)
    (proc / "1").mkdir()
    child = b"/usr/bin/python3\0" + os.fsencode(script) + b"\0" + os.fsencode(title) + b"\0"
    (proc / "self/cmdline").write_bytes(child)
    (proc / "1/cmdline").write_bytes(b"/usr/bin/python3\0/usr/local/libexec/claude-build-init\0" + child)
    (proc / "self/cgroup").write_bytes(f"0::{group}\n".encode())

    def validate(**changes):
        mod.validate(account, unit, **(runtime | changes))
    return validate, unit, proc


def test_private_init_child_accepts_distinct_host_pid(private_service):
    validate, _, proc = private_service
    validate()
    with pytest.raises(ValueError):
        validate(uid=1000)
    with pytest.raises(ValueError):
        validate(invocation="a"*32)
    with pytest.raises(ValueError):
        validate(owner=1000)
    with pytest.raises(ValueError):
        validate(checkout=proc)


@pytest.mark.parametrize("changes", [
    dict(PrivatePIDs="no"), dict(PrivatePIDs=""), dict(Type="simple"), dict(MainPID="0"),
    dict(MainPID=""), dict(MainPID="1"), dict(MainPID="abc"), dict(ControlGroup=""), dict(ControlGroup="/"),
    dict(NoNewPrivileges="no"), dict(ActiveState="inactive"), dict(Group="owner"),
])
def test_private_init_requires_service_metadata(private_service, changes):
    validate, unit, _ = private_service
    unit.update(changes)
    with pytest.raises(ValueError):
        validate()


@pytest.mark.parametrize("pid,ppid", [(2, 3), (3, 1), (3456, 1)])
def test_private_init_rejects_other_children_even_on_host_pid_collision(private_service, monkeypatch, pid, ppid):
    validate, _, proc = private_service
    monkeypatch.setattr(os, "getpid", lambda: pid)
    monkeypatch.setattr(os, "getppid", lambda: ppid)
    with pytest.raises(ValueError):
        validate()


@pytest.mark.parametrize("path,old,new", [
    ("self/cgroup", b"0::", b"1:name=systemd:"),
    ("self/cgroup", b".service", b".service/child"),
    ("self/cgroup", b".service", b".service-other"),
    ("1/cmdline", b"/usr/local/libexec", b"/tmp"),
    ("1/cmdline", b"Build the", b"Build\0the"),
    ("1/cmdline", b"build_serial.py", b"other.py"),
    ("1/cmdline", b"Build the", b"Different"),
    ("self/cmdline", b"Build the", b"Different"),
    ("self/cmdline", b"/usr/bin/python3", b"/usr/bin/python3\0-i"),
])
def test_private_init_requires_exact_process_evidence(private_service, path, old, new):
    validate, _, proc = private_service
    file = proc / path
    file.write_bytes(file.read_bytes().replace(old, new))
    with pytest.raises(ValueError):
        validate()


def test_private_init_requires_the_invoked_title(private_service, monkeypatch):
    validate, _, proc = private_service
    monkeypatch.setattr(sys, "argv", [sys.argv[0], "Other milestone"])
    with pytest.raises(ValueError):
        validate()


def test_cli_has_no_direct_or_user_unit_fallback():
    load()
    serial = (ROOT / "scripts/build_serial.py").read_text()
    assert serial.index("isolation.require_service()") < serial.index("sys.exit(run(")
    assert "systemd-run --user" not in serial


def test_runtime_refusal_stops_before_execution(monkeypatch):
    mod = load()
    def refuse(runtime):
        assert runtime
        raise ValueError("wrong identity")
    monkeypatch.setattr(mod, "check", refuse)
    with pytest.raises(SystemExit) as exc:
        mod.require_service()
    assert exc.value.code == 6


def test_recovery_requires_matching_attempt_and_leaves_approval_alone(tmp_path):
    mod = load()
    state = tmp_path / ".build"
    state.mkdir()
    approval = tmp_path / "approval"
    approval.write_text("unchanged")
    with pytest.raises(KeyboardInterrupt):
        with mod.attempt(state, "a"*32):
            raise KeyboardInterrupt
    with pytest.raises(ValueError):
        with mod.attempt(state, "b"*32):
            pytest.fail("an interrupted attempt was replayed")
    with pytest.raises(ValueError):
        mod.reconcile(state, "b"*32)
    mod.reconcile(state, "a"*32)
    with mod.attempt(state, "c"*32):
        assert (state / "pending-run").is_file()
    assert not (state / "pending-run").exists()
    assert approval.read_text() == "unchanged"
