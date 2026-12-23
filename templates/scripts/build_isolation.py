#!/usr/bin/env python3
"""Check the dedicated build service before launch and again inside its serial loop."""
import json
import os
import re
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

NAME = "@@REPO@@".split("/")[-1]
ACCOUNT = "claude-build"
ROOT = Path(__file__).resolve().parents[1]
UNIT = f"claude-build-serial@{NAME}.service"
PROC = Path("/proc")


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


def validate(account, groups, unit, *, uid=None, checkout=None, owner=None, invocation=None):
    """Check effective systemd properties. Missing fields are failures, including empty lists."""
    if account.pw_name != ACCOUNT or not account.pw_uid or not account.pw_gid or groups != {ACCOUNT}:
        raise ValueError(f"{ACCOUNT} must have only its private group")
    home = Path(account.pw_dir)
    expected = home / "repos" / NAME
    if not home.is_absolute() or home == Path(home.anchor) or ".." in home.parts:
        raise ValueError("invalid build account home")
    required = dict(LoadState="loaded", NeedDaemonReload="no", User=ACCOUNT, Group=ACCOUNT,
                    WorkingDirectory=str(expected), SupplementaryGroups="", Restart="no",
                    NoNewPrivileges="yes", CapabilityBoundingSet="")
    private = unit.get("PrivatePIDs", "no")  # Older managers omit the property.
    if private == "yes":
        required["Type"] = "exec"
    elif private != "no":
        raise ValueError("unknown PrivatePIDs mode")
    for field, value in required.items():
        if unit.get(field) != value:
            raise ValueError(f"{UNIT} needs {field}={value}")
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
    if private == "yes":
        validate_private_child(unit, expected)
    elif unit.get("MainPID") != str(os.getpid()):
        raise ValueError("the loop must be the main process of the current service invocation")


def check(runtime=False):
    import grp
    import pwd
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+", NAME) or NAME in {".", ".."}:
        raise ValueError("invalid unit instance")
    account = pwd.getpwnam(ACCOUNT)
    gids = set(os.getgrouplist(ACCOUNT, account.pw_gid))
    actual = {}
    if runtime:
        gids.update([*os.getgroups(), os.getegid(), os.getgid()])
        if os.getuid() != os.geteuid() or Path.cwd() != ROOT or not (ROOT / ".git").is_dir():
            raise ValueError("expected a dedicated clone in the service working directory")
        if (ROOT / ".git").is_symlink() or (ROOT / ".git").stat().st_uid != account.pw_uid:
            raise ValueError("expected private git metadata")
        actual = dict(uid=os.geteuid(), checkout=ROOT, owner=ROOT.stat().st_uid,
                      invocation=os.getenv("INVOCATION_ID"))
    props = "LoadState,NeedDaemonReload,ActiveState,User,Group,SupplementaryGroups,Restart,WorkingDirectory," \
            "NoNewPrivileges,CapabilityBoundingSet,MainPID,InvocationID,PrivatePIDs,Type,ControlGroup"
    result = subprocess.run(["/usr/bin/systemctl", "--system", "show", "--all", "--property=" + props, UNIT],
                            capture_output=True, text=True, timeout=15, check=True,
                            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
    unit = dict(line.split("=", 1) for line in result.stdout.splitlines())
    validate(account, {grp.getgrgid(g).gr_name for g in gids}, unit, **actual)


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
        check()
        print(f"{UNIT} configured for {ACCOUNT}. Verify the approved plan in its dedicated clone.")
    elif len(args) == 2 and args[0] == "reconcile":
        state = ROOT / ".build"
        with locked(state) as acquired:
            if not acquired:
                raise ValueError("another build is active")
            reconcile(state, args[1])
    else:
        raise ValueError("expected check or reconcile <interrupted-run-id>")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (ImportError, OSError, KeyError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"Build isolation unavailable: {error}")
