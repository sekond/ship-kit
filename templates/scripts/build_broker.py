#!/usr/bin/env python3
"""GitHub for sessions that hold no GitHub login. A session's `gh` and `git push|fetch` are this file
(installed as .build/shim/gh and .build/shim/git): it sends the call to the loop, which checks it against
the list below and runs it with the owner's login. Everything not listed is refused with a reason.

Any session reads its repository (issues, PRs, checks, run logs, GET on repos/<repo>/...).
worker:   comment on its issue, set labels on it, open and edit the PR for issue-N, push issue-N.
reviewer: post the review on its PR, label it, set its milestone, file and edit follow-up issues.
advisor:  comment on the issue.
Nobody merges, closes, deletes, changes workflows, secrets or settings, or reaches another repository.
"""
import hmac
import json
import os
import re
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

LIMIT = 4 * 1024 * 1024
V, B = True, False
OUT = {"--json": V, "-q": V, "--jq": V, "-t": V, "--template": V}
FIND = {"--state": V, "-s": V, "--label": V, "-l": V, "--search": V, "-S": V, "--limit": V, "-L": V,
        "--author": V, "-A": V, "--assignee": V, "-a": V, "--milestone": V, "-m": V}
BODY = {"--body": V, "-b": V, "--body-file": V, "-F": V}
LABELS = {"--add-label": V, "--remove-label": V}
READS = {
    ("issue", "view"): ({**OUT, "--comments": B, "-c": B}, "issue"),
    ("issue", "list"): ({**OUT, **FIND}, None),
    ("pr", "view"): ({**OUT, "--comments": B, "-c": B}, "pr"),
    ("pr", "list"): ({**OUT, **{name: V for name in FIND if name not in ("--milestone", "-m")},   # gh has none here
                      "--head": V, "-H": V, "--base": V, "-B": V, "--draft": B, "-d": B}, None),
    ("pr", "diff"): ({"--name-only": B, "--patch": B, "--color": V}, "pr"),
    ("pr", "checks"): ({**OUT, "--required": B, "--watch": B, "--fail-fast": B, "--interval": V, "-i": V}, "pr"),
    ("run", "view"): ({**OUT, "--job": V, "-j": V, "--log": B, "--log-failed": B, "--attempt": V,
                       "--verbose": B, "-v": B}, "run"),
    ("run", "list"): ({**OUT, "--branch": V, "-b": V, "--limit": V, "-L": V, "--workflow": V, "-w": V,
                       "--status": V, "-s": V, "--commit": V, "-c": V, "--event": V, "-e": V}, None),
    ("label", "list"): ({**OUT, "--limit": V, "-L": V, "--search": V, "-S": V}, None),
    ("release", "list"): ({**OUT, "--limit": V, "-L": V}, None),
    ("release", "view"): ({**OUT}, "tag"),
    ("repo", "view"): ({**OUT}, "repo"),
}
API = {"-X": V, "--method": V, "-f": V, "--raw-field": V, "-F": V, "--field": V, "-q": V, "--jq": V,
       "-t": V, "--template": V, "--paginate": B, "--slurp": B, "-H": V, "--header": V, "--silent": B}
FETCH = ("-q", "--quiet", "-p", "--prune", "-v", "--verbose", "--no-tags", "--tags", "-t")


class Denied(Exception):
    pass


def short(path, use):
    """`use(address)` with an address of any real length: a unix socket path may have 107 bytes."""
    folder = os.open(Path(path).parent, os.O_PATH | os.O_DIRECTORY)
    try:
        return use(f"/proc/self/fd/{folder}/{Path(path).name}")
    finally:
        os.close(folder)


def parse(args, flags, repo):
    """(positionals, [(flag, value)]); an unknown flag or another repository is refused."""
    words, found, rest = [], [], list(args)
    while rest:
        word = rest.pop(0)
        if word == "--":
            raise Denied("`--` is not supported here")
        name, joined, value = word, False, None
        if word.startswith("--") and "=" in word:
            name, value = word.split("=", 1)
            joined = True
        if name in ("-R", "--repo"):
            value = value if joined else (rest.pop(0) if rest else "")
            if value.lower() not in (repo.lower(), f"github.com/{repo}".lower()):
                raise Denied(f"only {repo} is available")
            continue
        if not word.startswith("-") or word == "-":
            words.append(word)
            continue
        if name not in flags:
            raise Denied(f"the option {name} is not available in a build session")
        if flags[name]:
            if not joined:
                if not rest:
                    raise Denied(f"{name} needs a value")
                value = rest.pop(0)
            found.append((name, value))
        elif joined:
            raise Denied(f"{name} takes no value")
        else:
            found.append((name, None))
    return words, found


class Policy:
    def __init__(self, repo, integration, issue, role, pr=None, protected=(), pr_number=None):
        self.repo, self.integration, self.issue, self.role = repo, integration, int(issue), role
        self.pr, self.protected, self.lookup = pr, {int(n) for n in protected}, pr_number
        self.branch, self.attach = f"issue-{self.issue}", None

    # ---- helpers

    def own_pr(self):
        if self.pr is None and self.lookup:
            self.pr = self.lookup()
        return self.pr

    def target(self, words, write=False):
        """The PR a call names, as an explicit argument: gh must never infer it from a checkout."""
        if len(words) > 1:
            raise Denied("one pull request at a time")
        named = words[0] if words else None
        own = self.own_pr()
        mine = {self.branch} | ({str(own)} if own else set())
        if named is None:
            return str(own) if own else self.branch
        if write and named not in mine:
            raise Denied(f"this session may only change the pull request of {self.branch}")
        if not re.fullmatch(r"[0-9]+|issue-[0-9]+", named):
            raise Denied("name a pull request by its number or its issue-N branch")
        return named

    def body(self, found):
        if sum(name in BODY for name, _ in found) > 1:
            raise Denied("give the text once: --body or --body-file")

    def file(self, path):
        """The loop's own copy of a file a session named, or stdin. The loop opens no path for a session:
        its gh sends the text along, and a name that came without text is refused."""
        if path == "-":
            return path
        if self.attach is None:
            raise Denied("a file must come with its text; `gh` in a build session sends it by itself")
        return self.attach(path)

    def flat(self, found, api=False):
        """gh's arguments in one spelling (`--name value`), every file among them replaced by the loop's copy."""
        out = []
        for name, value in found:
            if not api and name in ("--body-file", "-F"):
                value = self.file(value)
            elif api and name in ("-F", "--field"):
                key, _, text = value.partition("=")
                if text.startswith("@"):
                    value = f"{key}=@{self.file(text[1:])}"
            out += [name] if value is None else [name, value]
        return out

    # ---- gh

    def gh(self, args, attach=None):
        """The argv gh runs for `args`, or Denied. `attach(path)` returns the loop's copy of a file whose
        text the session sent; without it every file argument is refused."""
        args, self.attach = list(args), attach
        if args[:1] == ["--version"] or args[:1] == ["version"]:
            return ["--version"]
        if args[:1] == ["api"]:
            return self.api(args[1:])
        key = tuple(args[:2])
        rest = args[2:]
        if key in READS:
            return self.read(key, rest)
        handler = {("issue", "comment"): self.issue_comment, ("issue", "edit"): self.issue_edit,
                   ("issue", "create"): self.issue_create, ("pr", "create"): self.pr_create,
                   ("pr", "ready"): self.pr_ready, ("pr", "edit"): self.pr_edit,
                   ("pr", "comment"): self.pr_comment}.get(key)
        if not handler:
            raise Denied(f"`gh {' '.join(args[:2])}` is not available in a build session; "
                         "the build loop merges, closes and administers")
        return [*key, *handler(rest), "--repo", self.repo]

    def read(self, key, rest):
        flags, kind = READS[key]
        words, found = parse(rest, flags, self.repo)
        if any(name in ("--search", "-S") and re.search(r"(?i)\b(repo|org|user|owner)\s*:", value or "") for name, value in found):
            raise Denied("a search stays in this repository: no repo:, org: or user: in it")
        if kind == "pr":
            words = [self.target(words)]
        elif kind in ("issue", "run"):
            if len(words) != 1 or not re.fullmatch(r"[0-9]+", words[0]):
                raise Denied(f"`gh {' '.join(key)}` needs one number")
        elif kind == "tag":
            if len(words) > 1 or any(not re.fullmatch(r"[\w.+-]+", w) for w in words):
                raise Denied("name one release tag")
        elif kind == "repo":                    # gh takes this one as an argument and knows no --repo for it
            if [word.lower() for word in words] not in ([], [self.repo.lower()]):
                raise Denied(f"only {self.repo} is available")
            return [*key, self.repo, *self.flat(found)]
        elif words:
            raise Denied(f"`gh {' '.join(key)}` takes no argument here")
        return [*key, *words, *self.flat(found), "--repo", self.repo]

    def issue_comment(self, rest):
        words, found = parse(rest, BODY, self.repo)
        if self.role == "reviewer":             # the review skill adds to an existing follow-up issue
            if len(words) != 1 or not words[0].isdigit() or int(words[0]) in self.protected | {self.issue}:
                raise Denied("a reviewer may only comment on follow-up issues, never on an approved one")
        elif self.role not in ("worker", "advisor") or words != [str(self.issue)]:
            raise Denied(f"this session may only comment on issue #{self.issue}")
        self.body(found)
        return [*words, *self.flat(found)]

    def issue_edit(self, rest):
        if self.role == "worker":
            words, found = parse(rest, LABELS, self.repo)
            if words != [str(self.issue)]:
                raise Denied(f"a worker may only label issue #{self.issue}")
        elif self.role == "reviewer":
            words, found = parse(rest, {**BODY, **LABELS, "--title": V, "-t": V, "--milestone": V, "-m": V},
                                 self.repo)
            if len(words) != 1 or not words[0].isdigit() or int(words[0]) in self.protected | {self.issue}:
                raise Denied("a reviewer may only edit follow-up issues, never an approved one")
            self.body(found)
        else:
            raise Denied("this session may not edit issues")
        return [*words, *self.flat(found)]

    def issue_create(self, rest):
        words, found = parse(rest, {**BODY, "--title": V, "-t": V, "--label": V, "-l": V,
                                    "--milestone": V, "-m": V}, self.repo)
        if self.role != "reviewer" or words:
            raise Denied("only the reviewer files follow-up issues")
        self.body(found)
        return self.flat(found)

    def pr_create(self, rest):
        words, found = parse(rest, {**BODY, "--title": V, "-t": V, "--label": V, "-l": V, "--milestone": V,
                                    "-m": V, "--head": V, "-H": V, "--base": V, "-B": V, "--draft": B,
                                    "-d": B}, self.repo)
        values = {"head": [v for n, v in found if n in ("--head", "-H")],
                  "base": [v for n, v in found if n in ("--base", "-B")]}
        if (self.role != "worker" or words or values["head"] != [self.branch]
                or values["base"] != [self.integration]):
            raise Denied(f"a worker opens one pull request: --head {self.branch} --base {self.integration}")
        self.body(found)
        return self.flat(found)

    def pr_ready(self, rest):
        words, found = parse(rest, {}, self.repo)
        if self.role != "worker":
            raise Denied("only the worker marks its pull request ready")
        return [self.target(words, write=True)]

    def pr_edit(self, rest):
        allowed = {**LABELS, "--milestone": V, "-m": V}
        if self.role == "worker":
            allowed = {**allowed, **BODY, "--title": V, "-t": V}
        elif self.role != "reviewer":
            raise Denied("this session may not edit pull requests")
        words, found = parse(rest, allowed, self.repo)
        self.body(found)
        return [self.target(words, write=True), *self.flat(found)]

    def pr_comment(self, rest):
        words, found = parse(rest, BODY, self.repo)
        if self.role not in ("worker", "reviewer"):
            raise Denied("this session may not comment on pull requests")
        self.body(found)
        return [self.target(words, write=True), *self.flat(found)]

    def api(self, rest):
        words, found = parse(rest, API, self.repo)
        if len(words) != 1:
            raise Denied("`gh api` needs one endpoint")
        path = words[0].lstrip("/").replace("{owner}/{repo}", self.repo)
        prefix = f"repos/{self.repo}/"
        if (not path.lower().startswith(prefix.lower()) or ".." in path or "%" in path.split("?")[0]
                or not re.fullmatch(r"[\w./?=&%+:,@~*\[\]\"' -]+", path)):
            raise Denied(f"`gh api` reaches only {prefix}..., with the path written out")
        route = path[len(prefix):].split("?")[0].rstrip("/")
        fields = [(n, v) for n, v in found if n in ("-f", "--raw-field", "-F", "--field")]
        methods = [v.upper() for n, v in found if n in ("-X", "--method")]
        if len(methods) > 1:
            raise Denied("one method")
        method = methods[0] if methods else ("POST" if fields else "GET")
        for name, value in found:
            if name in ("-H", "--header") and not re.match(r"(?i)(accept|x-github-api-version):", value):
                raise Denied("only Accept and X-GitHub-Api-Version headers")
        if any("=" not in value for _, value in fields):
            raise Denied("a field is key=value")
        keys = {value.split("=", 1)[0] for _, value in fields}
        pr = self.own_pr()
        if method == "GET":
            pass
        elif "?" in path:
            raise Denied("a `gh api` call that changes something takes its values as fields, not in the address")
        elif self.role != "reviewer":
            raise Denied("this session may only read with `gh api`")
        elif method == "POST" and pr and route == f"pulls/{pr}/reviews" and keys <= {"body", "event", "commit_id"}:
            if [v for n, v in fields if v.startswith("event=")] not in ([], ["event=COMMENT"]):
                raise Denied("a build review is posted with event=COMMENT")
        elif method == "PATCH" and pr and route == f"issues/{pr}" and keys == {"milestone"}:
            pass
        elif method == "POST" and route == "milestones" and keys and keys <= {"title", "description", "due_on"}:
            pass
        else:
            raise Denied(f"`gh api -X {method} {route}` is not available to the {self.role}")
        return ["api", path, *self.flat(found, api=True)]

    # ---- git

    def git(self, sub, args):
        """("push" | "fetch", ...) for the loop to carry out, or Denied."""
        if sub == "fetch":
            words = [word for word in args if word not in FETCH]
            remote, words = words[:1], words[1:]
            if remote not in ([], ["origin"]) or any(not re.fullmatch(r"[\w][\w./-]*", word) or ".." in word
                                                     for word in words):
                raise Denied("`git fetch` here is `git fetch origin [branch ...]`: the build loop fetches "
                             "from GitHub and the checkout mirrors it")
            return ("fetch", *words)
        if sub != "push":
            raise Denied(f"`git {sub}` needs the GitHub login. Use `git fetch origin` and `git merge`")
        if self.role != "worker":
            raise Denied(f"the {self.role} may not push")
        words = []
        for word in args:
            if word in ("-u", "--set-upstream", "-q", "--quiet", "--no-verify", "--porcelain", "-v", "--verbose"):
                continue
            if word.startswith("-"):
                raise Denied(f"`git push {word}` is not available: the build loop pushes {self.branch} as it is")
            words.append(word)
        if words[:1] == ["origin"]:
            words = words[1:]
        ok = {self.branch, "HEAD", f"HEAD:{self.branch}", f"HEAD:refs/heads/{self.branch}",
              f"{self.branch}:{self.branch}", f"refs/heads/{self.branch}:refs/heads/{self.branch}"}
        if len(words) > 1 or (words and words[0] not in ok):
            raise Denied(f"a worker pushes only its branch: git push origin {self.branch}")
        return ("push", self.issue)


# ---- the loop's side


class Broker:
    """Serve one session's calls on a unix socket. `run_gh(argv, stdin)`, `push(issue)` and `fetch()` are the
    loop's own functions; each returns (exit code, stdout, stderr)."""

    def __init__(self, path, policy, run_gh, push, fetch, scratch, key=""):
        self.path, self.policy, self.run_gh, self.push, self.fetch = Path(path), policy, run_gh, push, fetch
        self.scratch, self.calls, self.key = Path(scratch), [], key
        self.server, self.open, self.serving = None, set(), False

    def handle(self, request):
        """`key` is this session's: a process of another session, or of another repository's build, that
        finds the socket has none."""
        if not isinstance(request, dict) or not hmac.compare_digest(str(request.get("key") or ""), self.key):
            raise Denied("this is not the running session's call")
        tool, args = request.get("tool"), request.get("args")
        files, stdin = request.get("files") or {}, request.get("stdin")
        if (tool not in ("gh", "git") or not isinstance(args, list) or not all(isinstance(a, str) for a in args)
                or not isinstance(files, dict) or not all(isinstance(text, str) for text in files.values())
                or not isinstance(stdin, (str, type(None)))):
            raise Denied("malformed request")
        if tool == "git":
            action = self.policy.git(request.get("sub"), args)
            return self.fetch() if action[0] == "fetch" else self.push(action[1])
        with tempfile.TemporaryDirectory(dir=self.scratch) as hold:
            def attach(path):
                if path not in files:
                    raise Denied(f"the build loop opens no file for a session, and no text came with {path}")
                saved = Path(hold) / f"file{len(os.listdir(hold))}"
                saved.write_text(files[path])
                return str(saved)
            return self.run_gh(self.policy.gh(args, attach), stdin)

    def __enter__(self):
        broker = self

        class Handler(socketserver.StreamRequestHandler):
            timeout = 60                           # for the request to arrive; the call itself has its own limit

            def handle(self):
                broker.open.add(self.connection)
                try:
                    request = json.loads(self.rfile.read(LIMIT + 1)[:LIMIT].decode(errors="replace"))
                    named = (request.get("tool"), request.get("args")) if isinstance(request, dict) else (None, None)
                    try:
                        code, out, err = broker.handle(request)
                        broker.calls.append((*named, code))
                    except Denied as denied:
                        broker.calls.append((*named, "denied"))
                        code, out, err = 1, "", f"ship-kit build: {denied}.\n"
                except Exception as error:  # noqa: BLE001 — a broken request never stops the loop
                    code, out, err = 1, "", f"ship-kit build: the call failed in the build loop ({type(error).__name__}).\n"
                try:
                    self.wfile.write(json.dumps({"code": code, "out": out, "err": err}).encode())
                except (OSError, ValueError):
                    pass
                broker.open.discard(self.connection)

        class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
            daemon_threads, block_on_close = False, True    # a call under way ends before the next step starts

        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.scratch.mkdir(parents=True, exist_ok=True)
        self.path.unlink(missing_ok=True)
        self.server = short(self.path, lambda address: Server(address, Handler))
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True).start()
        self.serving = True
        return self

    def stop(self):
        """Take no further call. The session is over: whoever is still connected (a process it left behind,
        a slow caller) is cut off. The loop then ends every process of the session, among them a call that
        is still running for it, and only then waits for the answering threads (`__exit__`)."""
        if self.serving:
            self.serving = False
            self.server.shutdown()
            self.path.unlink(missing_ok=True)
            for link in list(self.open):
                try:
                    link.shutdown(socket.SHUT_RD)
                except OSError:
                    pass

    def __exit__(self, *exc):
        self.stop()
        self.server.server_close()


def install(shim):
    """.build/shim/gh and .build/shim/git: what a session finds first on its PATH. They run on the system's
    Python, which starts in any environment (the loop's own may need a library path a session lacks)."""
    python = "/usr/bin/python3" if os.access("/usr/bin/python3", os.X_OK) else sys.executable
    shim = Path(shim)
    shim.mkdir(parents=True, exist_ok=True)
    client = shim / "client.py"
    client.write_bytes(Path(__file__).read_bytes())
    for tool in ("gh", "git"):
        wrapper = shim / tool
        wrapper.write_text(f'#!/bin/sh\nexec "{python}" "{client}" {tool} "$@"\n')
        wrapper.chmod(0o755)
    return shim


# ---- the session's side


def git_subcommand(args):
    """(subcommand, its arguments) after git's own options."""
    rest = list(args)
    while rest:
        word = rest.pop(0)
        if word in ("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env"):
            rest[:1] = []
        elif not word.startswith("-"):
            return word, rest
    return None, []


def real(tool):
    here = Path(__file__).resolve().parent
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        path = Path(folder) / tool
        if folder and Path(folder).resolve() != here and os.access(path, os.X_OK) and path.is_file():
            return str(path)
    sys.exit(f"ship-kit build: {tool} is not installed")


def named_files(args):
    """Every word of a gh call that gh would open as a file, in each spelling: `--body-file X`,
    `--body-file=X`, `-F X` outside `gh api`, and `-F key=@X` or `--field=key=@X` in it."""
    api, found = args[:1] == ["api"], []
    for index, word in enumerate(args):
        before = args[index - 1] if index else ""
        for flag in ("--body-file", "-F", "--field"):
            if before == flag:
                value = word
            elif flag.startswith("--") and word.startswith(flag + "="):
                value = word[len(flag) + 1:]
            else:
                continue
            if api == (flag == "--body-file"):
                continue
            if api:
                key, _, text = value.partition("=")
                value = text[1:] if text.startswith("@") else None
            if value:
                found.append(value)
    return found


def mirror(sub, action):
    """After the loop fetched from or pushed to GitHub: bring the checkout's own view up to date. Its
    `origin` is the main checkout, whose remote-tracking branches are GitHub's branches."""
    git = real("git")
    done = subprocess.run([git, "fetch", "-q", "--prune", "origin"]).returncode
    for branch in action[1:] if sub == "fetch" else ():
        spec = f"+refs/remotes/origin/{branch}:refs/remotes/origin/{branch}"
        done = done or subprocess.run([git, "fetch", "-q", "origin", spec]).returncode
    if sub == "push" and {"-u", "--set-upstream"} & set(action):
        branch = subprocess.run([git, "branch", "--show-current"], capture_output=True, text=True).stdout.strip()
        subprocess.run([git, "branch", "-q", f"--set-upstream-to=origin/{branch}"], capture_output=True)
    return done


def client(tool, args):
    address = os.environ.get("SHIP_KIT_BROKER")
    sub, after = git_subcommand(args) if tool == "git" else (None, args)
    if not address or (tool == "git" and sub not in ("push", "fetch", "pull")):
        binary = real(tool)
        os.execv(binary, [binary, *args])
    request = {"tool": tool, "args": after if tool == "git" else args, "sub": sub, "files": {}, "stdin": None,
               "key": os.environ.get("SHIP_KIT_BROKER_KEY", "")}
    if tool == "gh":
        for path in named_files(args):
            if path == "-":
                request["stdin"] = sys.stdin.read()
                continue
            try:
                request["files"][path] = Path(path).read_text(errors="replace")
            except OSError as error:
                sys.exit(f"ship-kit build: cannot read {path}: {error.strerror}")
    try:
        with socket.socket(socket.AF_UNIX) as link:
            short(address, link.connect)
            link.sendall(json.dumps(request).encode())
            link.shutdown(socket.SHUT_WR)
            reply = json.loads(b"".join(iter(lambda: link.recv(65536), b"")).decode())
    except (OSError, ValueError) as error:
        sys.exit(f"ship-kit build: the build loop did not answer ({error})")
    sys.stdout.write(reply["out"])
    sys.stderr.write(reply["err"])
    code = reply["code"]
    if tool == "git" and not code:
        try:
            code = mirror(sub, Policy("", "", 0, "worker").git("fetch", after) if sub == "fetch" else after)
        except Denied:
            pass
    sys.exit(code)


if __name__ == "__main__":
    client(sys.argv[1], sys.argv[2:])
