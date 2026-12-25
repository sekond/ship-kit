"""Controller-only Git and GitHub operations for a verified routed pin under the build lock."""
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from functools import wraps
from pathlib import Path


def _digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _require(condition):
    if not condition:
        raise ValueError("unexpected routed build state")


def _sha(value):
    _require(isinstance(value, str) and re.fullmatch("[0-9a-f]{40}", value) and value != "0"*40)
    return value


def _number(value):
    _require(type(value) is int and value > 0)
    return value


def _guard(operation):
    @wraps(operation)
    def checked(*args, **kwargs):
        try:
            return operation(*args, **kwargs)
        except (OSError, KeyError, TypeError, AttributeError, ValueError, subprocess.SubprocessError):
            raise ValueError(f"cannot verify routed {operation.__name__}") from None
    return checked


def _evidence(issue):
    """Use only the approved task's explicit PR fields. Never invent passing or failing tests."""
    text = issue["body"].replace("\r\n", "\n")
    lines = re.findall(r"^## Changelog line[ \t]*\n[ \t\n]*([^\n]+)", text, re.M)
    sections = re.findall(r"^## Verification[ \t]*\n(.*?)(?=^#{1,2} |\Z)", text, re.M | re.S)
    _require(len(lines) == len(sections) == 1)
    line = lines[0].strip()
    rows = [r.strip() for r in sections[0].splitlines() if r.strip()]
    for field in [line, *rows]:
        _require(field.isprintable() and 0 < len(field) <= 500 and not re.search(r"[@#<>]|https?://", field, re.I))
    _require(re.search("[A-Za-z0-9]", line) and not re.fullmatch(r"(?i)\W*none\W*", line))
    if len(rows) == 1:
        _require(re.fullmatch(r"Not applicable: \S+ .+", rows[0])
                 and not {"feature", "bug"} & {label["name"] for label in issue["labels"]})
    else:
        _require(len(rows) == 2 and re.fullmatch(r"Red: \S.* failed .+", rows[0])
                 and re.fullmatch(r"Green: \S.* passed .+", rows[1]))
        for row, expected in zip(rows, ("failed", "passed")):
            _require(re.search(r"\b(failed|passed)\b", row, re.I)[1].lower() == expected
                     and not re.search(r"\b(not (?:yet )?(?:run|tested|executed)|skipped|tbd|todo|n/a|no tests?)\b",
                                       row, re.I))
    return "## Changelog line\n\n" + line + "\n\n## Verification\n\n" + "\n".join(rows)


class Remote:
    @_guard
    def __init__(self, loop, pin, merged_sha, run):
        _require(pin["repo"] == loop.REPO and re.fullmatch("[0-9a-f]{32}", run))
        self.loop, self.pin, self.scope, self.run = loop, pin, _sha(merged_sha), run
        self.tasks = {task["issue"]: task["task"] for task in pin["tasks"]}
        self.milestone = _number(pin["launch"]["milestone"])
        self.directory = loop.ROOT / ".build" / "remote" / run
        self.prefix = "repos/" + loop.REPO
        self.work = loop.ROOT / ".claude/worktrees/build"      # the controller's own; the serial loop's is loop.WT

    def _record(self, key, data, *, once=False, existing=False):
        """Reserve a non-idempotent request durably. A crash with no verified result holds."""
        _require(self.directory.resolve() == self.directory)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = self.directory / key
        value = _digest([self.run, self.scope, self.pin, data])
        if os.path.lexists(path):
            _require(not once and not path.is_symlink() and path.is_file() and path.read_text() == value)
            return value
        _require(not existing)
        with path.open("x", encoding="ascii") as out:
            out.write(value)
            out.flush()
            os.fsync(out.fileno())
        if os.name == "posix":
            fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        return value

    def _api(self, path):
        return self.loop.gh("api", f"{self.prefix}/{path}", js=True)

    def _list(self, path):
        pages = self.loop.gh("api", f"{self.prefix}/{path}", "--paginate", "--slurp", js=True)
        _require(type(pages) is list and pages and all(type(page) is list for page in pages))
        return [row for page in pages for row in page]

    def _actor(self):
        return _number(self.loop.gh("api", "user", js=True)["id"])

    def _write(self, key, path, method="POST", **fields):
        args = [arg for k, v in fields.items() for arg in ("-f", f"{k}={v}")]
        self._record(key, [path, method, fields], once=True)
        try:
            self.loop.gh("api", "-X", method, f"{self.prefix}/{path}", *args)
        except (subprocess.SubprocessError, OSError, ValueError):
            pass  # The only acknowledgement we accept is a fresh, matching read.

    def _branch(self, n):
        _require(_number(n) in self.tasks)
        return f"issue-{n}"

    def _git(self, *args, work=False):
        return self.loop.sh(["git", "--no-replace-objects", *args],
                            cwd=self.work if work else self.loop.ROOT).stdout.rstrip("\n")

    @_guard
    def base(self):
        ref = self.loop.INTEGRATION
        self._git("fetch", "--no-tags", "origin", f"refs/heads/{ref}:refs/remotes/origin/{ref}")
        head = _sha(self._git("rev-parse", "--verify", f"refs/remotes/origin/{ref}"))
        _require(self._git("rev-parse", "--verify", f"refs/ship-kit/approved/{self.milestone}") == self.scope)
        self._git("merge-base", "--is-ancestor", self.scope, head)
        self._git("diff", "--quiet", self.scope, head, "--", f"docs/prd/milestone-{self.milestone}.scope.json")
        return head

    @_guard
    def issue(self, n):
        self._branch(n)
        row = self._api(f"issues/{n}")
        _require(_number(row["number"]) == n and "pull_request" not in row)
        return row

    def _live(self, n, *, merged=False):
        row = self.issue(n)
        data = dict(number=n, title=row["title"], body=row["body"] or "", reopened=row.get("state_reason") == "reopened")
        if merged and row["state"] == "closed" and row.get("state_reason") == "completed":
            # Closing consumes GitHub's reopened reason. All other fields must still match.
            _require(self.tasks[n] in (_digest(data), _digest(dict(data, reopened=True))))
        else:
            _require(_digest(data) == self.tasks[n])
        _require(row["milestone"]["number"] == self.milestone)
        _require(row["state"] == "open" or merged and row["state"] == "closed")
        return row

    @_guard
    def remote(self, n):
        ref = "refs/heads/" + self._branch(n)
        row = self._git("ls-remote", "--refs", "origin", ref)
        if not row:
            return None
        sha, name = row.split("\t")
        _require(name == ref)
        return _sha(sha)

    def _clean(self):
        _require(self.work.resolve(strict=True) == self.work)
        marker = self.work / ".git"
        _require(not marker.is_symlink() and marker.is_file())
        common, root, admin = map(Path, self._git("rev-parse", "--path-format=absolute", "--git-common-dir",
                                                 "--show-toplevel", "--git-dir", work=True).splitlines())
        _require(common == self.loop.ROOT / ".git" and root == self.work and admin.parent == common / "worktrees"
                 and admin.resolve(strict=True) == admin)
        for name in ("index.lock", "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge",
                     "rebase-apply", "sequencer", "BISECT_LOG"):
            _require(not os.path.lexists(admin / name))
        _require(not self._git("status", "--porcelain", "--untracked-files=all", "--ignored", work=True))
        _require(all(s.startswith("H ") for s in self._git("ls-files", "-v", work=True).splitlines()))
        return self._git("symbolic-ref", "--short", "HEAD", work=True), _sha(self._git("rev-parse", "HEAD", work=True))

    def _local(self, n, base, head):
        _require(self._clean() == (self._branch(n), _sha(head)))
        self._git("merge-base", "--is-ancestor", _sha(base), head)

    @_guard
    def prepare(self, n, base, head):
        branch = self._branch(n)
        _require(self.base() == _sha(base) and self.work.resolve() == self.work)
        self._live(n)
        _require(self.remote(n) == (None if head == base else _sha(head)))
        if head == base:
            _require(self.pr(n) is None)
        if os.path.lexists(self.work):
            current, current_sha = self._clean()
            if current == branch:
                self._local(n, base, head)
                return
            # Reuse only a clean checkout whose preceding controller merge is confirmed.
            prior = re.fullmatch(r"issue-([1-9][0-9]*)", current)
            _require(prior)
            self._record("finished-" + prior[1], [current_sha, base], existing=True)
            self._git("switch", "--no-track", "-c", branch, head, work=True)
        else:
            self._git("worktree", "add", "--no-track", "-b", branch, str(self.work), head)
        self._local(n, base, head)

    def _reservation(self, n, attempt):
        path = self.directory / f"attempt-{n}-{_number(attempt)}"
        _require(self.directory.resolve() == self.directory and not path.is_symlink() and path.is_file())
        value = path.read_text()
        _require(re.fullmatch("[0-9a-f]{64}", value))
        return value

    @_guard
    def apply(self, n, base, head, changes, *, proposal=None):
        """Apply changes already checked by build_role.proposals. Never clean up an interrupted edit."""
        self._local(n, base, head)
        _require(self.base() == base and type(changes) is dict and changes)
        self._live(n)
        task = next(t for t in self.pin["tasks"] if t["issue"] == n)
        if "writes" in task:
            _require(changes.keys() <= set(task["writes"]) and proposal is not None)
        if proposal is not None:
            _require(proposal["parent"] == head and proposal["digest"] == _digest(changes))
            _require(self._remote_checkpoint(n, base, head) == proposal["checkpoint"])
            key = f"proposal-{n}-{_number(proposal['attempt'])}"
            _require(not os.path.lexists(self.directory / key))
            # Remote reads may have taken minutes. Check the original grant again under the lock.
            self._local(n, base, head)
            _require(self._reservation(n, proposal["attempt"]) == proposal["reservation"])
            _require(self._worker_inputs[0] == proposal["reservation"])
        for name, body in changes.items():
            _require(type(body) is str and "\0" not in body and name and all(
                re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_. -]*", part) and not part.endswith((" ", "."))
                for part in name.split("/")))
            _require(not name.startswith(("docs/prd/", "scripts/build_")) and name != "scripts/check_commit.py")
            target = self.work / name
            _require(target.resolve() == target)
            if os.path.lexists(target):
                meta = target.lstat()
                _require(stat.S_ISREG(meta.st_mode) and meta.st_nlink == 1)
        for name, body in changes.items():
            target = self.work / name
            target.parent.mkdir(parents=True, exist_ok=True)
            if proposal is None:
                target.write_bytes(body.encode())
                continue
            expected = self._worker_inputs[1].get(name)
            # Never truncate before identifying the opened file and checking its actual bytes.
            with target.open("xb" if expected is None else "r+b") as stream:
                meta = os.fstat(stream.fileno())
                _require(stat.S_ISREG(meta.st_mode) and meta.st_nlink == 1 and target.resolve() == target)
                if expected is not None:
                    _require(hashlib.sha256(stream.read(4 * 1024 * 1024 + 1)).hexdigest() == expected)
                    stream.seek(0)
                stream.write(body.encode())
                stream.truncate()
        self._git("add", "--", *changes, work=True)
        tree = _sha(self._git("write-tree", work=True))
        staged = self._git("diff", "--no-renames", "--name-only", "-z", head, tree, work=True)
        _require(staged and set(staged.rstrip("\0").split("\0")) <= changes.keys())
        # Check the immutable tree. Proposals grant text replacements, never mode changes.
        for name, body in changes.items():
            raw = body.encode()
            blob = hashlib.sha1(b"blob %d\0" % len(raw) + raw, usedforsecurity=False).hexdigest()
            old = self._git("ls-tree", "-z", head, "--", name)
            mode = old.split(" ", 1)[0] if old else "100644"
            _require(mode in ("100644", "100755"))
            _require(self._git("ls-tree", "-z", tree, "--", name) == f"{mode} blob {blob}\t{name}\0")
        self.loop.sh([sys.executable, "-I", str(self.loop.ROOT / "scripts/check_commit.py")], cwd=self.work)
        self._git("commit", "-m", f"[#{n}] Implement approved task", work=True)
        new = _sha(self._git("rev-parse", "HEAD", work=True))
        _require(self._git("show", "-s", "--format=%P %T", new) == f"{head} {tree}")
        self._local(n, base, new)
        if proposal is not None:
            _require(self._reservation(n, proposal["attempt"]) == proposal["reservation"])
            self._record(key, [n, base, proposal, new], once=True)
        return new

    @_guard
    def proposal_head(self, n, base, proposal, *, pending=False):
        """Only acknowledge a completed controller commit, never infer success from a clean tree."""
        branch, head = self._clean()
        parent = _sha(proposal["parent"])
        _require(branch == self._branch(n))
        key = f"proposal-{n}-{_number(proposal['attempt'])}"
        _require(self._reservation(n, proposal["attempt"]) == proposal["reservation"])
        if pending and head == parent:
            _require(not os.path.lexists(self.directory / key))
            return None  # The existing interrupted-session policy still applies.
        _require(self._git("show", "-s", "--format=%P", head) == parent)
        self._record(key, [n, base, proposal, head], existing=True)
        if pending:
            _require(self._remote_checkpoint(n, base, parent) == proposal["checkpoint"])
        return head

    @_guard
    def push(self, n, base, head, proposal=None):
        self._local(n, base, head)
        _require(head != base)
        if proposal is None:
            _require("writes" not in next(t for t in self.pin["tasks"] if t["issue"] == n))
            _require(self.base() == base)
            self._live(n)
        old = self.remote(n)
        if old != head:
            parent = _sha(self._git("show", "-s", "--format=%P", head))
            _require(old == (None if parent == base else parent))
            ref = "refs/heads/" + self._branch(n)
            if proposal is not None:
                _require(self._remote_checkpoint(n, base, parent) == proposal["checkpoint"])
                _require(self.proposal_head(n, base, proposal) == head)
            # Exact lease and direct-parent check prevent overwriting a concurrent branch.
            try:
                self._git("push", f"--force-with-lease={ref}:{old or ''}", "origin", f"{head}:{ref}")
            except (subprocess.SubprocessError, OSError):
                pass
            _require(self.remote(n) == head)

    def _body(self, n, merged=False):
        return f"Closes #{n}\n\n<!-- build-run: {self.run} -->\n\n" + _evidence(self._live(n, merged=merged))

    def _pull(self, n):
        branch = self._branch(n)
        owner = self.loop.REPO.split("/")[0]
        rows = self._list(f"pulls?state=all&head={owner}:{branch}&per_page=100")
        if not rows:
            return None, None
        listing, = rows
        number = _number(listing["number"])
        row = self._api(f"pulls/{number}")
        _require(_number(row["number"]) == number and row["draft"] is False and _number(row["user"]["id"]) == self._actor()
                 and row["head"]["repo"]["full_name"] == row["base"]["repo"]["full_name"] == self.loop.REPO
                 and row["head"]["ref"] == branch and row["base"]["ref"] == self.loop.INTEGRATION
                 and type(row["merged"]) is bool and row["state"] in ("closed", "open")
                 and (not row["merged"] or row["state"] == "closed")
                 and row["body"] == self._body(n, row["merged"]))
        return dict(number=number, base=_sha(row["base"]["sha"]), head=_sha(row["head"]["sha"]),
                    body=row["body"], merged=row["merged"], closed=row["state"] == "closed"), row.get("merge_commit_sha")

    @_guard
    def pr(self, n):
        return self._pull(n)[0]

    @_guard
    def publish(self, n, base, head, proposal=None):
        self._local(n, base, head)
        _require(head != base and self.base() == base and self.remote(n) == head)
        current = self.pr(n)
        fields = dict(title=f"Implement issue #{n}", head=self._branch(n), base=self.loop.INTEGRATION, body=self._body(n))
        if current is None:
            if proposal is None:
                _require("writes" not in next(t for t in self.pin["tasks"] if t["issue"] == n))
            else:
                _require(self.remote(n) == head and self.proposal_head(n, base, proposal) == head)
            self._write(f"publish-{n}", "pulls", **fields)
            current = self.pr(n)
        self._record(f"publish-{n}", ["pulls", "POST", fields], existing=True)
        _require(current and current["base"] == base and current["head"] == head and not current["closed"])
        self._record(f"pr-{n}", current["number"])
        return current

    def _checks(self, head):
        data = self._api(f"commits/{_sha(head)}/check-runs?filter=all&per_page=100")
        required = set(self.pin["checks"])
        _require("ship-kit-issue-link" in required and len(required) > 1)
        rows = data["check_runs"]
        if type(rows) is not list or type(data["total_count"]) is not int or data["total_count"] != len(rows):
            return "ambiguous", []
        seen, jobs = set(), {}
        for row in rows:
            name, rid = row["name"], _number(row["id"])
            if rid in seen or row["head_sha"] != head or not name:
                return "ambiguous", []
            seen.add(rid)
            if name in required:
                if name in jobs or not row["app"]["slug"] or (
                        name == "ship-kit-issue-link" and row["app"]["slug"] != "github-actions"):
                    return "ambiguous", []
                jobs[name] = (rid, row["status"], row["conclusion"])
        if any(s == "completed" and c != "success" for _, s, c in jobs.values()):
            return "red", jobs
        if jobs.keys() != required or any(s != "completed" for _, s, _ in jobs.values()):
            return "pending", jobs
        return "green", jobs

    @_guard
    def checks(self, head):
        return self._checks(head)[0]

    @_guard
    def checkpoint(self, n, base, head):
        self._local(n, base, head)
        return self._remote_checkpoint(n, base, head)

    def _remote_checkpoint(self, n, base, head, *, require_green=False):
        _require(self.base() == base)
        self._live(n)
        remote, pr = self.remote(n), self.pr(n)
        checks = None
        if head == base:
            _require(remote is None and pr is None)
        else:
            _require(remote == head and pr and not pr["closed"] and pr["base"] == base and pr["head"] == head)
            self._record(f"pr-{n}", pr["number"], existing=True)
            checks = self._checks(head)
            _require(checks[0] == "green" if require_green else checks[0] != "ambiguous")
        return _digest([1, self.run, self.pin, self.scope, n, base, head, remote, pr, checks])

    @_guard
    def merge(self, n, base, head, review=None):
        self._local(n, base, head)
        pr, merged = self._pull(n)
        _require(pr and base != head and pr["base"] == base and pr["head"] == head)
        self._record(f"pr-{n}", pr["number"], existing=True)
        path, fields = f"pulls/{pr['number']}/merge", dict(merge_method="squash", sha=head)
        task = next(t for t in self.pin["tasks"] if t["issue"] == n)
        if "writes" in task:
            _require(review)
        if review:
            # Finish remote reads first. A different green check run needs a fresh review too.
            if not pr["merged"]:
                _require(not pr["closed"] and
                         self._remote_checkpoint(n, base, head, require_green=True) == review["checkpoint"])
            _require(self.proposal_head(n, base, review["proposal"]) == head)
            _require(self._reservation(n, review["attempt"]) == review["reservation"])
        elif not pr["merged"]:
            _require(not pr["closed"] and self.remote(n) == head and self.checks(head) == "green"
                     and self.pr(n) == pr and self.base() == base)
        if not pr["merged"]:
            self._write(f"merge-{n}", path, "PUT", **fields)
            after, merged = self._pull(n)
            _require(after == dict(pr, merged=True, closed=True))
        self._record(f"merge-{n}", [path, "PUT", fields], existing=True)
        _require(self.base() == _sha(merged) and self._git("show", "-s", "--format=%P", merged) == base)
        _require(self._git("rev-parse", merged + "^{tree}") == self._git("rev-parse", head + "^{tree}"))
        issue = self._live(n, merged=True)
        if issue["state"] == "open":
            _require(issue.get("state_reason") != "reopened")
            self._write(f"close-{n}", f"issues/{n}", "PATCH", state="closed", state_reason="completed")
            issue = self._live(n, merged=True)
        _require(issue["state"] == "closed" and issue.get("state_reason") == "completed")
        self._record(f"finished-{n}", [head, merged])
        return merged

    @_guard
    def retire(self, n, head, merged):
        """Only release our completed, unchanged linked checkout. Never force or delete the branch."""
        self._record(f"finished-{n}", [_sha(head), _sha(merged)], existing=True)
        if os.path.lexists(self.work):
            _require(self.work == self.loop.ROOT / ".claude/worktrees/build")
            _require(self._clean() == (self._branch(n), head))
            _require(self._git("rev-parse", merged + "^{tree}") == self._git("rev-parse", head + "^{tree}"))
            self._git("worktree", "remove", str(self.work))

    def _tracking(self, actor):
        title = "Build: " + self._api(f"milestones/{self.milestone}")["title"]
        _require(title.isprintable() and len(title) <= 256)

        def find():
            return [r for r in self._list("issues?state=all&milestone=none&per_page=100")
                    if "pull_request" not in r and r["title"] == title]
        rows = find()
        if not rows:
            self._write("tracking", "issues", title=title, body="The build posts its summary here.")
            rows = find()
        row, = rows
        _require(_number(row["user"]["id"]) == actor)
        return _number(row["number"])

    @_guard
    def summary(self, run, events):
        _require(run == self.run and isinstance(events, list) and events)
        counts, results, providers = {}, {}, {}
        for e in events:
            _require(e["run"] == run and e["version"] == 1 and re.fullmatch("[a-f0-9]{64}", e["id"]))
            n = e.get("issue")
            if n is not None:
                self._branch(n)
                counts[n] = max(counts.get(n, 0), e.get("attempt") or 0)
                if e.get("outcome") in ("merged", "blocked", "held", "failed", "interrupted", "waiting"):
                    results[n] = e["outcome"]
                if e.get("provider") in ("claude", "codex") and e.get("role") in ("implementation", "review"):
                    providers.setdefault(n, {})[e["role"]] = e["provider"]
        lines = [f"### Build summary for milestone {self.milestone}", f"<!-- build-run: {run} -->", "",
                 f"{len(events)} recorded events across {len(counts)} issues."]
        for n, attempts in counts.items():
            used = providers.get(n, {})
            lines.append(f"- #{n} · {results.get(n, 'unconfirmed')} · {_number(attempts) if attempts else 0} attempts"
                         f" · worker {used.get('implementation', 'unknown')} · review {used.get('review', 'unknown')}")
        body = "\n".join(lines)
        actor = self._actor()
        number = self._tracking(actor)
        path = f"issues/{number}/comments"

        def find():
            return [row for row in self._list(path + "?per_page=100") if lines[1] in (row["body"] or "")]
        rows = find()
        if not rows:
            self._write("summary", path, body=body)
            rows = find()
        row, = rows
        url = f"https://github.com/{self.loop.REPO}/issues/{number}#issuecomment-{_number(row['id'])}"
        _require(_number(row["user"]["id"]) == actor and row["body"] == body and row["html_url"] == url)
        return url
