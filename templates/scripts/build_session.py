"""What a build session gets: a checkout of its own, the boundary around it, an environment without the
owner's logins, a provider folder of its own (build_home.py) and GitHub through the loop's filter
(build_broker.py). `loop` is the build_serial module."""
import importlib.util
import os
import re
import shlex
from pathlib import Path


def _helper(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


boundary, broker, homes = _helper("build_boundary"), _helper("build_broker"), _helper("build_home")
# The checkout's view of GitHub is the main checkout's: its remote-tracking branches and the approval refs.
CLONE = r"""set -e
[ -d .git ] || git init -q
mkdir -p .git/objects/info
printf '%s\n' "$1/.git/objects" > .git/objects/info/alternates
git config remote.origin.url "$1"
git config --unset-all remote.origin.fetch || true
git config --add remote.origin.fetch '+refs/remotes/origin/*:refs/remotes/origin/*'
git config --add remote.origin.fetch '+refs/ship-kit/approved/*:refs/ship-kit/approved/*'
git config remote.origin.tagOpt --no-tags
git fetch -q --prune origin
"""
UNLOCK = 'lock=$(git rev-parse --git-path index.lock) && [ -e "$lock" ] && rm -f -- "$lock" && echo removed'
SCRATCH = ("tmp", "claude-tmp", "cache", "npm")


def space(loop):
    return boundary.space(Path.home(), loop.ROOT)


def scratch(loop):
    """Temp folders and caches of the build's own: the owner's are not a session's to write."""
    root = space(loop)
    out = {"TMPDIR": str(root / "tmp"), "CLAUDE_CODE_TMPDIR": str(root / "claude-tmp"),
           "XDG_CACHE_HOME": str(root / "cache"), "npm_config_cache": str(root / "npm")}
    browsers = Path.home() / ".cache/ms-playwright"       # installed by the owner, read-only here
    return out | ({"PLAYWRIGHT_BROWSERS_PATH": str(browsers)} if browsers.is_dir() else {})


def clone(loop):
    """The build checkout: a repository of its own that borrows the main checkout's objects and mirrors
    its view of GitHub. A session writes its commits, refs, config and hooks there and nowhere in the main
    checkout's .git, so the git that carries the owner's login never opens a path a session can write.
    Everything here runs inside the boundary but the creation of the two empty folders. A checkout that
    git can no longer use (a session can break its own) is emptied and made again, once."""
    loop.WT.mkdir(parents=True, exist_ok=True)
    space(loop).mkdir(parents=True, exist_ok=True, mode=0o700)
    loop.sh(loop.confined(["/bin/sh", "-c", "mkdir -p " + " ".join(SCRATCH)]), cwd=space(loop),
            env=loop.inside(), shown=["mkdir", "-p", *SCRATCH])
    for last in (False, True):
        out = loop.sh(loop.confined(["/bin/sh", "-c", CLONE, "clone", str(loop.ROOT)]), cwd=loop.WT, check=last,
                      env=loop.inside(), timeout=loop.FETCH_TIMEOUT, shown=["git", "fetch", "(build checkout)"])
        if not out.returncode:
            return
        loop.log(f"the build checkout is unusable ({out.stderr.strip()[-200:]}); making it again")
        loop.sh(loop.confined(["find", ".", "-mindepth", "1", "-delete"]), cwd=loop.WT, check=False,
                env=loop.inside(), timeout=loop.FETCH_TIMEOUT, shown=["find", str(loop.WT), "-delete"])


def unlock(loop):
    """Remove a stale index.lock, inside the boundary: its path is whatever the checkout says it is."""
    out = loop.sh(loop.confined(["/bin/sh", "-c", UNLOCK]), cwd=loop.WT, env=loop.inside(), check=False,
                  shown=["rm", "-f", "index.lock"])
    return "removed" in out.stdout


def take(loop, n):
    """The checkout's commit, brought into the main checkout the way git takes commits from a stranger:
    a confined `git upload-pack` reads the checkout, the loop's git receives a pack over a pipe and checks
    every object. Returns the commit ID, or "" when there is none to take."""
    ref = f"refs/ship-kit/session/issue-{n}"
    serve = shlex.join(loop.confined(["git", "upload-pack"]))
    got = loop.sh(["git", "-c", "fetch.fsckObjects=true", "fetch", "-q", "--no-tags", "--no-write-fetch-head",
                   "--no-recurse-submodules",
                   f"--upload-pack={serve}", str(loop.WT), f"+HEAD:{ref}"], check=False,
                  timeout=loop.FETCH_TIMEOUT, shown=["git", "fetch", str(loop.WT), f"+HEAD:{ref}"])
    head = loop.sh(["git", "rev-parse", "--verify", "-q", f"{ref}^{{commit}}"], check=False).stdout.strip()
    return head if not got.returncode and re.fullmatch("[0-9a-f]{40,64}", head) else ""


def migrate(loop):
    """An older kit made the build folder a linked worktree, whose refs, logs and objects are the main
    checkout's. Remove it once, before any session of this run: the folder is made again as a checkout."""
    if not (loop.ROOT / ".git/worktrees/build").exists():
        return ""
    out = loop.sh(["git", "worktree", "remove", "--force", str(loop.WT)], check=False)
    loop.sh(["git", "worktree", "prune"], check=False)
    if (loop.ROOT / ".git/worktrees/build").exists() or (loop.WT / ".git").is_file():
        return (f"the build folder {loop.WT} is still a linked worktree of an older kit and could not be "
                f"removed ({(out.stderr or out.stdout).strip()[-200:]}). Remove it with "
                f"`git worktree remove --force {loop.WT}` and start again.")
    return ""


def dotenv(root):
    """The main checkout's .env (KEY=value, `export KEY=value`, quotes, # comments), read, never executed;
    {} when there is none."""
    out = {}
    try:
        lines = (root / ".env").read_text(errors="replace").splitlines()
    except OSError:
        return out
    for line in (line.strip() for line in lines):
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.removeprefix("export ").split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        out[key.strip()] = value
    return out


def served(loop, kind, n, review=None):
    """The session's GitHub: the filter's list for its role, carried out by the loop with the owner's login."""
    def call_gh(argv, stdin):
        watch = float(loop.CONFIG.get("serial_check_wait_min", 30)) * 60 if "--watch" in argv else None
        out = loop.sh(["gh", *argv], check=False, stdin=stdin, timeout=watch)
        return out.returncode, out.stdout, out.stderr

    def push(issue):
        if loop.git("rev-parse", "--abbrev-ref", "HEAD", check=False).stdout.strip() != f"issue-{issue}":
            return 1, "", f"ship-kit build: the checkout is not on issue-{issue}; nothing was pushed.\n"
        try:
            out = loop.publish(issue)
        except loop.Blocked as error:
            return 1, "", f"ship-kit build: {error}; nothing was pushed.\n"
        return out.returncode, out.stdout, out.stderr

    def fetch():
        out = loop.sh(["git", "fetch", "-q", "--prune", "origin"], check=False, timeout=loop.FETCH_TIMEOUT)
        return out.returncode, out.stdout, out.stderr

    policy = broker.Policy(loop.REPO, loop.INTEGRATION, n, kind, pr=review.target["number"] if review else None,
                           protected=loop.approved, pr_number=lambda: (loop.pr_for(n) or {}).get("number"))
    return broker.Broker(loop.SHIM / "broker.sock", policy, call_gh, push, fetch, loop.ROOT / ".build" / "broker")


def home(loop):
    """Claude Code's folder for one session (build_home.py)."""
    return homes.Home(loop.ROOT / ".build" / "home", Path.home(), temp=space(loop) / "claude-tmp")


def env(loop, kind):
    """No GitHub login and nothing of the owner's to write: gh and git push are the loop's filter."""
    out = loop.inside(inputs=kind == "worker")
    out["PATH"] = f"{loop.SHIM}{os.pathsep}{out.get('PATH', '')}"
    out["SHIP_KIT_BROKER"] = str(loop.SHIM / "broker.sock")
    return out


def problem(loop):
    """Why no session can be confined on this machine, or "". Installs the sessions' gh and git."""
    if boundary.abi() < boundary.MIN_ABI:
        return (f"this kernel has Landlock ABI {boundary.abi()}, the build boundary needs {boundary.MIN_ABI} "
                "(Linux 6.2 with the landlock security module). Without it a session would hold the owner's "
                "GitHub login.")
    origin = loop.sh(["git", "remote", "get-url", "origin"], check=False).stdout.strip()
    if re.match(r"https?://[^/@]+@", origin):
        return ("the origin URL in .git/config carries a login, which every session could read. "
                "Use a credential helper.")
    try:
        boundary.plan(loop.ROOT, loop.WT, Path.home(), loop.CONFIG)
        broker.install(loop.SHIM)
        homes.sweep(loop.ROOT / ".build" / "home")
    except (OSError, ValueError) as error:
        return f"the build boundary cannot be prepared ({error})"
    return migrate(loop)
