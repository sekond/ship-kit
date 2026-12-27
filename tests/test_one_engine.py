"""The kit builds with one engine (#406). A host that still has the unified controller's marker gets one line
that names it, for every start; nothing that controller needed is rendered any more."""
import os
import re
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

from rendered import ROOT as RENDERED
from test_sync import _repo_with, _sync

TEMPLATES = Path(__file__).resolve().parents[1] / "templates"
GONE = ("access", "challenge", "client", "codex", "contract", "remote", "role", "routed", "routing")
MARKER = ".sekond-build/unified"


def host(tmp_path, marker="file", listed=False):
    """A home, the rendered kit as a repository in it, and the controller's marker."""
    import shutil
    name = runpy.run_path(str(RENDERED / "scripts/build_isolation.py"))["NAME"]
    root = tmp_path / "repos" / name
    shutil.copytree(RENDERED / "scripts", root / "scripts")
    (tmp_path / ".sekond-build").mkdir()
    if marker == "file":
        (tmp_path / MARKER).touch()
    elif marker == "broken link":
        (tmp_path / MARKER).symlink_to(tmp_path / "missing")
    if listed:                                    # what gave a repository back to the loop before #406
        engine = tmp_path / ".config/claude-build/serial-engine"
        engine.parent.mkdir(parents=True)
        engine.write_text(name + "\n")
        engine.chmod(0o600)
    return root, dict(os.environ, HOME=str(tmp_path), USERPROFILE=str(tmp_path))


def ask(root, env, *args):
    return subprocess.run([sys.executable, "-B", *args], cwd=root, env=env, capture_output=True, text=True, timeout=60)


@pytest.mark.skipif(os.name != "posix", reason="the loop runs on the build host only")
@pytest.mark.parametrize("marker", ["file", "broken link"])
@pytest.mark.parametrize("listed", [False, True])
def test_with_the_marker_every_start_refuses_with_one_line_that_names_it(tmp_path, marker, listed):
    """A direct start (the unit runs build_serial.py), and what /build runs: `host` before it plans, `prepare`
    and `check` before it starts the unit. The owner's old list gives no repository back."""
    root, env = host(tmp_path, marker, listed)
    for args in (["scripts/build_serial.py", "A milestone"], ["scripts/build_isolation.py", "host"],
                 ["scripts/build_isolation.py", "prepare", "A milestone"], ["scripts/build_isolation.py", "check"]):
        said = ask(root, env, *args)
        assert said.returncode == 1 and not said.stdout, (args, said)
        line, = said.stderr.splitlines()
        assert f"~/{MARKER} exists" in line and "The owner removes that file" in line, line
    assert not (root / ".build").exists() and not (tmp_path / ".config/claude-build" / (root.name + ".env")).exists()


def test_the_direct_start_refuses_before_anything_of_the_project_is_loaded(tmp_path):
    """The unrendered template cannot load its configuration: with the marker it never gets that far."""
    (tmp_path / ".sekond-build").mkdir()
    (tmp_path / MARKER).touch()
    said = subprocess.run([sys.executable, "-B", str(TEMPLATES / "scripts/build_serial.py"), "demo"], capture_output=True,
                          text=True, env=dict(os.environ, HOME=str(tmp_path), USERPROFILE=str(tmp_path)))
    assert said.returncode == 1 and f"~/{MARKER} exists" in said.stderr and "Traceback" not in said.stderr


@pytest.mark.skipif(os.name != "posix", reason="the loop runs on the build host only")
def test_without_the_marker_the_host_command_says_nothing_and_a_start_goes_on(tmp_path):
    root, env = host(tmp_path, marker="")
    said = ask(root, env, "scripts/build_isolation.py", "host")
    assert (said.returncode, said.stdout, said.stderr) == (0, "", "")
    loop = ask(root, env, "scripts/build_serial.py", "A milestone")          # as on any host outside the owner's unit
    assert loop.returncode == 6 and "build isolation unavailable" in loop.stderr and MARKER not in loop.stderr


@pytest.mark.skipif(os.name != "posix", reason="the loop runs on the build host only")
def test_a_start_under_the_routed_clients_name_is_refused(tmp_path):
    """ship-kit-v3-<number>-<run> was the removed client's own name for one start. The loop handed such a
    start to the client; now it says so in one line and starts nothing."""
    root, env = host(tmp_path, marker="")
    title = "ship-kit-v3-7-" + "a" * 32
    for args in (["scripts/build_serial.py", title], ["scripts/build_isolation.py", "prepare", title]):
        said = ask(root, env, *args)
        assert said.returncode == 1, said
        line, = said.stderr.splitlines()
        assert "ship-kit-v3-" in line and "Start the milestone by its title with /build" in line, line
    assert not (root / ".build").exists() and not (tmp_path / ".config/claude-build" / (root.name + ".env")).exists()


@pytest.mark.skipif(os.name != "posix", reason="flock")
def test_the_prepare_command_asks_for_the_lock_before_the_unit_is_started(tmp_path):
    """A start that the loop refuses leaves the unit failed: the refusal has to come before `systemctl start`."""
    import fcntl
    root, env = host(tmp_path, marker="")
    command = ["scripts/build_isolation.py", "prepare", "A milestone"]
    free = ask(root, env, *command)
    assert free.returncode and "another build holds" not in free.stderr       # it got as far as the unit check
    assert not (root / ".build").exists()                                     # asking made no folder
    (root / ".build").mkdir()
    fd = os.open(root / ".build/lock", os.O_CREAT | os.O_RDWR, 0o600)
    try:
        idle = ask(root, env, *command)
        assert idle.returncode and "another build holds" not in idle.stderr   # a lock file nobody holds
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        held = ask(root, env, *command)
        assert held.returncode and "another build holds this checkout" in held.stderr
        (tmp_path / MARKER).touch()                                           # the host's refusal says more
        marked = ask(root, env, *command)
        assert f"~/{MARKER} exists" in marked.stderr and "another build holds" not in marked.stderr
        assert not (tmp_path / ".config/claude-build" / (root.name + ".env")).exists()
    finally:
        os.close(fd)
    iso = runpy.run_path(str(TEMPLATES / "scripts/build_isolation.py"))
    with iso["locked"](root / ".build") as mine:                              # asking did not keep the lock
        assert mine


@pytest.mark.skipif(os.name != "posix", reason="flock")
def test_a_run_and_whoever_else_takes_the_lock_exclude_each_other(tmp_path):
    """The loop holds <checkout>/.build/lock for a whole run. Whoever comes second gets nothing."""
    import fcntl
    iso = runpy.run_path(str(TEMPLATES / "scripts/build_isolation.py"))
    state = tmp_path / ".build"

    def other():
        fd = os.open(state / "lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            return None
        return fd

    with iso["locked"](state) as mine:
        assert mine and other() is None
    fd = other()
    assert fd is not None
    with iso["locked"](state) as mine:
        assert not mine
    os.close(fd)
    with iso["locked"](state) as mine:
        assert mine


@pytest.mark.skipif(os.name != "posix", reason="the loop runs on the build host only")
@pytest.mark.parametrize("case, why", [
    ("group", "others can write it (chmod 600 "), ("link", "it is a link or cannot be opened"),
    ("folder", "it is not a regular file of this account"), ("pipe", "it is not a regular file of this account"),
    ("other owner", "it is not a regular file of this account"), ("binary", "it cannot be read as text"),
    ("long", "it is longer than 64 KiB")])
def test_a_list_of_the_owner_that_does_not_count_says_why_and_lists_nothing(tmp_path, monkeypatch, case, why):
    """build_isolation.owner_list reads the lists only the owner writes (build_provider asks it who may run
    Codex). The file is opened without following a link and judged on the descriptor it is read from."""
    iso = runpy.run_path(str(TEMPLATES / "scripts/build_isolation.py"))
    path = tmp_path / "list"
    path.write_text("demo\n")
    path.chmod(0o664 if case == "group" else 0o600)
    if case == "link":
        path.rename(tmp_path / "elsewhere")
        path.symlink_to(tmp_path / "elsewhere")
    elif case == "folder":
        path.unlink()
        path.mkdir()
    elif case == "pipe":
        path.unlink()
        os.mkfifo(path, 0o600)
    elif case == "binary":
        path.write_bytes(b"demo\n\xff\xfe\n")
    elif case == "long":                          # cut at the limit, `demo-old` would read as `demo`
        filler = "# filler\n" * ((1 << 16) // 9)
        path.write_text(filler[:(1 << 16) - len("demo")] + "demo-old\n")
    elif case == "other owner":
        monkeypatch.setattr(os, "getuid", lambda: os.stat(path).st_uid + 1)
    names, ignored = iso["owner_list"](path)
    assert names == [] and ignored.startswith(why), (names, ignored)


def test_only_a_newline_ends_a_comment_in_a_list_of_the_owner(tmp_path):
    """Python's splitlines() also splits at a form feed, a vertical tab, U+0085 and U+2028: a name after one
    of those inside a comment would be listed."""
    iso = runpy.run_path(str(TEMPLATES / "scripts/build_isolation.py"))
    path = tmp_path / "list"
    path.write_text("".join(f"# not{sep}demo\n" for sep in ("\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029"))
                    + "other\r\n# pilot\n  listed   # since the trial\n")
    path.chmod(0o600)
    names, ignored = iso["owner_list"](path)
    assert ignored == "" and "demo" not in names and "other" in names and "listed" in names   # CRLF still ends a name
    assert iso["owner_list"](tmp_path / "missing") == ([], "")


@pytest.fixture(scope="module", params=[["claude"], ["claude", "codex"]], ids=["claude", "claude+codex"])
def tree(request, tmp_path_factory) -> Path:
    """A repository an older kit rendered, with the scripts of the routed build in it, after a sync."""
    repo = _repo_with(tmp_path_factory.mktemp("synced"), build_clients=request.param)
    (repo / "scripts").mkdir()
    for name in GONE:
        (repo / f"scripts/build_{name}.py").write_text("rendered by an older kit\n")
    check = _sync(repo, "--check")
    assert check.returncode == 1 and all(f"retired, delete: scripts/build_{name}.py" in check.stdout for name in GONE)
    done = _sync(repo)
    assert done.returncode == 0 and all(f"removed scripts/build_{name}.py" in done.stdout for name in GONE), done.stdout + done.stderr
    assert (repo / "AGENTS.md").exists() == ("codex" in request.param) and (repo / "CLAUDE.md").exists()
    return repo


def files(root: Path):
    return [path for path in sorted(root.rglob("*")) if path.is_file() and path.name != ".ship-kit.yml"]


def test_a_rendered_repository_holds_none_of_the_removed_scripts(tree: Path) -> None:
    assert not [name for name in GONE if (tree / f"scripts/build_{name}.py").exists()]
    assert (tree / "scripts/build_serial.py").exists() and (tree / "scripts/build_provider.py").exists()


def test_nothing_rendered_names_the_second_engine(tree: Path) -> None:
    """No removed script, no command of the controller, no word of a choice between engines. The marker's
    own path stays: the refusal has to name it."""
    banned = re.compile(r"build_(?:%s)\b|sekond-flow|sekond-build(?!/unified)|serial-engine|build-client|"
                        r"Controller selection|Shared build controller|route-(?:pin|verify)|--providers" % "|".join(GONE))
    found = [(path.relative_to(tree).as_posix(), hit.group()) for path in files(tree)
             for hit in [banned.search(path.read_text(errors="replace"))] if hit]
    assert not found, found
    skills = "\n".join(path.read_text() for path in sorted((tree / ".claude/skills").rglob("SKILL.md")))
    assert not re.search(r"unified|routed|second engine|either engine", skills, re.I)
    assert "python3 scripts/build_isolation.py host" in (tree / ".claude/skills/build/SKILL.md").read_text()


def test_every_script_a_rendered_file_names_is_rendered(tree: Path) -> None:
    """A removal must leave no lazy load behind: helper("…"), with_name("….py") and scripts/….py in any
    rendered text point at a file the sync wrote."""
    missing = set()
    for path in files(tree):
        text = path.read_text(errors="replace")
        if path.suffix == ".py":
            names = re.findall(r'helper\(\s*"([a-z_]+)"\s*\)', text) + re.findall(r'with_name\("([a-z_]+)\.py"\)', text)
            for group in re.findall(r'map\(helper, \(([^)]*)\)\)', text):
                names += re.findall(r'"([a-z_]+)"', group)
            missing |= {f"scripts/{name}.py" for name in names if not (tree / f"scripts/{name}.py").exists()}
        missing |= {rel for rel in re.findall(r"\bscripts/(?:build|release)_[a-z_]+\.py\b", text) if not (tree / rel).exists()}
    assert not missing, sorted(missing)
