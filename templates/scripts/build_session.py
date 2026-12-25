"""What a build session gets: the boundary around it, an environment without the owner's logins, and
GitHub through the loop's filter (build_broker.py). `loop` is the build_serial module."""
import importlib.util
import os
import re
from pathlib import Path


def _helper(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


boundary, broker = _helper("build_boundary"), _helper("build_broker")


def served(loop, kind, n, review=None):
    """The session's GitHub: the filter's list for its role, carried out by the loop with the owner's login."""
    def call_gh(argv, stdin):
        watch = float(loop.CONFIG.get("serial_check_wait_min", 30)) * 60 if "--watch" in argv else None
        out = loop.sh(["gh", *argv], check=False, stdin=stdin, timeout=watch)
        return out.returncode, out.stdout, out.stderr

    def push(issue):
        if loop.git("rev-parse", "--abbrev-ref", "HEAD", check=False).stdout.strip() != f"issue-{issue}":
            return 1, "", f"ship-kit build: the worktree is not on issue-{issue}; nothing was pushed.\n"
        out = loop.publish(issue)
        return out.returncode, out.stdout, out.stderr

    def fetch():
        out = loop.sh(["git", "fetch", "-q", "--prune", "origin"], check=False, timeout=loop.FETCH_TIMEOUT)
        return out.returncode, out.stdout, out.stderr

    policy = broker.Policy(loop.REPO, loop.INTEGRATION, n, kind, pr=review.target["number"] if review else None,
                           protected=loop.approved, pr_number=lambda: (loop.pr_for(n) or {}).get("number"))
    return broker.Broker(loop.SHIM / "broker.sock", policy, call_gh, push, fetch, loop.ROOT / ".build" / "broker")


def env(loop, kind):
    """No GitHub login and no owner configuration: gh and git push are the loop's filter, and Claude Code
    keeps its build state in ~/.claude, apart from the owner's ~/.claude.json."""
    out = loop.child_env(inputs=kind == "worker") | loop.CONFINED_GIT
    out["PATH"] = f"{loop.SHIM}{os.pathsep}{out.get('PATH', '')}"
    out["SHIP_KIT_BROKER"] = str(loop.SHIM / "broker.sock")
    out["CLAUDE_CONFIG_DIR"] = str(Path.home() / ".claude")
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
        state = Path.home() / ".claude" / ".claude.json"   # Claude Code's file in CLAUDE_CONFIG_DIR; it cannot create it
        if state.parent.is_dir() and not state.exists():
            state.write_text("{}")
    except (OSError, ValueError) as error:
        return f"the build boundary cannot be prepared ({error})"
    return ""
