#!/usr/bin/env python3
"""File access for everything that runs worker-written content: provider sessions, configured checks
and git in the build checkout. The loop computes an allow-list (`plan`), this file applies it with
Landlock and then runs the command (`command`). Unprivileged, kernel-enforced, inherited by every child.

Writable: the build checkout (a repository of its own, .claude/worktrees/serial), the build's own caches
and temp folders (~/.cache/claude-build/<repo>), the session's provider folder, /tmp, /proc, /dev/shm and
six device files. Read-only: the system, installed tools, the main checkout's .git, the owner's git settings.
Nothing else can be opened: the GitHub login (~/.config/gh), the main checkout's files (its .env), other
repositories, the owner's shell start-up files, caches, Claude and Codex folders, memory and terminals.
No rule lies below a writable folder, so nothing a session does can move a rule (`settle`).

Landlock decides what a process opens. It does not cover chmod, chown, stat or connecting to a unix
socket, and this file restricts no network: docs/build-credentials.md says what that leaves.

A command does not outlive its run: this file stays as its parent, adopts every process the command
leaves behind, and stops and kills them all when the command ends (`sweep`). The loop does the same for
whatever outlived a killed run.
"""
import ctypes
import json
import os
import signal
import stat
import sys
import time
from pathlib import Path

EXECUTE, WRITE, READ, READ_DIR, REMOVE_DIR, REMOVE_FILE, MAKE_CHAR, MAKE_DIR, MAKE_REG, MAKE_SOCK, \
    MAKE_FIFO, MAKE_BLOCK, MAKE_SYM, REFER, TRUNCATE, IOCTL_DEV = (1 << bit for bit in range(16))
RO = EXECUTE | READ | READ_DIR
RW = (1 << 16) - 1 - MAKE_CHAR - MAKE_BLOCK
ON_FILE = EXECUTE | WRITE | READ | TRUNCATE | IOCTL_DEV
MODES = {"ro": RO, "rw": RW}
MIN_ABI = 3                                    # truncate is mediated from ABI 3 (Linux 6.2)
SYSTEM_RO = ("/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/etc", "/opt", "/var", "/snap", "/sys", "/run")
SYSTEM_RW = ("/proc", "/tmp", "/dev/shm")
# Device files by name, never /dev as a folder: /dev/pts holds the owner's open terminals, which a session
# could read and type into. A session therefore has no pseudo-terminals of its own either.
DEVICES = ("/dev/null", "/dev/zero", "/dev/full", "/dev/random", "/dev/urandom", "/dev/tty")
# Installed tools and the owner's git settings: a name with * is every match. Not ~/.local as a whole, whose
# share and state folders hold other applications' data, and no file a tool stores a login in: not ~/.npmrc,
# pip's or uv's settings, ~/.config/git/credentials, ~/.cargo/credentials.toml or uv's credentials folder.
# A project that needs one of them names it in build.boundary_read. docs/build-credentials.md lists these.
HOME_RO = (".local/bin", ".local/lib", ".local/node*", ".local/share/uv/python", ".local/share/uv/tools",
           ".local/share/claude", ".local/share/pnpm", ".npm-global", ".nvm", ".cargo/bin", ".rustup", ".pyenv",
           ".bun", "go", ".cache/ms-playwright", ".gitconfig", ".gitignore_global", ".config/git/config",
           ".config/git/ignore", ".config/git/attributes", ".agents", "claude-config/home")


def abi():
    """The kernel's Landlock version, 0 when it has none."""
    try:
        return max(0, ctypes.CDLL(None, use_errno=True).syscall(444, 0, 0, 1))
    except OSError:
        return 0


def space(home, root):
    """The build's own caches and temp folders for one repository. The owner's ~/.cache, ~/.npm and temp
    folders hold what the owner's own tools run later, so no session writes there."""
    return Path(home) / ".cache/claude-build" / Path(root).name


def settle(rows):
    """`rows` without those below a read-write row. Whoever writes a folder can replace what is in it with
    a link, and a rule is opened through links: such a rule would then cover the link's target. The row
    adds nothing either, because its parent already allows more."""
    writable = [Path(path) for path, mode in rows if mode == "rw"]
    return list(dict.fromkeys((path, mode) for path, mode in rows
                              if not any(folder in Path(path).parents for folder in writable)))


def plan(root, wt, home, config, extra=(), hidden=()):
    """[(path, "ro" | "rw")] for one command. `extra` are the rows of a session's provider folder, `hidden`
    the entries of HOME_RO its provider must not see."""
    rows = [(p, "ro") for p in SYSTEM_RO] + [(p, "rw") for p in SYSTEM_RW + DEVICES]
    rows += [(p, "ro") for p in {sys.prefix, sys.base_prefix}]
    rows += [(str(path), "ro") for name in HOME_RO if name not in hidden
             for path in (sorted(home.glob(name)) if "*" in name else [home / name])]
    rows += [(str(root / ".git"), "ro"), (str(root / ".build/shim"), "ro"), (str(wt), "rw")]
    rows += [(str(space(home, root)), "rw"), *extra]
    for key, mode in (("boundary_read", "ro"), ("boundary_write", "rw")):
        for more in config.get(key) or []:
            path = Path(os.path.expanduser(str(more)))
            if not path.is_absolute() or ".." in path.parts:
                raise ValueError(f"build.{key} needs absolute paths: {more}")
            rows.append((str(path), mode))
    return settle(rows)


# This file is started by the system's Python, which starts in any environment. The loop's own may be one
# that needs variables (a library path) which the environment of a session does not carry.
PYTHON = "/usr/bin/python3" if os.access("/usr/bin/python3", os.X_OK) else sys.executable


def command(rows, argv):
    """The argv that runs `argv` inside `rows`."""
    return [PYTHON, str(Path(__file__).resolve()), json.dumps(rows), "--", *argv]


def apply(rows):
    lib = ctypes.CDLL(None, use_errno=True)

    def checked(result):
        if result < 0:
            raise OSError(ctypes.get_errno(), "Landlock: " + os.strerror(ctypes.get_errno()))
        return result

    version = abi()
    if version < MIN_ABI:
        raise OSError(f"Landlock ABI {MIN_ABI} or newer is required (this kernel has {version})")
    handled = (1 << 16) - 1 if version >= 5 else (1 << 15) - 1
    scoped = 3 if version >= 6 else 0             # no signals and no abstract sockets to processes outside
    attr = (ctypes.c_uint64 * 3)(handled, 0, scoped)
    ruleset = checked(lib.syscall(444, ctypes.byref(attr), ctypes.sizeof(attr), 0))
    for path, mode in rows:
        try:
            fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
        except (FileNotFoundError, NotADirectoryError):
            continue                              # a tool that is not installed, a file not yet written
        try:
            mask = MODES[mode] & handled
            if not stat.S_ISDIR(os.fstat(fd).st_mode):
                mask &= ON_FILE
            rule = (ctypes.c_uint64 * 2)(mask, fd)
            checked(lib.syscall(445, ruleset, 1, ctypes.byref(rule), 0))
        finally:
            os.close(fd)
    checked(lib.prctl(38, 1, 0, 0, 0))            # PR_SET_NO_NEW_PRIVS
    checked(lib.syscall(446, ruleset, 0))
    os.close(ruleset)


def adopt():
    """Processes that lose their parent below this one become this one's children (a child subreaper)."""
    if ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0):
        raise OSError(ctypes.get_errno(), "PR_SET_CHILD_SUBREAPER: " + os.strerror(ctypes.get_errno()))


def _children(pid):
    """The children of every thread of `pid`, None where the kernel does not list them."""
    found = set()
    try:
        for task in os.listdir(f"/proc/{pid}/task"):
            with open(f"/proc/{pid}/task/{task}/children", encoding="ascii") as record:
                found.update(int(word) for word in record.read().split())
    except FileNotFoundError:
        return None if pid == os.getpid() else found       # no such file on this kernel; else gone meanwhile
    except (OSError, ValueError):
        pass
    return found


def descendants():
    """The pids of every process below this one. From the kernel's list of each process's children, which
    costs nothing when there are none; from every process's parent where the kernel has no such list."""
    found, more = set(), _children(os.getpid())
    if more is None:
        parents = {}
        for name in os.listdir("/proc"):
            if name.isdigit():
                try:
                    with open(f"/proc/{name}/stat", encoding="utf-8", errors="replace") as record:
                        parents[int(name)] = int(record.read().rsplit(")", 1)[1].split()[1])
                except (OSError, IndexError, ValueError):
                    continue                      # gone meanwhile
        more = {pid for pid, parent in parents.items() if parent == os.getpid()}
        while more:
            found |= more
            more = {pid for pid, parent in parents.items() if parent in found} - found
        return found
    while more:
        found |= more
        more = set().union(*(_children(pid) for pid in more)) - found
    return found


def sweep(limit=10.0):
    """End every process below this one: [] when none is left, else the pids still there after `limit`
    seconds. They are stopped first, round after round until a round finds no new one, so that none can
    start another while the rest are being found. Then all are killed and reaped by pid. Needs `adopt`:
    without it a process whose parent ended is no longer below this one."""
    deadline, stopped = time.monotonic() + limit, set()

    def send(pids, sign):
        for pid in pids:
            try:
                os.kill(pid, sign)
            except OSError:
                pass

    while True:
        fresh = descendants() - stopped
        send(fresh, signal.SIGSTOP)
        stopped |= fresh
        if not fresh or time.monotonic() > deadline:
            break
    while True:
        left = descendants()
        send(left, signal.SIGKILL)
        for pid in left:
            try:
                os.waitpid(pid, os.WNOHANG)
            except OSError:                       # not this one's child yet: its parent is reaped first
                pass
        if not left or time.monotonic() > deadline:
            return sorted(left)
        time.sleep(0.01)


def supervise(rows, argv):
    """Run `argv` inside `rows` as a child and return how it ended, after everything it started is gone."""
    adopt()
    child = os.fork()
    if child == 0:
        try:
            ctypes.CDLL(None).prctl(1, signal.SIGKILL, 0, 0, 0)     # PR_SET_PDEATHSIG: never without its parent
            apply(rows)
        except (OSError, ValueError, KeyError, TypeError) as error:
            os.write(2, f"build boundary unavailable: {error}\n".encode())
            os._exit(126)
        try:
            os.execvp(argv[0], argv)
        except OSError as error:
            os.write(2, f"{argv[0]}: {error}\n".encode())
            os._exit(127)
    status = None
    while status is None:
        try:
            pid, ended = os.waitpid(-1, 0)        # also reaps what this process adopted meanwhile
        except ChildProcessError:
            break
        if pid == child:
            status = ended
    sweep()
    return status


if __name__ == "__main__":
    if len(sys.argv) < 4 or sys.argv[2] != "--":
        sys.exit("usage: build_boundary.py '<json rows>' -- command [argument ...]")
    try:
        result = supervise(json.loads(sys.argv[1]), sys.argv[3:])
    except (OSError, ValueError) as error:
        sys.exit(f"build boundary unavailable: {error}")
    if result is None:
        sys.exit(1)
    if os.WIFSIGNALED(result):                    # end the way the command ended, for whoever reads the status
        try:
            signal.signal(os.WTERMSIG(result), signal.SIG_DFL)
        except (OSError, ValueError):             # SIGKILL has no handler to reset
            pass
        os.kill(os.getpid(), os.WTERMSIG(result))
        sys.exit(128 + os.WTERMSIG(result))
    sys.exit(os.WEXITSTATUS(result))
