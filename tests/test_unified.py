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


@pytest.mark.skipif(os.name != "posix", reason="the serial loop runs on the build host only")
@pytest.mark.parametrize("case, why", [
    ("group", "others can write it (chmod 600 "), ("link", "it is a link or cannot be opened"),
    ("folder", "it is not a regular file of this account"), ("pipe", "it is not a regular file of this account"),
    ("other owner", "it is not a regular file of this account"), ("binary", "it cannot be read as text"),
    ("long", "it is longer than 64 KiB")])
def test_a_list_that_does_not_count_says_why_and_lists_nothing(tmp_path, monkeypatch, case, why):
    """A file made with the usual umask is group-writable. The owner must learn that from the refusal, not
    read "is not listed" under a line that lists the repository. Every other shape is refused as well: the
    file is opened without following a link and judged on the descriptor it is read from."""
    root, env = host(tmp_path, "NAME\n", 0o664 if case == "group" else 0o600)
    engine = tmp_path / ".config/claude-build/serial-engine"
    if case == "link":
        engine.rename(tmp_path / "elsewhere")
        engine.symlink_to(tmp_path / "elsewhere")
    elif case == "folder":
        engine.unlink()
        engine.mkdir()
    elif case == "pipe":
        engine.unlink()
        os.mkfifo(engine, 0o600)
    elif case == "binary":
        engine.write_bytes(root.name.encode() + b"\n\xff\xfe\n")
    elif case == "long":                          # cut at the limit, `<name>-old` would read as `<name>`
        filler = "# filler\n" * ((1 << 16) // 9)
        engine.write_text(filler[:(1 << 16) - len(root.name)] + root.name + "-old\n")
    monkeypatch.setenv("HOME", str(tmp_path))
    iso = runpy.run_path(str(root / "scripts/build_isolation.py"))
    if case == "other owner":
        monkeypatch.setattr(os, "getuid", lambda: os.stat(engine).st_uid + 1)
    names, ignored = iso["owner_list"](engine)
    assert names == [] and ignored.startswith(why), (names, ignored)
    reason = iso["unified"]()
    assert "does not count" in reason and why in reason and "is not listed" not in reason
    monkeypatch.undo()
    if case == "other owner":                     # another account's file cannot be made without root
        return
    said = subprocess.run([sys.executable, "scripts/build_isolation.py", "engine"], cwd=root, env=env,
                          capture_output=True, text=True, timeout=30)
    assert (said.returncode, said.stdout.strip()) == (0, "unified") and why in said.stderr
    loop = subprocess.run([sys.executable, "scripts/build_serial.py", "demo"], cwd=root, env=env,
                          capture_output=True, text=True, timeout=60)
    assert loop.returncode == 1 and why in loop.stderr and not (root / ".build").exists()


@pytest.mark.skipif(os.name != "posix", reason="the serial loop runs on the build host only")
def test_only_a_newline_ends_a_comment_in_the_owners_list(tmp_path):
    """Python's splitlines() also splits at a form feed, a vertical tab, U+0085 and U+2028: a name after one
    of those inside a comment would be listed."""
    root, env = host(tmp_path, "".join(f"# not{sep}NAME\n" for sep in ("\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029"))
                     + "other\r\n")
    iso = runpy.run_path(str(root / "scripts/build_isolation.py"))
    names, ignored = iso["owner_list"](tmp_path / ".config/claude-build/serial-engine")
    assert ignored == "" and root.name not in names and "other" in names      # CRLF still ends a name
    said = subprocess.run([sys.executable, "scripts/build_isolation.py", "engine"], cwd=root, env=env,
                          capture_output=True, text=True)
    assert said.stdout == "unified\n"


@pytest.mark.skipif(os.name != "posix", reason="the serial loop runs on the build host only")
def test_the_engine_command_is_silent_about_a_listed_repository_and_names_an_unlisted_one(tmp_path):
    root, env = host(tmp_path, "NAME\n")
    said = subprocess.run([sys.executable, "scripts/build_isolation.py", "engine"], cwd=root, env=env,
                          capture_output=True, text=True)
    assert (said.returncode, said.stdout, said.stderr) == (0, "serial\n", "")
    (tmp_path / ".config/claude-build/serial-engine").write_text("other\n")
    said = subprocess.run([sys.executable, "scripts/build_isolation.py", "engine"], cwd=root, env=env,
                          capture_output=True, text=True)
    assert said.stdout == "unified\n" and "is not listed" in said.stderr and "only the owner writes" in said.stderr


@pytest.mark.skipif(os.name != "posix", reason="the serial loop runs on the build host only")
def test_a_routed_start_stays_refused_for_a_listed_repository(tmp_path):
    """The loop takes a routed title for the controller's older client. On a host with the marker that
    start is the controller's own, whatever the owner's list says."""
    root, env = host(tmp_path, "NAME\n")
    loop = subprocess.run([sys.executable, "scripts/build_serial.py", "ship-kit-v3-7-" + "a" * 32], cwd=root, env=env,
                          capture_output=True, text=True, timeout=60)
    assert loop.returncode == 1 and "a routed start is the controller's" in loop.stderr
    assert not (root / ".build").exists()
    prepared = subprocess.run([sys.executable, "scripts/build_isolation.py", "prepare", "ship-kit-v3-7-" + "a" * 32],
                              cwd=root, env=env, capture_output=True, text=True, timeout=60)
    assert prepared.returncode and "a routed start is the controller's" in prepared.stderr   # before the unit starts
    (tmp_path / ".sekond-build/unified").unlink()                    # without the marker nothing changed
    loop = subprocess.run([sys.executable, "scripts/build_serial.py", "ship-kit-v3-7-" + "a" * 32], cwd=root, env=env,
                          capture_output=True, text=True, timeout=60)
    assert "unified controller" not in loop.stderr


@pytest.mark.skipif(os.name != "posix", reason="flock")
@pytest.mark.parametrize("marker", [False, True])
def test_the_prepare_command_asks_for_the_lock_before_the_unit_is_started(tmp_path, marker):
    """A start that the loop refuses leaves the unit failed, and the controller requires it inactive: the
    refusal has to come before `systemctl start`. With or without the controller on the host."""
    import fcntl
    root, env = host(tmp_path, "NAME\n")
    if not marker:
        (tmp_path / ".sekond-build/unified").unlink()
    command = [sys.executable, "scripts/build_isolation.py", "prepare", "A milestone"]
    free = subprocess.run(command, cwd=root, env=env, capture_output=True, text=True, timeout=60)
    assert free.returncode and "another build holds" not in free.stderr       # it got as far as the unit check
    assert not (root / ".build").exists()                                     # asking made no folder
    (root / ".build").mkdir()
    fd = os.open(root / ".build/lock", os.O_CREAT | os.O_RDWR, 0o600)
    try:
        idle = subprocess.run(command, cwd=root, env=env, capture_output=True, text=True, timeout=60)
        assert idle.returncode and "another build holds" not in idle.stderr   # a lock file nobody holds
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)                        # the controller, or a serial run
        held = subprocess.run(command, cwd=root, env=env, capture_output=True, text=True, timeout=60)
        assert held.returncode and "another build holds this checkout" in held.stderr
        if marker:                                # an unlisted repository hears about the engine, not the lock
            (tmp_path / ".config/claude-build/serial-engine").write_text("other\n")
            unlisted = subprocess.run(command, cwd=root, env=env, capture_output=True, text=True, timeout=60)
            assert "is not listed" in unlisted.stderr and "another build holds" not in unlisted.stderr
        assert not (tmp_path / ".config/claude-build" / (root.name + ".env")).exists()
    finally:
        os.close(fd)
    iso = runpy.run_path(str(ROOT / "scripts/build_isolation.py"))
    with iso["locked"](root / ".build") as mine:                              # asking did not keep the lock
        assert mine


@pytest.mark.skipif(os.name != "posix", reason="flock")
def test_the_routed_client_prepares_with_the_lock_in_its_hand(tmp_path, monkeypatch):
    """build_client.schedule() holds .build/lock while it calls prepare(). A lock check inside prepare()
    would meet the caller's own lock and refuse every routed start on a host without the controller: this
    runs the real schedule, the real lock and the real prepare."""
    import pwd
    from types import SimpleNamespace
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    from rendered import ROOT as rendered
    iso = runpy.run_path(str(rendered / "scripts/build_isolation.py"))
    client = runpy.run_path(str(rendered / "scripts/build_client.py"))
    account = SimpleNamespace(pw_dir=str(tmp_path), pw_uid=os.getuid(), pw_name=pwd.getpwuid(os.getuid()).pw_name)
    iso["prepare"].__globals__.update(ROOT=tmp_path, check=lambda: account)
    started = []
    loop = SimpleNamespace(ROOT=tmp_path, REPO="example/app", sh=lambda args: SimpleNamespace(stdout=""),
                           isolation=SimpleNamespace(locked=iso["locked"], prepare=iso["prepare"], UNIT="owner.service"))
    (tmp_path / ".build").mkdir()
    client["schedule"].__globals__["approved"] = lambda *args: ({"tasks": []}, "a" * 40, {})
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: started.append(args))
    reply = client["request"](loop, ["claude", "start", "7", "--approval", "a" * 64])
    assert reply["phase"] == "starting" and started and started[-1][-1] == "owner.service"
    written = (tmp_path / ".config/claude-build" / (iso["NAME"] + ".env")).read_text()
    assert written.startswith('MILESTONE="ship-kit-v3-7-')
    with iso["locked"](tmp_path / ".build") as mine:                          # and it let the lock go
        assert mine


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
