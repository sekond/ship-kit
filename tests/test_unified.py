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


def host(tmp_path, listed=None, mode=0o600):
    """A home with the controller's marker, the rendered kit as a repository, and the owner's engine list."""
    import shutil
    from rendered import ROOT as rendered
    name = runpy.run_path(str(rendered / "scripts/build_isolation.py"))["NAME"]
    root = tmp_path / "repos" / name
    shutil.copytree(rendered / "scripts", root / "scripts")
    (tmp_path / ".sekond-build").mkdir()
    (tmp_path / ".sekond-build/unified").touch()
    if listed is not None:
        engine = tmp_path / ".config/claude-build/serial-engine"
        engine.parent.mkdir(parents=True)
        engine.write_text(listed.replace("NAME", name))
        engine.chmod(mode)
    return root, dict(os.environ, HOME=str(tmp_path), USERPROFILE=str(tmp_path))


@pytest.mark.skipif(os.name != "posix", reason="the serial loop runs on the build host only")
@pytest.mark.parametrize("listed, mode, engine", [
    ("NAME\n", 0o600, "serial"), ("# pilot\nother\n  NAME   # since Phase 16\n", 0o644, "serial"),
    (None, 0o600, "unified"), ("", 0o600, "unified"), ("other\nNAME-2\n", 0o600, "unified"),
    ("#NAME\n", 0o600, "unified"), ("NAME\n", 0o660, "unified"), ("NAME\n", 0o606, "unified")])
def test_only_a_repository_the_owner_listed_runs_the_serial_loop_next_to_the_controller(tmp_path, listed, mode, engine):
    """The marker still refuses every repository the owner did not list in a file only they can write. A
    listed one gets past it and then meets the same refusal as on any host: outside the owner's system unit
    there is no build (exit 6), and that unit is what keeps a session off the Docker socket."""
    root, env = host(tmp_path, listed, mode)
    said = subprocess.run([sys.executable, "scripts/build_isolation.py", "engine"], cwd=root, env=env,
                          capture_output=True, text=True)
    assert (said.returncode, said.stdout.strip()) == (0, engine)
    loop = subprocess.run([sys.executable, "scripts/build_serial.py", "demo"], cwd=root, env=env,
                          capture_output=True, text=True)
    prepared = subprocess.run([sys.executable, "scripts/build_isolation.py", "prepare", "demo"], cwd=root, env=env,
                              capture_output=True, text=True)
    assert not (root / ".build").exists() and not (tmp_path / ".config/claude-build" / (root.name + ".env")).exists()
    if engine == "serial":
        assert loop.returncode == 6 and "build isolation unavailable" in loop.stderr, loop.stderr
        assert "unified controller" not in loop.stderr + prepared.stderr and prepared.returncode
    else:
        assert loop.returncode == 1 and "unified controller" in loop.stderr and "serial-engine" in loop.stderr
        assert "unified controller" in prepared.stderr and prepared.returncode


@pytest.mark.skipif(os.name != "posix", reason="flock")
def test_the_loop_and_the_controller_exclude_each_other_on_one_lock(tmp_path):
    """The controller takes <checkout>/.build/lock with a non-blocking exclusive flock before it touches a
    repository (ownership.py there); the loop holds the same file for a whole run. Whoever comes second
    gets nothing."""
    import fcntl
    iso = runpy.run_path(str(ROOT / "scripts/build_isolation.py"))
    state = tmp_path / ".build"

    def controller():
        fd = os.open(state / "lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            return None
        return fd

    with iso["locked"](state) as mine:
        assert mine and controller() is None
    fd = controller()
    assert fd is not None
    with iso["locked"](state) as mine:
        assert not mine
    os.close(fd)
    with iso["locked"](state) as mine:
        assert mine
