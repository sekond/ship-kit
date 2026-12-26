#!/usr/bin/env python3
"""Check the owner build service before launch and again inside its serial loop."""
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

NAME = "@@REPO@@".split("/")[-1]
OWNER_SERVICE_VERSION = 1
TEMPLATE = Path("/etc/systemd/system/claude-build-serial@.service")
INIT = Path("/usr/local/libexec/claude-build-init")
ROOT = Path(__file__).resolve().parents[1]
UNIT = f"claude-build-serial@{NAME}.service"
PROC = Path("/proc")
MARKER, ENGINE = ".sekond-build/unified", ".config/claude-build/serial-engine"


def owner_list(path):
    """(the names on the owner's list at `path`, why the file does not count or ""). One name per line, `#`
    starts a comment. It counts as a regular file of this user that nobody else can write and that is no
    longer than 64 KiB, opened without following a link and checked on the descriptor it is read from. No
    file is an empty list."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except FileNotFoundError:
        return [], ""
    except OSError:
        return [], "it is a link or cannot be opened"
    try:
        item = os.fstat(fd)
        if not stat.S_ISREG(item.st_mode) or item.st_uid != os.getuid():
            return [], "it is not a regular file of this account"
        if item.st_mode & 0o022:
            return [], f"others can write it (chmod 600 {path})"
        if item.st_size > 1 << 16:                # a name cut off at a read limit would be another name
            return [], "it is longer than 64 KiB"
        text = os.read(fd, (1 << 16) + 1).decode("utf-8")
    except (OSError, UnicodeError):
        return [], "it cannot be read as text"
    finally:
        os.close(fd)
    if len(text.encode()) > 1 << 16:
        return [], "it is longer than 64 KiB"
    return [line.split("#")[0].strip() for line in text.split("\n")], ""   # only a newline ends a comment


def unified(title=""):
    """Why the serial loop may not run for this repository, or "". On a host with the unified controller
    (its marker exists, a broken link included) the loop runs only for the repositories whose folder name
    the owner wrote into ~/.config/claude-build/serial-engine, and never a routed start, which is the
    controller's own. Both engines hold the same .build/lock while they run. A build session can neither
    read nor write that file."""
    home = Path.home()
    if not os.path.lexists(home / MARKER):
        return ""
    names, ignored = owner_list(home / ENGINE)
    if ignored:
        return (f"This host uses the unified controller, and the owner's list ~/{ENGINE} does not count: "
                f"{ignored}.")
    if NAME not in names:
        return (f"This host uses the unified controller, and {NAME} is not listed in ~/{ENGINE}, which only "
                "the owner writes. Inspect the milestone with sekond-build --report.")
    if title.startswith("ship-kit-v3-"):
        return "This host uses the unified controller: a routed start is the controller's, also for a listed repository."
    return ""


def busy():
    """Whether a build holds this checkout right now: a serial run, or the controller, which takes the same
    .build/lock. The command line asks before the unit is started, because a start that is refused leaves
    the unit failed. prepare() itself must not ask: the routed client calls it with the lock in its hand."""
    import fcntl
    try:
        with (ROOT / ".build/lock").open("rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except FileNotFoundError:
        return False
    except BlockingIOError:
        return True
    return False


def validate_private_child(unit, checkout):
    # MainPID belongs to the host. The root-installed init is namespace PID 1 and
    # forks the loop first. Later orphans can also have PPID 1, but not PID 2.
    main_pid = unit.get("MainPID", "")
    if (not re.fullmatch("[1-9][0-9]*", main_pid) or main_pid == "1"
            or os.getpid() != 2 or os.getppid() != 1):
        raise ValueError("expected the first child of the private build init")
    group = unit.get("ControlGroup", "")
    if (not group.startswith("/") or group == "/"
            or (PROC / "self/cgroup").read_bytes() != f"0::{group}\n".encode()):
        raise ValueError("serial loop outside the unit's cgroup v2 path")
    if len(sys.argv) != 2 or not sys.argv[1]:
        raise ValueError("expected one milestone title")
    script = checkout / "scripts/build_serial.py"
    child = b"\0".join((b"/usr/bin/python3", os.fsencode(script), os.fsencode(sys.argv[1]), b""))
    parent = b"/usr/bin/python3\0/usr/local/libexec/claude-build-init\0" + child
    if (PROC / "1/cmdline").read_bytes() != parent or (PROC / "self/cmdline").read_bytes() != child:
        raise ValueError("unexpected build init or serial loop command")


def env_path(account):
    return Path(account.pw_dir) / ".config/claude-build" / (NAME + ".env")


def validate(account, unit, *, uid=None, checkout=None, owner=None, invocation=None):
    """Require the existing root-managed owner unit, including its effective restrictions."""
    home = Path(account.pw_dir)
    expected = home / "repos" / NAME
    if (not account.pw_uid or not account.pw_gid or not home.is_absolute()
            or home == Path(home.anchor) or ".." in home.parts):
        raise ValueError("invalid checkout owner")
    required = dict(LoadState="loaded", NeedDaemonReload="no", User=account.pw_name, Group="",
                    WorkingDirectory=str(expected), SupplementaryGroups="", Restart="no",
                    NoNewPrivileges="yes", Type="exec", PrivatePIDs="yes", PrivateTmp="yes",
                    FragmentPath=TEMPLATE.as_posix(), KillMode="control-group",
                    EnvironmentFiles=f"{env_path(account)} (ignore_errors=no)")
    for field, value in required.items():
        if unit.get(field) != value:
            raise ValueError(f"{UNIT} needs {field}={value}")
    for field in ("MemoryMax", "TasksMax", "MemorySwapMax"):
        if not re.fullmatch(r"[1-9][0-9]*", unit.get(field, "")):
            raise ValueError(f"expected a finite {field}")
    paths = {
        "ReadOnlyPaths": {f"{home}/repos/claude-config", f"-{home}/.config/systemd"},
        "InaccessiblePaths": {"/run/docker.sock", "-/run/containerd", "-/run/lxd-installer.socket",
                              "-/var/snap/lxd/common/lxd", f"{home}/server", f"/run/user/{account.pw_uid}",
                              f"-{home}/.ssh", f"-{home}/.orca", f"-{home}/.orca-remote"},
    }
    for field, protected in paths.items():
        if not protected.issubset(unit.get(field, "").split()):
            raise ValueError(f"missing protections in {field}")
    command = ("{ path=/usr/bin/python3 ; argv[]=/usr/bin/python3 " + INIT.as_posix() +
               " /usr/bin/python3 " + str(expected / "scripts/build_serial.py") +
               " ${MILESTONE} ; ignore_errors=no ; ")
    if not unit.get("ExecStart", "").startswith(command):
        raise ValueError("unexpected build command")
    if uid is None:
        if unit.get("ActiveState") not in {"inactive", "failed"}:
            raise ValueError(f"{UNIT} is busy or its state is unknown")
        return
    if uid != account.pw_uid or owner != uid or checkout != expected:
        raise ValueError("wrong runtime identity or checkout")
    if (unit.get("ActiveState") not in {"activating", "active"} or
            not re.fullmatch("[0-9a-f]{32}", invocation or "")
            or unit.get("InvocationID") != invocation):
        raise ValueError("expected the current service invocation")
    validate_private_child(unit, expected)


def check_legacy(uid):
    result = subprocess.run(["/usr/bin/systemctl", "--user", "is-active", UNIT,
                             f"claude-build-serial-{NAME}.service"],
                            capture_output=True, text=True, timeout=15,
                            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C", "XDG_RUNTIME_DIR": f"/run/user/{uid}"})
    if (result.returncode not in {3, 4} or result.stderr
            or result.stdout.splitlines() != ["inactive", "inactive"]):
        raise ValueError("legacy user services must be confirmed inactive")


def check(runtime=False):
    import pwd
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+", NAME) or NAME in {".", ".."}:
        raise ValueError("invalid unit instance")
    uid = os.getuid()
    account = pwd.getpwuid(uid)
    if (not uid or uid != os.geteuid() or Path.cwd() != ROOT
            or ROOT != Path(account.pw_dir) / "repos" / NAME):
        raise ValueError("run in the owner's main checkout")
    for path in (ROOT, ROOT / ".git"):
        if path.is_symlink() or not path.is_dir() or path.stat().st_uid != uid:
            raise ValueError("expected owner checkout and git metadata")
    for path in (TEMPLATE, INIT):
        if (path.resolve() != path or not path.is_file() or path.stat().st_uid
                or path.stat().st_mode & 0o022):
            raise ValueError(f"untrusted system file {path}")
    actual = {}
    if runtime:
        actual = dict(uid=uid, checkout=ROOT, owner=ROOT.stat().st_uid, invocation=os.getenv("INVOCATION_ID"))
    else:
        check_legacy(uid)
    props = ("LoadState,NeedDaemonReload,ActiveState,User,Group,SupplementaryGroups,Restart,WorkingDirectory,"
             "NoNewPrivileges,MainPID,InvocationID,PrivatePIDs,Type,ControlGroup,KillMode,PrivateTmp,"
             "FragmentPath,ExecStart,EnvironmentFiles,TasksMax,MemoryMax,MemorySwapMax,ReadOnlyPaths,InaccessiblePaths")
    result = subprocess.run(["/usr/bin/systemctl", "--system", "show", "--all", "--property=" + props, UNIT],
                            capture_output=True, text=True, timeout=15, check=True,
                            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
    validate(account, dict(line.split("=", 1) for line in result.stdout.splitlines()), **actual)
    return account


def require_reconciled():
    if os.path.lexists(ROOT / ".build/pending-run"):
        raise ValueError("reconcile the interrupted run before preparing another one")


def role_worktree(request):
    """Recheck the active service and the controller's linked checkout for a routed role."""
    check(runtime=True)
    work = ROOT / ".claude/worktrees/build"
    marker = work / ".git"
    if (request["repo"] != "@@REPO@@" or work.resolve(strict=True) != work
            or marker.is_symlink() or not marker.is_file() or marker.stat().st_size > 4096):
        raise ValueError("unexpected role workspace")
    # Do not let a worktree point git at an unrelated checkout or its config.
    prefix = f"gitdir: {ROOT / '.git/worktrees'}/"
    link = marker.read_text(encoding="utf-8").rstrip("\n")
    if not link.startswith(prefix) or not re.fullmatch(r"build[0-9]*", link[len(prefix):]):
        raise ValueError("unexpected worktree metadata")
    admin = Path(link[len("gitdir: "):])
    if (admin.resolve(strict=True) != admin or (admin / "gitdir").read_text().strip() != str(marker)
            or (admin / "commondir").read_text().strip() != "../.."):
        raise ValueError("unexpected worktree binding")
    head = subprocess.run(["/usr/bin/git", "--no-replace-objects", "rev-parse", "--verify", "HEAD"],
                          cwd=work, capture_output=True, timeout=5, check=True,
                          env={"PATH": "/usr/bin:/bin", "LC_ALL": "C", "GIT_CONFIG_NOSYSTEM": "1",
                               "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_NO_LAZY_FETCH": "1"})
    if head.stdout != (request["head"] + "\n").encode():
        raise ValueError("stale role head")
    return work


def prepare(title, worker=None):
    if unified(title):
        raise ValueError(unified(title))
    if (not title or title != title.strip() or title.startswith("-") or not title.isprintable()
            or '"' in title or "\\" in title):
        raise ValueError("invalid milestone title")
    if worker not in (None, "claude", "codex"):
        raise ValueError("the worker's provider is claude or codex")
    require_reconciled()
    account = check()
    path = env_path(account)
    for directory in (path.parent.parent, path.parent):
        if directory.is_symlink() or directory.resolve() != directory:
            raise ValueError("unexpected configuration path")
        directory.mkdir(mode=0o700, exist_ok=True)
        if directory.stat().st_uid != account.pw_uid:
            raise ValueError("expected owner configuration directory")
    existing = os.path.lexists(path)
    if existing and (path.is_symlink() or not path.is_file() or path.stat().st_uid != account.pw_uid
                     or path.stat().st_size > 4096
                     or not re.fullmatch(r'(#[^\r\n]*\n)*MILESTONE=[^\r\n]*\n?(BUILD_WORKER=(claude|codex)\n)?',
                                          path.read_text(encoding="utf-8"))):       # `#`: the controller's note
        raise ValueError("expected an owner-managed milestone file")
    out = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    temp = Path(out.name)
    try:
        with out:
            out.write((f'MILESTONE="{title}"\n' + (f"BUILD_WORKER={worker}\n" if worker else "")).encode())
        if existing:
            temp.replace(path)
        else:
            os.link(temp, path)  # Fail if someone else just prepared the first run.
    finally:
        temp.unlink(missing_ok=True)


def require_service():
    try:
        check(runtime=True)
    except (ImportError, OSError, KeyError, ValueError, subprocess.SubprocessError) as error:
        print(f"build isolation unavailable: {error}", file=sys.stderr)
        sys.exit(6)


@contextmanager
def locked(state):
    import fcntl
    state.mkdir(exist_ok=True)
    with (state / "lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True


def record_run(root, repo, run_id, milestone=None, tracking=None):
    """Replace the previous attempt before the first GitHub read, even if this start fails."""
    current = root / ".build/current-run.json"
    temp = current.with_suffix(f".{run_id}.tmp")
    with temp.open("x", encoding="utf-8") as out:
        json.dump(dict(repo=repo, run_id=run_id, invocation_id=os.getenv("INVOCATION_ID"),
                       milestone=milestone, tracking=tracking), out)
    temp.replace(current)


@contextmanager
def attempt(state, run_id):
    """Hold the repository lock outside this context. Leave evidence on abnormal termination."""
    marker = state / "pending-run"
    try:
        stream = marker.open("x", encoding="ascii")
    except FileExistsError:
        raise ValueError("interrupted build: reconcile .build/pending-run before retrying") from None
    with stream:
        stream.write(run_id + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    yield
    reconcile(state, run_id)


def reconcile(state, run_id):
    marker = state / "pending-run"
    if (not re.fullmatch("[0-9a-f]{32}", run_id) or marker.is_symlink()
            or marker.read_text(encoding="ascii").strip() != run_id):
        raise ValueError("interrupted run ID mismatch")
    marker.unlink()


def main(args):
    if args == ["check"]:
        require_reconciled()
        account = check()
        print(f"{UNIT} configured for checkout owner {account.pw_name}.")
    elif args == ["engine"]:
        print("unified" if unified() else "serial")
        print(unified(), file=sys.stderr, end="\n" if unified() else "")
    elif len(args) in (2, 3) and args[0] == "prepare":
        if not unified(args[1]) and busy():       # the engine's refusal first: it says more
            raise ValueError("another build holds this checkout (.build/lock): a serial run or the unified "
                             "controller. Start nothing until it has ended")
        prepare(*args[1:])
    elif len(args) == 2 and args[0] == "reconcile":
        state = ROOT / ".build"
        with locked(state) as acquired:
            if not acquired:
                raise ValueError("another build is active")
            reconcile(state, args[1])
    else:
        raise ValueError("expected check, engine, prepare <title> [claude|codex] or reconcile <interrupted-run-id>")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (ImportError, OSError, KeyError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"Build isolation unavailable: {error}")
