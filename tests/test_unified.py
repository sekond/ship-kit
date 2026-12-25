from pathlib import Path
import os
import subprocess
import sys
import runpy
import pytest

ROOT = Path(__file__).resolve().parents[1] / "templates"


def test_unified_host_denies_serial_entry_before_loading_project(tmp_path):
    marker = tmp_path / ".sekond-build/unified"
    marker.parent.mkdir()
    marker.touch()
    script = ROOT / "scripts/build_serial.py"
    p = subprocess.run([sys.executable, str(script), "demo"], capture_output=True,
                       env=dict(os.environ, HOME=str(tmp_path), USERPROFILE=str(tmp_path)))
    assert p.returncode != 0 and b"unified controller" in p.stderr
    plan = (ROOT / ".claude/skills/build/SKILL.md").read_text(encoding="utf-8")
    assert ".sekond-build/unified" in plan and "sekond-flow preview" in plan
    assert "sekond-flow go" in plan and "never fall back" in plan


@pytest.mark.parametrize("broken_link", [False, True])
def test_no_legacy_side_effects_on_start_or_recovery(tmp_path, monkeypatch, broken_link):
    marker = tmp_path / ".sekond-build/unified"
    marker.parent.mkdir()
    if broken_link:
        if os.name != "posix":
            pytest.skip("symlink permissions vary")
        marker.symlink_to(tmp_path / "missing")
    else:
        marker.touch()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    scripts = ROOT / "scripts"
    iso = runpy.run_path(str(scripts / "build_isolation.py"))
    with pytest.raises(ValueError, match="unified controller"):
        iso["prepare"]("")
    client = runpy.run_path(str(scripts / "build_client.py"))
    for resume in (None, "0" * 32):
        with pytest.raises(ValueError, match="unified controller"):
            client["schedule"](None, 42, "a" * 64, resume)


@pytest.mark.parametrize("client", ["claude", "codex"])
@pytest.mark.parametrize("action", ["start", "recover"])
@pytest.mark.parametrize("mode", ["absent", "present", "dangling"])
def test_cli_refuses_before_importing_serial(tmp_path, client, action, mode):
    import shutil
    from rendered import ROOT as rendered
    if mode == "dangling" and os.name != "posix":
        pytest.skip("symlink permissions vary")
    scripts = tmp_path / "scripts"
    shutil.copytree(rendered / "scripts", scripts)
    sentinel = tmp_path / "serial-imported"
    (scripts / "build_serial.py").write_text(
        "from pathlib import Path\nPath(" + repr(str(sentinel)) + ").touch()\nraise RuntimeError('probe')\n")
    marker = tmp_path / ".sekond-build/unified"
    marker.parent.mkdir()
    if mode == "present":
        marker.touch()
    elif mode == "dangling":
        marker.symlink_to(tmp_path / "missing")
    args = [sys.executable, "-B", str(scripts / "build_client.py"), client, action, "7", "--approval", "a" * 64]
    if action == "recover":
        args += ["--run", "b" * 32]
    p = subprocess.run(args, cwd=tmp_path, env=dict(os.environ, HOME=str(tmp_path), USERPROFILE=str(tmp_path)),
                       capture_output=True)
    assert p.returncode != 0
    assert sentinel.exists() == (mode == "absent")
    assert (b"unified controller" in p.stderr) == (mode != "absent")
    assert not (tmp_path / ".build").exists()
