"""Exercise the same service checks the rendered kit uses, without needing a live host."""
import importlib.util
import os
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
    account = SimpleNamespace(pw_name="claude-build", pw_uid=501, pw_gid=501, pw_dir=str(tmp_path))
    root = tmp_path / "repos" / mod.NAME
    unit = dict(User="claude-build", Group="claude-build", LoadState="loaded", NoNewPrivileges="yes",
                WorkingDirectory=str(root), SupplementaryGroups="", ActiveState="inactive",
                Restart="no", CapabilityBoundingSet="", NeedDaemonReload="no")
    return account, root, unit


@pytest.mark.parametrize("change", [
    {"User": "owner"}, {"Group": "docker"}, {"SupplementaryGroups": "sudo"},
    {"WorkingDirectory": "/owner/repo"}, {"LoadState": "not-found"}, {"ActiveState": "activating"},
    {"NoNewPrivileges": "no"}, {"Restart": "always"}, {"CapabilityBoundingSet": "cap_sys_admin"},
    {"NeedDaemonReload": "yes"},
])
def test_preflight_refuses_invalid_service_metadata(tmp_path, change):
    mod = load()
    account, root, unit = fixture(mod, tmp_path)
    mod.validate(account, {"claude-build"}, unit)
    with pytest.raises(ValueError):
        mod.validate(account, {"claude-build"}, unit | change)
    with pytest.raises(ValueError):
        mod.validate(account, {"claude-build", "lxd"}, unit)


def test_runtime_requires_the_actual_service_process(tmp_path):
    mod = load()
    account, root, unit = fixture(mod, tmp_path)
    unit.update(ActiveState="active", InvocationID="b"*32, MainPID=str(os.getpid()))
    runtime = dict(uid=501, checkout=root, owner=501, invocation="b"*32)
    mod.validate(account, {"claude-build"}, unit, **runtime)
    for change in (dict(uid=0), dict(uid=1000), dict(owner=1000), dict(checkout=tmp_path),
                   dict(invocation="a"*32), dict(invocation="")):
        with pytest.raises(ValueError):
            mod.validate(account, {"claude-build"}, unit, **(runtime | change))
    with pytest.raises(ValueError):
        mod.validate(account, {"claude-build"}, unit | {"MainPID":"1"}, **runtime)


def test_cli_has_no_direct_or_owner_fallback():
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
