"""Approval handoff from /build to the serial loop. No issue body or input value in git."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import subprocess
from collections import deque
from pathlib import Path

RISK_GATE_VERSION = 1
_spec = importlib.util.spec_from_file_location("build_risk", Path(__file__).with_name("build_risk.py"))
risk = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(risk)


class InvalidDependency(Exception):
    """The owner needs to correct a blocker before the issue can proceed."""


class Hold(Exception):
    """Stop one issue without commenting on or relabelling a changed task."""


DIRECT = re.compile(r"issues(?: [1-9][0-9]{0,8})+")


def direct_numbers(given: str) -> list[int]:
    """The issue numbers of a direct run's start request (`issues 23 27 78`, in the place of a milestone
    title); [] for anything else, which names a milestone."""
    return [int(word) for word in given.split()[1:]] if DIRECT.fullmatch(given) else []


def pages(gh, path: str) -> list:
    data = gh("api", path, "--paginate", "--slurp", js=True)
    if not isinstance(data, list) or not all(isinstance(page, list) for page in data):
        raise ValueError("invalid paginated response")
    return [item for page in data for item in page]


def dependency_order(issues: dict, todo: list[int]) -> list[int]:
    """Blockers first (by depth of the `Blocked by` chain), then by number; a cycle is cut where it closes."""
    depth: dict[int, int] = {}

    def d(n: int, path: tuple = ()) -> int:
        if n not in depth and n in path:
            depth[n] = 0
        elif n not in depth:
            depth[n] = 1 + max([d(b, path + (n,)) for b in issues[n]["blockers"] if b in issues], default=-1)
        return depth[n]

    return sorted(todo, key=lambda n: (d(n), n))


def expected_open(number: int, milestones, gh, repo) -> int:
    """Milestone `number`'s own counter of open issues (REST, current at once), less its open PRs, which that
    counter includes."""
    found = [m for m in milestones() if m.get("number") == number]
    if not found:
        return 0
    items = pages(lambda *a, **kw: gh(*a, **kw, read=True),
                  f"repos/{repo}/issues?milestone={number}&state=open&per_page=100")
    return found[0]["open_issues"] - sum("pull_request" in i for i in items)


def identity(gh, repo: str) -> None:
    if gh("repo", "view", "--json", "nameWithOwner", js=True)["nameWithOwner"].casefold() != repo.casefold():
        raise ValueError("checkout belongs to another repository")


def marks(row) -> dict:
    """The labels of an issue that name a sensitive subject, for the plan's council screen (#402), and no
    key without one: flow labels change during a build and stay out of what the approval binds."""
    found = sorted(name for name in risk.names(row.get("labels")) if risk.sensitive([], name, None))
    return {"labels": found} if found else {}


def snapshot(loop, number: int, marked: bool = False) -> tuple[dict, list]:
    """Cross-check two complete REST listings and the milestone's own count, including PRs. `marked`: with
    `marks`, for the plan's preflight only. Every other reader hashes a row of exactly these four keys
    (build_routing, build_remote, build_client), so their rows stay as they are."""
    identity(loop.gh, loop.REPO)

    def read():
        milestones = loop.milestones()
        found, = [m for m in milestones if m["number"] == number]
        if sum(m["title"] == found["title"] for m in milestones) != 1:
            raise ValueError("ambiguous milestone title")
        rows = pages(loop.gh, f"repos/{loop.REPO}/issues?milestone={number}&state=open&per_page=100")
        if (len(rows) != found["open_issues"] or len({i["number"] for i in rows}) != len(rows)
                or any(i["state"] != "open" or i["milestone"]["number"] != number for i in rows)):
            raise ValueError("incomplete or inconsistent milestone listing")
        items = [{"number": i["number"], "title": i["title"], "body": i["body"] or "",
                  "reopened": i.get("state_reason") == "reopened", **(marks(i) if marked else {})} for i in rows
                 if "pull_request" not in i and not i["title"].startswith(loop.TRACKING_PREFIX)]
        return {"number": number, "title": found["title"]}, sorted(items, key=lambda i: i["number"])

    result = read()
    if not result[1] or result != read():
        raise ValueError("empty or changing milestone listing")
    return result


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def task(issue, blockers, input_names) -> dict:
    return {"number": issue["number"], "title": issue["title"],
            "body_sha256": digest((issue["body"] or "").encode()),
            "blockers": blockers(issue), "inputs": sorted(input_names(issue))}


def encode(data) -> bytes:
    return (json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode()


def filename(number: int) -> str:
    return f"docs/prd/milestone-{number}.scope.json"


def reference(number: int) -> str:
    return f"refs/ship-kit/approved/{number}"


def local(root: Path):
    """read(path): the text of a file below `root`, None when there is none."""
    def read(path):
        try:
            return (root / path).read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
    return read


def documents(root, slug: str, read=None) -> dict:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", slug):
        raise ValueError("invalid PRD name")
    read = read or local(root)
    paths = [f"docs/prd/{slug}{suffix}.md" for suffix in ("", ".advisor", ".council")]
    found = {path: read(path) for path in paths}
    if found[paths[0]] is None:
        raise FileNotFoundError(paths[0])
    return {path: text for path, text in found.items() if text is not None}


def hashes(docs):
    return {path: digest(text.encode()) for path, text in docs.items()}


def proposal(loop, milestone, slug, issues) -> dict:
    docs = documents(loop.ROOT, slug)
    return {"version": 2, "repo": loop.REPO, "milestone": milestone, "name": slug,
            "documents": hashes(docs),
            "risks": risk.reasons(milestone, docs[f"docs/prd/{slug}.md"], issues,
                                  docs.get(f"docs/prd/{slug}.advisor.md", ""), loop.CONFIG.get("sensitive_paths")),
            "reopened": sorted(i["number"] for i in issues if i.get("reopened")),
            "tasks": [task(i, loop.blockers, loop.input_names) for i in sorted(issues, key=lambda i: i["number"])]}


def proposal_id(data):
    # A decision signs off the proposal. It cannot itself be part of the proposal.
    base = dict(data)
    base.pop("decision", None)
    base["documents"] = dict(data["documents"])
    base["documents"].pop(f"docs/prd/{data['name']}.council.md", None)
    return digest(encode(base))


def decision(root, data):
    docs = documents(root, data["name"])
    if hashes(docs) != data["documents"]:
        raise ValueError("PRD or review decisions changed")
    return risk.decision(root, data["name"], proposal_id(data), data["risks"],
                         docs.get(f"docs/prd/{data['name']}.council.md"))


def manifest(loop, milestone, slug, issues) -> dict:
    data = proposal(loop, milestone, slug, issues)
    data["decision"] = decision(loop.ROOT, data)
    return data


def committed(sh, revision, path):
    return sh(["git", "show", f"{revision}:{path}"]).stdout.encode()


def compare_commit(sh, revision, data):
    if not re.fullmatch("[0-9a-f]{40}", revision):
        raise ValueError("expected a full commit SHA")
    if committed(sh, revision, filename(data["milestone"]["number"])) != encode(data):
        raise ValueError("manifest differs from reviewed revision")
    for path, expected in data["documents"].items():
        if digest(committed(sh, revision, path)) != expected:
            raise ValueError(f"{path} differs from reviewed revision")


def pin(loop, data, head, pr):
    """Called after the owner approved head and gh merged the spec with --match-head-commit."""
    result = loop.gh("api", f"repos/{loop.REPO}/pulls/{int(pr)}", js=True)
    if not result["merged"] or result["head"]["sha"] != head or result["base"]["ref"] != loop.INTEGRATION:
        raise ValueError("PR did not merge the approved head into the integration branch")
    merged = result["merge_commit_sha"]
    compare_commit(loop.sh, merged, data)
    loop.sh(["git", "merge-base", "--is-ancestor", merged, f"origin/{loop.INTEGRATION}"])
    if decision(loop.ROOT, data) != data["decision"]:
        raise ValueError("council decision changed before pin")
    ref = reference(data["milestone"]["number"])
    loop.sh(["git", "update-ref", ref, merged])
    print(f"{ref} = {merged}")


def validate_v2_fields(data):
    """A legacy approval cannot carry provider, cost or permission overrides.

    check_files separately compares the complete documents and derived decision.
    """
    fields = {"version", "repo", "milestone", "name", "documents", "risks", "reopened", "tasks", "decision"}
    if (not isinstance(data, dict) or data.keys() != fields
            or type(data["version"]) is not int or data["version"] != 2):
        raise ValueError("unexpected approval version or fields")
    task_fields = {"number", "title", "body_sha256", "blockers", "inputs"}
    if not isinstance(data["tasks"], list) or any(
            not isinstance(t, dict) or t.keys() != task_fields for t in data["tasks"]):
        raise ValueError("unexpected approved task fields")


class Approval:
    """Resolve the local ref once. Verify the pinned files in both checkouts before spending inputs."""
    def __init__(self, root, sh, gh, repo, milestone, integration):
        self.sh = sh
        self.integration = integration
        identity(gh, repo)
        number = milestone["number"]
        self.ref = reference(number)
        self.revision = sh(["git", "rev-parse", "--verify", self.ref]).stdout.strip()
        self.file = filename(number)
        data = self.data = json.loads(committed(sh, self.revision, self.file))
        validate_v2_fields(data)
        if (data["repo"] != repo or data["milestone"] !=
                {"number": number, "title": milestone["title"]}):
            raise ValueError("wrong approval repository or milestone")
        self.tasks = {t["number"]: t for t in data["tasks"]}
        if (not self.tasks or len(self.tasks) != len(data["tasks"])
                or not isinstance(data["reopened"], list) or set(data["reopened"]) - self.tasks.keys()):
            raise ValueError("invalid or duplicate task list")
        for n, t in self.tasks.items():
            if (type(n) is not int or n <= 0 or not isinstance(t["title"], str)
                    or not re.fullmatch("[0-9a-f]{64}", t["body_sha256"])
                    or not all(type(b) is int for b in t["blockers"])
                    or not all(isinstance(name, str) for name in t["inputs"])):
                raise ValueError("invalid approved task")
        if root is not None:
            self.check_files(root)
        compare_commit(sh, self.revision, data)
        sh(["git", "merge-base", "--is-ancestor", self.revision, f"origin/{integration}"])

    def check_files(self, root, *, worktree=False, read=None):
        read = read or local(root)
        if ((read(self.file) or "").encode() != encode(self.data)
                or hashes(documents(root, self.data["name"], read)) != self.data["documents"]):
            raise ValueError("manifest, PRD or review decisions changed")
        if not worktree and decision(root, self.data) != self.data["decision"]:
            raise ValueError("council decision changed")

    def check_worktree(self, root, wt, read=None):
        """`root` is None in a build session, which cannot read the main checkout's files: the loop checks
        those before every issue, and the session its own checkout against the approved commit. `read`
        is how the loop reads the build checkout, whose files sessions write: never by opening them itself."""
        try:
            if root is not None:
                self.check_files(root)
            self.check_files(wt, worktree=True, read=read)
            if self.sh(["git", "rev-parse", "--verify", self.ref]).stdout.strip() != self.revision:
                raise ValueError("approval moved")
            self.sh(["git", "diff", "--quiet", self.revision, f"origin/{self.integration}",
                     "--", self.file, *self.data["documents"]])
        except (ValueError, OSError, subprocess.CalledProcessError) as e:
            raise Hold("approval, manifest or PRD changed. Run /build for owner reapproval") from e

    def prerequisites(self, n, stats, listed, live_issue):
        """Only explicit completion satisfies an edge. A reopened issue overrides earlier progress."""
        milestone = self.data["milestone"]["title"]
        pending, seen = deque(self.tasks[n]["blockers"]), set()
        while pending:
            b = pending.popleft()
            if b in seen:
                continue
            seen.add(b)
            if b == n or (b in listed and listed[b]["state"].upper() == "OPEN" and b in self.tasks and b not in stats):
                raise InvalidDependency(f"Blocked by #{b}, which waits for it in turn (a `Blocked by` cycle).")
            if b in stats and stats[b].reason.startswith("missing from listing"):
                raise Hold(f"waiting for #{b} (in milestone `{milestone}`, not listed yet)")
            if b in stats and stats[b].outcome in ("blocked", "waiting", "unconfirmed"):
                raise Hold(f"waiting for #{b}")
            row = live_issue(b)
            if not row:
                raise Hold(f"waiting for #{b} (state unknown)")
            if row["state"] == "MISSING":
                raise InvalidDependency(f"Blocked by #{b}: #{b} does not exist.")
            if row["state"] == "CLOSED" and row.get("stateReason") == "COMPLETED":
                if b in self.tasks:
                    pending.extend(self.tasks[b]["blockers"])
                continue
            title = (row.get("milestone") or {}).get("title")
            if row["state"] == "CLOSED" or row.get("stateReason") == "REOPENED":
                raise Hold(f"waiting for #{b} ({row.get('stateReason') or 'completion unconfirmed'})")
            if title != milestone:
                where = f"in milestone `{title}`" if title else "with no milestone"
                raise InvalidDependency(f"Blocked by #{b}, open {where}, outside milestone `{milestone}`.")
            if b not in listed:
                raise Hold(f"waiting for #{b} (in milestone `{milestone}`, not listed yet)")
            raise Hold(f"waiting for #{b} (open)")

    def check_issue(self, issue, n, blockers, input_names):
        if issue.get("stateReason") == "REOPENED" and n not in self.data["reopened"]:
            raise Hold("REOPENED. Confirm completion or run /build for owner reapproval")
        if (issue.get("milestone") or {}).get("number") != self.data["milestone"]["number"]:
            raise Hold("moved to another milestone. Restore it or run /build for owner reapproval")
        if task(issue, blockers, input_names) != self.tasks[n]:
            raise Hold("scope changed. Restore it or run /build for owner reapproval")


class Direct:
    """A direct run's stand-in for Approval: the owner named the issues in the start request, and each
    issue as it reads at the start is its plan. There is no PRD, no manifest and no ref to compare."""
    revision = None
    data = {"name": None}

    def __init__(self, rows, blockers, input_names):
        self.tasks = {row["number"]: task(row, blockers, input_names) for row in rows}

    def check_worktree(self, root, wt, read=None):
        pass

    def check_issue(self, issue, n, blockers, input_names):
        if task(issue, blockers, input_names) != self.tasks[n]:
            raise Hold("its text changed after the start. Start the build again to build the new text")

    def prerequisites(self, n, stats, listed, live_issue):
        """A blocker is done when it is closed as completed: in this run or before it. Anything else waits."""
        for b in self.tasks[n]["blockers"]:
            if b == n or (b in self.tasks and b not in stats and listed[b]["state"].upper() == "OPEN"):
                raise InvalidDependency(f"Blocked by #{b}, which waits for it in turn (a `Blocked by` cycle).")
            if b in stats and stats[b].outcome in ("blocked", "waiting", "unconfirmed"):
                raise Hold(f"waiting for #{b}")
            row = live_issue(b)
            if not row:
                raise Hold(f"waiting for #{b} (state unknown)")
            if row["state"] == "MISSING":
                raise InvalidDependency(f"Blocked by #{b}: #{b} does not exist.")
            if row["state"] != "CLOSED" or row.get("stateReason") != "COMPLETED":
                where = "" if b in self.tasks else ", which this direct run does not build"
                raise Hold(f"waiting for #{b} ({row.get('stateReason') or 'open'}{where})")


def unscreened(loop, n, head):
    """Why `head` is not pushed, or "": it changes listed sensitive paths although the title and text of
    issue n name nothing sensitive (#402). The plan's screen and the lane read what an issue says; this is
    the same judgement on what was built, so a harmless `Files:` line opens no way past the council. A label
    does not count here: it can be put on after the approval, which binds the title and the text. Only where
    the repository keeps `build.sensitive_paths`: without a list a file's name is no reliable sign, and the
    wording was the screen."""
    globs = loop.CONFIG.get("sensitive_paths")
    if globs is None:
        return ""
    out = loop.sh(["git", "diff", "--name-only", "-z", "--no-renames", f"origin/{loop.INTEGRATION}...{head}"], check=False)
    if out.returncode:
        return f"issue-{n} could not be compared with the integration branch, so its changed paths are unknown"
    hot = risk.sensitive([name for name in out.stdout.split("\0") if name], "", globs, written=False)
    if not hot:
        return ""
    row = loop.live_issue(n)
    if not row.get("title"):
        return (f"issue-{n} changes {', '.join(hot[:5])}, and issue #{n} could not be read, so whether it names "
                "them is unknown")
    paths, clear = risk.files_of(row.get("body") or "")
    if risk.sensitive(paths, f"{row['title']}\n{row.get('body') or ''}", globs, clear):
        return ""
    return (f"issue-{n} changes {', '.join(hot[:5])}, and its issue names nothing sensitive. What is sensitive here "
            "is planned with /build and goes to the council: name the path on the issue's `Files:` line")


FLOW = ("ready", "in-progress", "in-review", "blocked")      # the labels the build moves an issue through
TRACKING = "Build: "                                         # how the title of the build's own tracking issues begins


def untaken(labels, body):
    """Why a direct run does not go on with an issue at its turn, or "": by its labels and its text."""
    if "blocked" in labels:
        return "labelled `blocked`"
    if not set(labels) & set(FLOW):
        return "not labelled `ready`. Label it, or plan it with /build"
    if risk.NEEDS.search(body or ""):
        return "has a `Needs:` line, and a direct run hands no input to a session. Plan it with /build"
    return ""


# `Blocked by: #3`, as build_serial.py reads it (BLOCKED_BY there; tests/test_standalone_review.py pins the two).
BLOCKED_BY = re.compile(r"^[ \t]*(?:[-*+][ \t]+)?\**blocked[ -]by\**:?\**[ \t]+"
                        r"((?:#\d+[, \t]*(?:and[ \t]+)?)+)", re.I | re.M)


def refused(issue, globs, changed=(), done=lambda n: True, closing=True):
    """Why a direct run on this one open issue, whose pull request is ready, would not reach its review, or "".
    The standalone merge asks this before it hands a pull request to the build (#412), so it hands over only
    what the build goes on with:
    - what `named` refuses at the start: the title of the build's own tracking issues, a sensitive issue;
    - what the loop asks at the issue's turn by its labels and text (`untaken`);
    - a blocker that is not closed as completed (`Direct.prerequisites`): `done(n)` says whether #n is, and
      None when it cannot be read;
    - a workflow or action file among `changed`, the files the pull request changes: a direct run pushes
      none, and the loop asks that of a head it found as of its own push (`screened` in build_serial.py);
    - a listed sensitive path among `changed` that the issue does not name (`unscreened`, asked there too);
    - `closing` False: the pull request's text closes more or other than this issue (build_review.closes,
      which the loop asks in `bind_task`).
    Not asked: what the loop finds only when it prepares the branch (a conflict with the integration branch,
    `generated_check`, `verify_affected`). `issue`: number, title, body and labels."""
    if (issue.get("title") or "").startswith(TRACKING):
        return f"its title begins with `{TRACKING}`, which the build reads as one of its own tracking issues"
    lane, why = risk.lane([issue], globs)
    if lane == "sensitive":
        return why
    body = issue.get("body") or ""
    stands = untaken(risk.names(issue.get("labels")), body)
    if stands:
        return stands
    waits = sorted({int(n) for line in BLOCKED_BY.finditer(body) for n in re.findall(r"#(\d+)", line.group(1))})
    for n in waits:
        state = done(n)
        if state is None:                         # the loop blocks an issue whose blocker does not exist, and waits for one it cannot read
            return f"#{n}, which it is blocked by, could not be read"
        if not state:
            return f"waiting for #{n}"
    flows = [path for path in changed if path.startswith(risk.WORKFLOWS)]
    if flows:
        return f"its pull request changes {', '.join(flows[:3])}, and a direct run pushes no workflow file"
    hot = risk.sensitive(list(changed), "", globs, written=False) if globs is not None else []
    if hot:                                       # the issue itself is not sensitive: the lane said so above
        return f"its pull request changes {', '.join(hot[:3])}, and the issue names nothing sensitive"
    if not closing:
        return (f"its pull request does not close #{issue['number']} alone, and the build reviews a pull request "
                "that closes its issue and no other")
    return ""


def named(loop, given, numbers):
    """A direct run's start: (its name, the stand-in approval, the named issues by number), each issue read
    by its number, or the exit code of a start that is refused and changes nothing: a number that names no
    issue or the build's own tracking issue (5), an issue that is sensitive (5), or one that cannot be read (4)."""
    rows = {n: loop.live_issue(n) for n in dict.fromkeys(numbers)}
    for n, row in rows.items():
        if not row:
            loop.log(f"refusing to start: #{n} could not be read as an issue (a merged pull request's number "
                     "reads like this too). Check the number, or start again in a few minutes; this start "
                     "changed nothing.")
            return 4
        if row["state"] == "MISSING" or row["title"].startswith(loop.TRACKING_PREFIX):
            loop.log(f"refusing to start: `{given}` names #{n}, which is no issue to build in {loop.REPO}. "
                     "Give the numbers of open issues labelled `ready`; this start changed nothing.")
            return 5
    # What is sensitive is planned and goes to the council, also when the owner names its number (#402).
    asked = [row for row in rows.values() if row["state"] == "OPEN"]     # a closed one is left alone
    lane, why = risk.lane(asked, loop.CONFIG.get("sensitive_paths"))
    if lane == "sensitive":
        loop.log(f"refusing to start: `{given}` is no direct run, because {why}. What is sensitive here is "
                 "planned with /build and goes to the council; this start changed nothing.")
        return 5
    return given, Direct(rows.values(), loop.blockers, loop.input_names), rows
