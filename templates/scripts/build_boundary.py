#!/usr/bin/env python3
"""File access for everything that runs worker-written content: provider sessions, configured checks
and git in the build worktree. The loop computes an allow-list (`plan`), this file applies it with
Landlock and then runs the command (`command`). Unprivileged, kernel-enforced, inherited by every child.

Not on the list, so unreadable: the GitHub login (~/.config/gh), the build's own configuration, other
repositories, the main checkout's files (its .env), shell start-up files and the other provider's login.
Read-only: the engine in the main checkout's .git (config, hooks), installed tools and Claude Code's
settings. Network and unix sockets are not restricted here; the system unit hides the owner's sockets.
"""
import ctypes
import json
import os
import re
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
HOME_RO = (".local", ".npm-global", ".gitconfig", ".gitignore_global", ".npmrc", ".agents", "claude-config",
           ".config/git", ".config/uv", ".config/pip", ".nvm", ".cargo", ".rustup", ".pyenv", ".bun", "go")
HOME_RW = (".cache", ".npm")
# What a Claude Code session writes in its configuration directory. Everything else there (settings.json,
# plugins, skills, agents, rules) is read-only: an unconfined session of the owner executes it later.
CLAUDE_RW = {"projects", "session-env", "sessions", "file-history", "cache", "backups", "todos", "tasks",
             "plans", "shell-snapshots", "statsig", "debug", "logs", "telemetry", "ide", "paste-cache",
             "usage-data", "history.jsonl", ".credentials.json", ".claude.json", ".last-cleanup",
             "mcp-needs-auth-cache.json"}
GIT_RW = ("objects", "refs", "logs", "packed-refs", "lfs")


def abi():
    """The kernel's Landlock version, 0 when it has none."""
    try:
        return max(0, ctypes.CDLL(None, use_errno=True).syscall(444, 0, 0, 1))
    except OSError:
        return 0


def _admin(root, wt):
    """The worktree's own directory under .git/worktrees, named by git, never by the worktree's .git file."""
    for entry in sorted((root / ".git/worktrees").glob("build*")):
        try:
            if re.fullmatch(r"build[0-9]*", entry.name) and (entry / "gitdir").read_text().strip() == str(wt / ".git"):
                return entry
        except OSError:
            continue
    return None


def plan(root, wt, home, config, state=(), env=None):
    """[(path, "ro" | "rw")] for one command. `state` names the provider whose login the command needs."""
    env = os.environ if env is None else env
    rows = [(p, "ro") for p in SYSTEM_RO] + [(p, "rw") for p in SYSTEM_RW]
    rows += [(p, "ro") for p in {sys.prefix, sys.base_prefix}]
    rows += [(env[name], "rw") for name in ("TMPDIR", "CLAUDE_CODE_TMPDIR") if env.get(name)]
    rows += [(str(home / name), "ro") for name in HOME_RO] + [(str(home / name), "rw") for name in HOME_RW]
    if "claude" in state:
        try:
            names = sorted(entry.name for entry in os.scandir(home / ".claude"))
        except OSError:
            names = []
        rows += [(str(home / ".claude" / name), "rw" if name in CLAUDE_RW else "ro") for name in names]
    if "codex" in state:
        rows.append((str(home / ".codex"), "rw"))
    rows += [(str(root / ".git"), "ro"), (str(root / ".build/shim"), "ro"), (str(wt), "rw")]
    rows += [(str(root / ".git" / name), "rw") for name in GIT_RW]
    admin = _admin(root, wt)
    if admin:
        rows.append((str(admin), "rw"))
    for key, mode in (("boundary_read", "ro"), ("boundary_write", "rw")):
        for extra in config.get(key) or []:
            path = Path(os.path.expanduser(str(extra)))
            if not path.is_absolute() or ".." in path.parts:
                raise ValueError(f"build.{key} needs absolute paths: {extra}")
            rows.append((str(path), mode))
    return rows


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
