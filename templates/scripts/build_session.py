"""What a build session gets: a checkout of its own, the boundary around it, an environment without the
owner's logins, a provider folder of its own (build_home.py) and GitHub through the loop's filter
(build_broker.py). Which provider runs it and how is build_provider.py's. `loop` is the build_serial module."""
import fnmatch
import importlib.util
import json
import os
import re
import secrets
import shlex
import sys
from pathlib import Path


def _helper(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


boundary, broker, homes = _helper("build_boundary"), _helper("build_broker"), _helper("build_home")
provider = _helper("build_provider")
# The build checkout is made anew before every step: its git metadata always ($2 is `keep`: the files stay,
# so installed dependencies survive between a worker's sessions), or everything in it (`empty`: for a
# reviewer and an advisor, who get nothing a worker left but the commit). Its view of GitHub is the main
# checkout's: the remote-tracking branches and the approval refs. So is the author of its commits: the
# identity the main checkout would commit with, also when only that repository's own settings name one.
CLONE = r"""set -e
chmod -R u+rwx . 2>/dev/null || true
if [ "$2" = empty ]; then find . -mindepth 1 -delete; else rm -rf .git; fi
git init -q
mkdir -p .git/objects/info
printf '%s\n' "$1/.git/objects" > .git/objects/info/alternates
for key in user.name user.email author.name author.email committer.name committer.email; do
    value=$(git --git-dir="$1/.git" config --get "$key") && git config "$key" "$value" || true
done
git config remote.origin.url "$1"
git config --add remote.origin.fetch '+refs/remotes/origin/*:refs/remotes/origin/*'
git config --add remote.origin.fetch '+refs/ship-kit/approved/*:refs/ship-kit/approved/*'
git config remote.origin.tagOpt --no-tags
git fetch -q --prune origin
"""
# A role's temp folders and caches below the build's own space: made, repaired when something else is in
# their place, and emptied when named after the role.
READY = r"""ready() {
    if [ -L "$1" ] || [ ! -d "$1" ]; then rm -rf -- "$1"; fi
    mkdir -p -- "$1"
    role=$1; shift
    for name in tmp claude-tmp cache npm; do
        case " $* " in *" $name "*) rm -rf -- "$role/$name";; esac
        if [ -L "$role/$name" ] || [ ! -d "$role/$name" ]; then rm -rf -- "$role/$name"; fi
        mkdir -p -- "$role/$name"
    done
}
set -e
"""
MAKE = READY + 'ready "$@"\n'                                  # arguments: the role, then the folders to empty
REMAKE = READY + 'ready worker\ncd -- "$3"\n' + CLONE          # arguments: main checkout, keep | empty, build checkout
SCRATCH = ("tmp", "claude-tmp", "cache", "npm")
FILES = re.compile(r"^[ \t>*-]*\**Files\**:\**[ \t]*(.+)$", re.I | re.M)      # as build_preflight reads the line
WORKFLOWS = (".github/workflows/", ".github/actions/")


def space(loop):
    return boundary.space(Path.home(), loop.ROOT)


def scratch(loop, kind="worker"):
    """Temp folders and caches of the build's own, one set per role: the owner's are not a session's to
    write, and a reviewer's are not a worker's."""
    root = space(loop) / kind
    out = {"TMPDIR": str(root / "tmp"), "CLAUDE_CODE_TMPDIR": str(root / "claude-tmp"),
           "XDG_CACHE_HOME": str(root / "cache"), "npm_config_cache": str(root / "npm")}
    browsers = Path.home() / ".cache/ms-playwright"       # installed by the owner, read-only here
    return out | ({"PLAYWRIGHT_BROWSERS_PATH": str(browsers)} if browsers.is_dir() else {})


def ready(loop, kind="worker", emptied=()):
    """`kind`'s temp folders and caches exist, the `emptied` ones without content. Inside the boundary."""
    space(loop).mkdir(parents=True, exist_ok=True, mode=0o700)
    loop.sh(loop.confined(["/bin/sh", "-c", MAKE, "ready", kind, *emptied]), cwd=space(loop), env=loop.inside(),
            timeout=loop.FETCH_TIMEOUT, shown=["mkdir", "-p", f"{kind}/{{{','.join(SCRATCH)}}}"])


def sweep(loop):
    """No process of an earlier step is left: neither one that left its session (setsid) nor one a git
    command of the loop started from the checkout's configuration."""
    left = boundary.sweep()
    if left:
        raise loop.Blocked(f"{len(left)} process(es) of an earlier step could not be stopped")


def clone(loop, empty=False):
    """The build checkout: a repository of its own that borrows the main checkout's objects and mirrors
    its view of GitHub. A session writes its commits, refs, config and hooks there and nowhere in the main
    checkout's .git, so the git that carries the owner's login never opens a path a session can write.
    Its git metadata is made anew every time, so no ref, setting or hook of an earlier session is left;
    with `empty`, no file either. Everything here runs inside the boundary but the creation of the empty
    folders. When git cannot make it (a session can break its own checkout), it is emptied and made once more."""
    sweep(loop)
    loop.WT.mkdir(parents=True, exist_ok=True)
    space(loop).mkdir(parents=True, exist_ok=True, mode=0o700)
    for last in (False, True):
        out = loop.sh(loop.confined(["/bin/sh", "-c", REMAKE, "clone", str(loop.ROOT), "empty" if empty or last else "keep",
                                     str(loop.WT)]),
                      cwd=space(loop), check=last, env=loop.inside(), timeout=loop.FETCH_TIMEOUT,
                      shown=["git", "fetch", "(build checkout)"])
        if not out.returncode:
            return
        loop.log(f"the build checkout is unusable ({out.stderr.strip()[-200:]}); making it again")


def read(loop, path):
    """The text of a regular file in the build checkout, None when there is none. Read inside the boundary
    and with a time limit: in a session's folder a name may be a link to the owner's files or a pipe."""
    out = loop.sh(loop.confined(["/bin/sh", "-c", 'test -f "$1" || exit 3; exec head -c 4194304 -- "$1"', "read", path]),
                  cwd=loop.WT, check=False, env=loop.inside(), timeout=30, shown=["cat", path])
    if out.returncode == 3:
        return None
    if out.returncode:
        raise OSError(f"{path} in the build checkout could not be read")
    return out.stdout


def declared(body):
    """The paths on an issue's `Files:` lines."""
    words = [item.strip().strip("`").split(" ")[0].strip("`") for line in FILES.findall(body or "") for item in line.split(",")]
    return [word for word in words if "/" in word or "." in word]


def unapproved_workflows(loop, head, allowed):
    """Workflow and action files that `head` changes against the integration branch and that the approved
    issue does not name on a `Files:` line. A pushed workflow runs on the repository's runners with the
    repository's token, outside the boundary: without the owner's approval it is not pushed."""
    out = loop.sh(["git", "diff", "--name-only", "-z", "--no-renames", f"origin/{loop.INTEGRATION}...{head}", "--",
                   ".github"], check=False)
    if out.returncode:
        return ["(the change could not be compared with the integration branch)"]
    changed = [path for path in out.stdout.split("\0") if path.startswith(WORKFLOWS)]
    return [path for path in changed if not any(path == name or fnmatch.fnmatchcase(path, name)
                                                or path.startswith(name.rstrip("/") + "/") for name in allowed)]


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
            loop.log(f"#{issue}: the session's push was refused: {error}")
            return 1, "", f"ship-kit build: {error}; nothing was pushed.\n"
        return out.returncode, out.stdout, out.stderr

    def fetch():
        out = loop.sh(["git", "fetch", "-q", "--prune", "origin"], check=False, timeout=loop.FETCH_TIMEOUT)
        return out.returncode, out.stdout, out.stderr

    policy = broker.Policy(loop.REPO, loop.INTEGRATION, n, kind, pr=review.target["number"] if review else None,
                           protected=loop.approved, pr_number=lambda: (loop.pr_for(n) or {}).get("number"))
    return broker.Broker(loop.SHIM / "broker.sock", policy, call_gh, push, fetch, loop.ROOT / ".build" / "broker",
                         key=secrets.token_hex(32))


def home(loop, kind, name="claude"):
    """The provider's folder for one session (build_home.py)."""
    spec = homes.CLAUDE if name == "claude" else homes.CODEX
    return homes.Home(loop.ROOT / ".build" / "home", Path.home(), spec, temp=space(loop) / kind / "claude-tmp")


def _authors(loop):
    return Path.home() / ".local/state/claude-build" / loop.ROOT.name / "authors.json"


def authors(loop):
    """{issue: provider} for the issues a worker session already ran on: who reviews a pull request follows
    from who wrote it, also in a later run. Kept in the owner's home, where no session reaches and where it
    outlives the checkout's .build folder: losing it would let a provider review its own pull request."""
    try:
        data = json.loads(_authors(loop).read_text())
        return {str(n): name for n, name in data.items() if name in provider.NAMES}
    except (OSError, ValueError, AttributeError):
        return {}


def author(loop, n, name=None):
    """Record the provider that writes issue `n`, or with no name forget it: its pull request is merged."""
    known = authors(loop)
    if name is None and str(n) not in known:
        return
    _authors(loop).parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    homes._write(str(_authors(loop)), {k: v for k, v in (known | {str(n): name}).items() if v})


def forget(loop, n):
    """The provider that wrote issue `n`, forgotten because its pull request is merged: a later one starts
    anew. Never an error: the merge has happened, and a record that stays only keeps the issue with its
    provider."""
    name = authors(loop).get(str(n))
    try:
        author(loop, n)
    except OSError as error:
        loop.log(f"#{n}: the record of who wrote it stays ({error})")
    return name


def _began(loop, n):
    return not loop.sh(["git", "rev-parse", "--verify", "-q", f"refs/remotes/origin/issue-{n}"], check=False).returncode


def provider_of(loop, kind, n):
    """The provider of one session. An issue stays with the provider of its first worker session, so a
    pull request has one author and its reviewer is never a provider that wrote part of it. A branch
    without an entry is from a build before Codex could write: Claude's."""
    if kind == "advisor":
        return "claude"
    mine = authors(loop).get(str(n)) or ("claude" if _began(loop, n) else None)
    if kind == "worker":
        if not mine:
            mine = provider.worker(loop.CONFIG, os.environ)
            author(loop, n, mine)
        return mine
    return provider.reviewer(loop.CONFIG, mine or "claude")


def command(loop, name, prompt, model, review=None):
    """One session's command. A reviewer's standing instructions are a system prompt for Claude Code and
    part of the task for Codex."""
    system = review.prompt() if review else ""        # once per session: it draws the marker and the baseline
    if name == "claude":                              # /review's $ARGUMENTS must remain just the PR number
        return loop.claude_cmd(prompt, model) + (["--append-system-prompt", system] if review else [])
    return provider.command(provider.prompt(prompt, system), model, loop.WT)


def stream(loop, name, raw, folder):
    """The session's output, read. `folder` is its provider folder, still there."""
    if name == "claude":
        return loop.claude.Stream(raw)
    out = provider.Stream(raw)
    out.models, called = provider.record(folder.fd, out.thread)
    out.acted |= called
    return out


def unavailable(loop):
    """Why a provider this build gives a role to cannot run here, or ""."""
    return provider.problem(loop.CONFIG, os.environ, Path.home(), loop.ROOT.name, loop.isolation.owner_list,
                            set(authors(loop).values()))


def env(loop, kind, github, name="claude", n=0):
    """No GitHub login and nothing of the owner's to write: gh and git push are the loop's filter, which
    answers only who holds this session's key. Codex signs in with a key it finds in its environment
    instead of the subscription login, and such a key is billed per use: an issue that needs one is not
    Codex's to build. One that Codex has not begun is free again for the next start; only a worker gets
    what an issue needs, so no reviewer meets this."""
    out = loop.inside(kind, inputs=kind == "worker")
    billed = sorted(set(out) & set(provider.BILLED)) if name == "codex" else []
    if billed:
        began = _began(loop, n)
        if not began:
            forget(loop, n)
        raise loop.Blocked(f"needs {', '.join(billed)}, which a Codex session would use as its own login, "
                           "billed per use. " + (
                               "Codex began this issue's pull request, so the issue stays with Codex: take the "
                               "key out of what the issue needs, or build the rest as a new issue with Claude."
                               if began else "Build this issue with Claude (`worker_provider: claude`, or "
                               "`prepare '<title>' claude` for one start)."))
    out["PATH"] = f"{loop.SHIM}{os.pathsep}{out.get('PATH', '')}"
    out["SHIP_KIT_BROKER"], out["SHIP_KIT_BROKER_KEY"] = str(github.path), github.key
    return out


# Landlock does not decide who connects to a unix socket. Through these a session could have a program
# started outside the boundary, as the owner (the owner's service manager, agents and session bus) or as
# root (a container daemon). The build unit hides them; where one is reachable the loop starts no session.
OUTSIDE = ("/run/user/{uid}", "/run/containerd/containerd.sock", "/run/podman/podman.sock",
           "/run/lxd-installer.socket", "/var/snap/lxd/common/lxd/unix.socket", "/var/lib/lxd/unix.socket",
           "/var/lib/incus/unix.socket")


def reachable():
    paths = [p.format(uid=os.getuid()) for p in OUTSIDE]
    return [p for p in paths if os.access(p, os.X_OK if os.path.isdir(p) else os.W_OK)]


def problem(loop):
    """Why no session can be confined on this machine, or "". Installs the sessions' gh and git, and makes
    the loop the parent of every process a session leaves behind."""
    if boundary.abi() < boundary.MIN_ABI:
        return (f"this kernel has Landlock ABI {boundary.abi()}, the build boundary needs {boundary.MIN_ABI} "
                "(Linux 6.2 with the landlock security module). Without it a session would hold the owner's "
                "GitHub login.")
    settings = loop.sh(["git", "config", "--local", "--get-regexp", r"^(remote\..*\.(push)?url|http\..*extraheader|url\..*)"],
                       check=False).stdout
    if re.search(r"(?im)https?://[^/@\s]+@|extraheader\s+authorization", settings):
        return ("the main checkout's .git/config carries a login (in a remote URL or an extra header), which "
                "every session could read. Use a credential helper.")
    if reachable():
        return (f"a session could reach {', '.join(reachable())} and have a program started outside the build "
                "boundary. Start the build through its unit (/build does), which hides them.")
    if any(loop.sh(["git", "-c", "user.useConfigOnly=true", "var", name], check=False).returncode
           for name in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT")):
        loop.log("the main checkout names no complete commit identity (git config user.name and user.email): "
                 "a session's commit fails wherever git cannot guess one")
    try:
        boundary.adopt()
        boundary.plan(loop.ROOT, loop.WT, Path.home(), loop.CONFIG)
        broker.install(loop.SHIM)
        homes.sweep(loop.ROOT / ".build" / "home")
    except (OSError, ValueError) as error:
        return f"the build boundary cannot be prepared ({error})"
    return ""


if __name__ == "__main__":      # /build asks before it starts the unit: a start the loop refuses leaves the unit failed
    if sys.argv[1:2] != ["providers"] or len(sys.argv) > 3:
        sys.exit("usage: build_session.py providers [claude|codex]")
    os.environ.update({"BUILD_WORKER": name for name in sys.argv[2:3]})
    sys.exit(unavailable(_helper("build_serial").LOOP) or 0)
