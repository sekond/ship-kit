#!/usr/bin/env python3
"""File access for everything that runs worker-written content: provider sessions, configured checks
and git in the build checkout. The loop computes an allow-list (`plan`), this file applies it with
Landlock and then runs the command (`command`). Unprivileged, kernel-enforced, inherited by every child.

Writable: the build checkout (a repository of its own, .claude/worktrees/build), the build's own caches
and temp folders (~/.cache/claude-build/<repo>), the session's provider folder, /tmp, /dev, /proc.
Read-only: the system, installed tools, the main checkout's .git and the owner's git settings.
Everything else is unreachable: the GitHub login (~/.config/gh), the main checkout's files (its .env),
other repositories, the owner's shell start-up files, caches, Claude and Codex folders and memory.
No rule lies below a writable folder, so nothing a session does can move a rule (`settle`).
Network and unix sockets are not restricted here; the system unit hides the owner's sockets.
"""
import ctypes
import json
import os
import stat
import sys
from pathlib import Path

EXECUTE, WRITE, READ, READ_DIR, REMOVE_DIR, REMOVE_FILE, MAKE_CHAR, MAKE_DIR, MAKE_REG, MAKE_SOCK, \
    MAKE_FIFO, MAKE_BLOCK, MAKE_SYM, REFER, TRUNCATE, IOCTL_DEV = (1 << bit for bit in range(16))
RO = EXECUTE | READ | READ_DIR
RW = (1 << 16) - 1 - MAKE_CHAR - MAKE_BLOCK
ON_FILE = EXECUTE | WRITE | READ | TRUNCATE | IOCTL_DEV
MODES = {"ro": RO, "rw": RW}
MIN_ABI = 3                                    # truncate is mediated from ABI 3 (Linux 6.2)
SYSTEM_RO = ("/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/etc", "/opt", "/var", "/snap", "/sys", "/run")
SYSTEM_RW = ("/proc", "/dev", "/tmp")
# Installed tools and the owner's settings for them: a name with * is every match. Not ~/.local as a whole,
# whose share and state folders hold other applications' data, and no file a tool keeps a login in
# (~/.config/git/credentials, ~/.cargo/credentials.toml). docs/build-credentials.md names every entry.
HOME_RO = (".local/bin", ".local/lib", ".local/node*", ".local/share/uv", ".local/share/claude", ".local/share/pnpm",
           ".npm-global", ".nvm", ".cargo/bin", ".rustup", ".pyenv", ".bun", "go", ".cache/ms-playwright",
           ".gitconfig", ".gitignore_global", ".config/git/config", ".config/git/ignore", ".config/git/attributes",
           ".npmrc", ".config/uv", ".config/pip", ".agents", "claude-config/home")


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


def plan(root, wt, home, config, extra=()):
    """[(path, "ro" | "rw")] for one command. `extra` are the rows of a session's provider folder."""
    rows = [(p, "ro") for p in SYSTEM_RO] + [(p, "rw") for p in SYSTEM_RW]
    rows += [(p, "ro") for p in {sys.prefix, sys.base_prefix}]
    rows += [(str(path), "ro") for name in HOME_RO for path in (sorted(home.glob(name)) if "*" in name else [home / name])]
    rows += [(str(root / ".git"), "ro"), (str(root / ".build/shim"), "ro"), (str(wt), "rw")]
    rows += [(str(space(home, root)), "rw"), *extra]
    for key, mode in (("boundary_read", "ro"), ("boundary_write", "rw")):
        for more in config.get(key) or []:
            path = Path(os.path.expanduser(str(more)))
            if not path.is_absolute() or ".." in path.parts:
                raise ValueError(f"build.{key} needs absolute paths: {more}")
            rows.append((str(path), mode))
    return settle(rows)


def command(rows, argv):
    """The argv that runs `argv` inside `rows`."""
    return [sys.executable, str(Path(__file__).resolve()), json.dumps(rows), "--", *argv]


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


if __name__ == "__main__":
    if len(sys.argv) < 4 or sys.argv[2] != "--":
        sys.exit("usage: build_boundary.py '<json rows>' -- command [argument ...]")
    try:
        apply(json.loads(sys.argv[1]))
    except (OSError, ValueError, KeyError, TypeError) as error:
        sys.exit(f"build boundary unavailable: {error}")
    try:
        os.execvp(sys.argv[3], sys.argv[3:])
    except OSError as error:
        sys.exit(f"build boundary: cannot run {sys.argv[3]}: {error.strerror}")
