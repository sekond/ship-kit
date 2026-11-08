#!/usr/bin/env python3
"""build.py — the dispatcher of an autonomous build of @@PROJECT@@.

One GitHub milestone is one build. `/build <slug>` (the orchestrator, a Claude session)
writes the PRD, files the issues under the milestone with `Blocked by #N` lines and area
labels, and then starts this script. From there on no model runs unless this script starts
it, and nothing asks the owner anything:

    poll   open `ready` issues of the milestone whose blockers are closed
    spawn  one worker per issue (`claude -p "/issue N --orchestrated"`) in its own worktree,
           at most `workers` at a time and never two on the same area label
    review a ready PR gets a fresh reviewer (`claude -p "/review PR"`) that merges or sends
           it back; a sent-back issue goes once more to a worker with the findings
    retry  a worker that fails or times out runs once more with its log tail, then the
           issue is parked: label `blocked`, reason in a comment, build moves on
    ask    a worker that needs a decision posts a `[question]` comment and parks; the
           orchestrator gets exactly one headless attempt to answer it from the PRD
    pause  a usage-limit error pauses the whole build until the reset, no credits spent
    stop   a red `@@INTEGRATION_BRANCH@@` after a merge stops the build and files a P0
    digest one comment on the build's tracking issue when it finishes, pauses or stops

State lives in GitHub (labels, PRs) plus `.build/state.json` for counters; a restart
re-reads both and continues. Rendered by ship-kit from `.ship-kit.yml` (`build:` block);
do not edit here.

    scripts/build.py start <slug>      start the build as a user service (systemd-run)
    scripts/build.py run [--milestone <slug>] [--once]
    scripts/build.py status
    scripts/build.py stop
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

REPO = "@@REPO@@"
INTEGRATION = "@@INTEGRATION_BRANCH@@"
CONFIG = json.loads(r'''@@BUILD_JSON@@''')

ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT / ".build"
STATE_FILE = BUILD_DIR / "state.json"
MILESTONE_FILE = BUILD_DIR / "milestone"
LOG_DIR = BUILD_DIR / "logs"
WORKTREES = ROOT / ".claude" / "worktrees"
PRD_DIR = ROOT / "docs" / "prd"

BLOCKED_BY = re.compile(r"blocked[ -]by:?\s+((?:#\d+[,\s]*(?:and\s+)?)+)", re.I)
USAGE_LIMIT = re.compile(r"usage limit|rate limit|out of extra usage|limit reached|resets? at", re.I)
RESET_AT = re.compile(r"reset[s]? (?:at|in) ([^.\n]+)", re.I)
UNRESOLVED = "UNRESOLVED"
TRACKING_PREFIX = "Build: "
FLOW_LABELS = ("ready", "in-progress", "in-review", "blocked")


def log(msg: str) -> None:
    print(f"[build] {dt.datetime.now().isoformat(timespec='seconds')} {msg}", flush=True)


def sh(args: list[str], *, cwd: Path | None = None, check: bool = True, input: str | None = None,
       timeout: float | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(args, cwd=cwd or ROOT, capture_output=True, text=True, check=check,
                          input=input, timeout=timeout)


def gh(*args: str, cwd: Path | None = None, check: bool = True) -> str:
    return sh(["gh", *args], cwd=cwd, check=check).stdout


def gh_json(*args: str):
    out = gh(*args)
    return json.loads(out) if out.strip() else []


# --------------------------------------------------------------------------- GitHub state

@dataclass
class Issue:
    number: int
    title: str
    labels: set[str]
    body: str
    state: str

    @property
    def blockers(self) -> set[int]:
        found: set[int] = set()
        for m in BLOCKED_BY.finditer(self.body or ""):
            found.update(int(n) for n in re.findall(r"#(\d+)", m.group(1)))
        return found

    @property
    def areas(self) -> set[str]:
        return self.labels & set(CONFIG["areas"])


def milestone_issues(milestone: str, state: str = "all") -> list[Issue]:
    rows = gh_json("issue", "list", "--milestone", milestone, "--state", state, "--limit", "200",
                   "--json", "number,title,labels,body,state")
    out = []
    for r in rows:
        if r["title"].startswith(TRACKING_PREFIX):
            continue
        out.append(Issue(r["number"], r["title"], {l["name"] for l in r["labels"]},
                         r.get("body") or "", r["state"].upper()))
    return out


def set_flow_label(number: int, label: str | None) -> None:
    """Exactly one flow label at a time; `None` clears them all."""
    args = ["issue", "edit", str(number)]
    for l in FLOW_LABELS:
        if l != label:
            args += ["--remove-label", l]
    if label:
        args += ["--add-label", label]
    gh(*args, check=False)


def comment(number: int, body: str) -> None:
    ensure_build_dir()
    path = BUILD_DIR / f"comment-{number}.md"
    path.write_text(body)
    gh("issue", "comment", str(number), "--body-file", str(path))
    path.unlink(missing_ok=True)


def issue_comments(number: int) -> list[str]:
    rows = gh_json("issue", "view", str(number), "--json", "comments")
    rows = rows.get("comments", []) if isinstance(rows, dict) else []
    return [c.get("body", "") for c in rows]


VERDICT = re.compile(r"^\s*\**\s*(changes requested|send(?:ing)? back|approved?)\b", re.I)


def pr_for(branch: str) -> dict | None:
    rows = gh_json("pr", "list", "--head", branch, "--state", "all", "--limit", "1",
                   "--json", "number,isDraft,state,url,reviewDecision,headRefOid")
    if not rows:
        return None
    pr = rows[0]
    pr["verdict"] = pr_verdict(pr["number"], pr.get("headRefOid") or "")
    return pr


def pr_verdict(number: int, head_sha: str) -> str | None:
    """The reviewer's verdict for the current head: `send_back`, `approve` or None.

    GitHub refuses --request-changes and --approve from the PR author's own account, which
    in a one-person repository is also the reviewer's. So /review posts a comment review
    whose first line is `**Changes requested.**` or `**Approved.**`, and this reads that
    line from the latest review on the head commit. A real reviewDecision, where one
    exists, is honoured by the caller as well."""
    rows = gh_json("api", f"repos/{REPO}/pulls/{number}/reviews")
    rows = [r for r in rows if not head_sha or r.get("commit_id") == head_sha]
    for r in sorted(rows, key=lambda r: r.get("submitted_at") or "", reverse=True):
        m = VERDICT.match(r.get("body") or "")
        if m:
            word = m.group(1).lower()
            return "approve" if word.startswith("approv") else "send_back"
    return None


def tracking_issue(milestone: str) -> int:
    rows = gh_json("issue", "list", "--milestone", milestone, "--state", "all", "--limit", "200",
                   "--json", "number,title")
    for r in rows:
        if r["title"] == f"{TRACKING_PREFIX}{milestone}":
            return r["number"]
    out = gh("issue", "create", "--title", f"{TRACKING_PREFIX}{milestone}", "--milestone", milestone,
             "--label", "chore,no-changelog",
             "--body", f"Tracking issue of the autonomous build of milestone `{milestone}`. "
                       "The dispatcher posts its digests here.")
    return int(out.strip().rsplit("/", 1)[-1])


# --------------------------------------------------------------------------- local state

@dataclass
class State:
    milestone: str
    attempts: dict[str, int] = field(default_factory=dict)      # issue -> worker attempts
    review_rounds: dict[str, int] = field(default_factory=dict) # issue -> times sent back
    asked: dict[str, bool] = field(default_factory=dict)        # issue -> orchestrator asked once
    merged: list[int] = field(default_factory=list)
    parked: dict[str, str] = field(default_factory=dict)        # issue -> reason
    paused_until: str | None = None
    stopped: str | None = None
    started: str = field(default_factory=lambda: dt.datetime.now().isoformat(timespec="seconds"))

    @classmethod
    def load(cls, milestone: str) -> "State":
        if STATE_FILE.exists():
            data = json.loads(STATE_FILE.read_text())
            if data.get("milestone") == milestone:
                return cls(**data)
        return cls(milestone=milestone)

    def save(self) -> None:
        ensure_build_dir()
        STATE_FILE.write_text(json.dumps(self.__dict__, indent=2) + "\n")


def ensure_build_dir() -> None:
    """`.build/` is local scratch: logs, counters, the milestone. It ignores itself so no
    repository needs a .gitignore line for it."""
    BUILD_DIR.mkdir(exist_ok=True)
    ignore = BUILD_DIR / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n")


# --------------------------------------------------------------------------- guards

def deploying_workflows() -> list[str]:
    """Workflows that deploy on a push to the integration branch. Autonomy is only safe
    when `/ship` stands between merges and users; a repo that deploys every merge opts in
    with `build.allow_main_deploy: true` and knows what it is doing."""
    hits = []
    for wf in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        text = wf.read_text()
        head = text.split("\njobs:")[0]
        looks_deploy = "deploy" in wf.name.lower() or "action-hosting-deploy" in text
        if not looks_deploy:
            continue
        # `on: [push, ...]` or a `push:` block. A `paths:` filter (release.yml: VERSION only)
        # means an ordinary merge does not start it, so it is not a hit.
        if re.search(r"^on:\s*\[[^\]]*\bpush\b", head, re.M):
            hits.append(wf.name)
            continue
        m = re.search(r"^\s*push:\s*\n((?:[ \t]+.*\n?)*)", head, re.M)
        if not m:
            continue
        block = m.group(1)
        if "paths" in block:
            continue
        branches = re.search(r"branches(?:-ignore)?:\s*(\[[^\]]*\]|(?:\n\s*-\s*\S+)+)", block)
        on_main = branches is None or (INTEGRATION in branches.group(1) and "ignore" not in branches.group(0))
        if on_main:
            hits.append(wf.name)
    return hits


def preflight() -> None:
    for tool in ("gh", "git", "claude"):
        if not shutil.which(tool):
            sys.exit(f"build: `{tool}` not on PATH")
    deploys = deploying_workflows()
    if deploys and not CONFIG.get("allow_main_deploy"):
        sys.exit("build: refusing to run — these workflows deploy on a push to "
                 f"`{INTEGRATION}`: {', '.join(deploys)}. A merge by the reviewer would reach "
                 "users without `/ship`. Set `build.allow_main_deploy: true` in .ship-kit.yml "
                 "to accept that, or gate the deploy on VERSION changes.")


# --------------------------------------------------------------------------- claude runs

@dataclass
class Run:
    kind: str           # worker | reviewer | orchestrator
    issue: int
    proc: subprocess.Popen
    log: Path
    started: float
    cwd: Path
    pr: int | None = None

    def timed_out(self) -> bool:
        limit = CONFIG["worker_timeout_min"] if self.kind == "worker" else CONFIG["reviewer_timeout_min"]
        return time.time() - self.started > limit * 60


def claude_cmd(prompt: str, model: str) -> list[str]:
    return ["claude", "-p", prompt, "--model", model, "--dangerously-skip-permissions",
            "--max-turns", str(CONFIG["max_turns"]), "--output-format", "text"]


def start_run(kind: str, issue: int, prompt: str, model: str, cwd: Path, attempt: int, pr: int | None = None) -> Run:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logf = LOG_DIR / f"{kind}-{issue}.{attempt}.log"
    fh = open(logf, "w")
    fh.write(f"$ {' '.join(shlex.quote(a) for a in claude_cmd(prompt, model))}\n\n")
    fh.flush()
    env = {**os.environ, "BUILD_MILESTONE": MILESTONE_FILE.read_text().strip() if MILESTONE_FILE.exists() else ""}
    proc = subprocess.Popen(claude_cmd(prompt, model), cwd=cwd, stdout=fh, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, env=env)
    log(f"{kind} for #{issue} started (attempt {attempt}, pid {proc.pid}, {cwd.name})")
    return Run(kind, issue, proc, logf, time.time(), cwd, pr)


def log_tail(path: Path, lines: int = 40) -> str:
    """The session's output, without the command header (whose prompt could itself contain
    the words the outcome checks look for)."""
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return ""
    body = text.split("\n\n", 1)[1] if "\n\n" in text else text
    return "\n".join(body.splitlines()[-lines:])


def hit_usage_limit(path: Path) -> str | None:
    text = log_tail(path, 60)
    if USAGE_LIMIT.search(text):
        m = RESET_AT.search(text)
        return m.group(1).strip() if m else "unknown"
    return None


# --------------------------------------------------------------------------- worktrees

def worktree(name: str, branch: str, *, create_branch: bool) -> Path:
    path = WORKTREES / name
    sh(["git", "fetch", "origin", "--prune"])
    if path.exists():
        sh(["git", "worktree", "remove", "--force", str(path)], check=False)
    WORKTREES.mkdir(parents=True, exist_ok=True)
    remote = sh(["git", "ls-remote", "--heads", "origin", branch]).stdout.strip()
    if remote:
        # Pushed work survives: a retry or a review continues from what is on origin.
        sh(["git", "worktree", "add", "--force", str(path), "-B", branch, f"origin/{branch}"])
    elif create_branch:
        # Nothing pushed: whatever a failed attempt left locally is noise. Start clean.
        sh(["git", "branch", "-D", branch], check=False)
        sh(["git", "worktree", "add", "--force", str(path), "-b", branch, f"origin/{INTEGRATION}"])
    else:
        raise RuntimeError(f"branch {branch} does not exist on origin")
    sh(["git", "branch", "--set-upstream-to", f"origin/{branch}", branch], cwd=path, check=False)
    trust(path)
    return path


def trust(path: Path) -> None:
    """Mark a directory as a trusted workspace. An untrusted worktree makes Claude ignore the
    repository's .claude/settings.json — its allow rules and the branch-guard hook with
    them. The dialog cannot be answered in a headless session, so answer it here."""
    cfg = Path.home() / ".claude.json"
    try:
        data = json.loads(cfg.read_text()) if cfg.exists() else {}
    except json.JSONDecodeError:
        log(f"~/.claude.json is not valid JSON; not touching it (worktree {path.name} stays untrusted)")
        return
    projects = data.setdefault("projects", {})
    entry = projects.setdefault(str(path), {})
    if entry.get("hasTrustDialogAccepted") is True:
        return
    entry["hasTrustDialogAccepted"] = True
    tmp = cfg.with_suffix(".json.build-tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    tmp.replace(cfg)


def drop_worktree(name: str) -> None:
    path = WORKTREES / name
    if path.exists():
        sh(["git", "worktree", "remove", "--force", str(path)], check=False)
    sh(["git", "worktree", "prune"], check=False)


def verify_main() -> tuple[bool, str]:
    cmd = CONFIG.get("verify_main") or ""
    if not cmd:
        return True, "no build.verify_main configured — skipped"
    path = WORKTREES / "build-main"
    sh(["git", "fetch", "origin"])
    if not path.exists():
        WORKTREES.mkdir(parents=True, exist_ok=True)
        sh(["git", "worktree", "add", "--detach", str(path), f"origin/{INTEGRATION}"])
    sh(["git", "checkout", "--detach", f"origin/{INTEGRATION}"], cwd=path)
    try:
        proc = subprocess.run(cmd, shell=True, cwd=path, capture_output=True, text=True,
                              timeout=CONFIG["reviewer_timeout_min"] * 60)
    except subprocess.TimeoutExpired:
        return False, f"`{cmd}` timed out"
    output = (proc.stdout + proc.stderr)[-3000:]
    return proc.returncode == 0, output


# --------------------------------------------------------------------------- the loop

class Build:
    def __init__(self, milestone: str, once: bool = False):
        trust(ROOT)
        self.milestone = milestone
        self.once = once
        self.state = State.load(milestone)
        self.runs: list[Run] = []
        self.tracking = tracking_issue(milestone)

    # ---- queue

    def dispatchable(self, issues: list[Issue]) -> list[Issue]:
        closed = {i.number for i in issues if i.state == "CLOSED"}
        running = {r.issue for r in self.runs}
        busy_areas: set[str] = set()
        if CONFIG["area_exclusive"]:
            by_number = {i.number: i for i in issues}
            for r in self.runs:
                if r.issue in by_number:
                    busy_areas |= by_number[r.issue].areas
        out = []
        for i in sorted(issues, key=lambda i: i.number):
            if i.state != "OPEN" or i.number in running:
                continue
            if "ready" not in i.labels or i.labels & {"blocked", "in-review", "needs-plan"}:
                continue
            if str(i.number) in self.state.parked:
                continue
            if not i.blockers <= closed:
                continue
            if CONFIG["area_exclusive"] and i.areas & busy_areas:
                continue
            out.append(i)
            busy_areas |= i.areas
        return out

    def reconcile(self, issues: list[Issue]) -> None:
        """Flow labels left behind by a run that no longer exists (restart, pause, crash):
        `in-review` with a ready PR gets a reviewer; everything else goes back to `ready` and
        is dispatched like any other issue."""
        running = {r.issue for r in self.runs}
        for i in issues:
            if i.state != "OPEN" or i.number in running:
                continue
            n = str(i.number)
            if n in self.state.parked:
                if "ready" in i.labels and "blocked" not in i.labels:
                    # The owner unparked it (removed `blocked`, added `ready`). Forget the
                    # park and give it fresh attempts; a park is a verdict on the old state.
                    log(f"#{i.number}: unparked by the owner; back in the queue")
                    del self.state.parked[n]
                    self.state.attempts.pop(n, None)
                    self.state.review_rounds.pop(n, None)
                    self.state.asked.pop(n, None)
                    self.state.save()
                else:
                    continue
            if "in-review" in i.labels:
                pr = pr_for(f"issue-{i.number}")
                if pr and pr["state"].upper() == "OPEN" and not pr["isDraft"]:
                    log(f"#{i.number}: orphaned in-review; starting a reviewer")
                    self.spawn_reviewer(i.number, pr["number"])
                    continue
                set_flow_label(i.number, "ready")
                i.labels = (i.labels - set(FLOW_LABELS)) | {"ready"}
            elif "in-progress" in i.labels:
                log(f"#{i.number}: orphaned in-progress; back to ready")
                set_flow_label(i.number, "ready")
                i.labels = (i.labels - set(FLOW_LABELS)) | {"ready"}

    def worker_slots(self) -> int:
        return CONFIG["workers"] - sum(1 for r in self.runs if r.kind == "worker")

    # ---- actions

    def spawn_worker(self, issue: Issue, extra: str = "") -> None:
        n = str(issue.number)
        attempt = self.state.attempts.get(n, 0) + 1
        self.state.attempts[n] = attempt
        self.state.save()
        cwd = worktree(f"issue-{issue.number}", f"issue-{issue.number}", create_branch=True)
        prompt = f"/issue {issue.number} --orchestrated"
        if not extra:
            pr = pr_for(f"issue-{issue.number}")
            if pr and pr["state"].upper() == "OPEN":
                extra = (f"PR #{pr['number']} already exists for this issue"
                         + (" and the reviewer sent it back" if pr.get("verdict") == "send_back" else "")
                         + f". Read its reviews (`gh api repos/{REPO}/pulls/{pr['number']}/reviews`) and comments, "
                           "address every finding, push, and make sure the PR is marked ready. Do not open a second PR.")
        if extra:
            prompt += f"\n\n{extra}"
        set_flow_label(issue.number, "in-progress")
        self.runs.append(start_run("worker", issue.number, prompt, CONFIG["worker_model"], cwd, attempt))

    def spawn_reviewer(self, issue: int, pr: int) -> None:
        drop_worktree(f"issue-{issue}")
        cwd = worktree(f"review-{issue}", f"issue-{issue}", create_branch=False)
        rounds = self.state.review_rounds.get(str(issue), 0)
        set_flow_label(issue, "in-review")
        self.runs.append(start_run("reviewer", issue, f"/review {pr}", CONFIG["reviewer_model"], cwd, rounds + 1, pr))

    def spawn_orchestrator(self, issue: Issue, question: str) -> None:
        self.state.asked[str(issue.number)] = True
        self.state.save()
        prd = next(iter(sorted(PRD_DIR.glob(f"{self.milestone}*.md"))), None)
        prompt = (
            f"You are the orchestrator of the build of milestone `{self.milestone}` in {REPO}. "
            f"A worker on issue #{issue.number} asked a question it cannot settle itself. Answer it "
            f"ONLY from the PRD{f' at {prd.relative_to(ROOT)}' if prd else ''} and the issue text; invent "
            f"nothing. If the PRD settles it: run `gh issue comment {issue.number} --body '[answer] ...'`, "
            f"then `gh issue edit {issue.number} --remove-label blocked --add-label ready`. If it does "
            f"not: print exactly {UNRESOLVED} and change nothing.\n\nQuestion:\n{question}"
        )
        self.runs.append(start_run("orchestrator", issue.number, prompt, CONFIG["orchestrator_model"], ROOT, 1))

    def park(self, issue: int, reason: str) -> None:
        self.state.parked[str(issue)] = reason
        self.state.save()
        set_flow_label(issue, "blocked")
        comment(issue, f"**Parked by the build.** {reason}\n\nTo resume: fix or answer, then remove "
                       f"the `blocked` label and add `ready`; the next pass picks it up.")
        drop_worktree(f"issue-{issue}")
        drop_worktree(f"review-{issue}")
        log(f"#{issue} parked: {reason.splitlines()[0]}")

    def pause(self, reset_hint: str) -> None:
        minutes = CONFIG["pause_minutes"]
        until = dt.datetime.now() + dt.timedelta(minutes=minutes)
        self.state.paused_until = until.isoformat(timespec="seconds")
        self.state.save()
        for r in self.runs:
            r.proc.kill()
        self.runs.clear()
        log(f"usage limit hit (resets {reset_hint}); pausing {minutes} min until {until:%H:%M}")
        self.digest(f"Paused: usage limit (resets {reset_hint}). Resuming at {until:%Y-%m-%d %H:%M}.")

    def stop(self, reason: str) -> None:
        self.state.stopped = reason
        self.state.save()
        for r in self.runs:
            r.proc.kill()
        self.runs.clear()
        self.digest(f"**Stopped:** {reason}")

    # ---- outcomes

    def finish_worker(self, run: Run, code: int) -> None:
        n = str(run.issue)
        issue = next((i for i in milestone_issues(self.milestone) if i.number == run.issue), None)
        pr = pr_for(f"issue-{run.issue}")
        # A worker that set `blocked` is asking, whatever state its PR is in: a ready PR from an
        # earlier round must not send it to another reviewer while its question goes unread.
        asking = bool(issue) and "blocked" in issue.labels
        # Otherwise the PR, not the exit code, is the signal: a session that ends normally
        # exits 0 whether or not it got anywhere.
        if not asking and pr and pr["state"].upper() == "OPEN" and not pr["isDraft"]:
            log(f"#{run.issue}: ready PR #{pr['number']}")
            self.spawn_reviewer(run.issue, pr["number"])
            return
        if asking:
            question = next((c for c in reversed(issue_comments(run.issue)) if c.lstrip().startswith("[question]")), None)
            if question and not self.state.asked.get(n):
                log(f"#{run.issue}: worker asked; orchestrator gets one attempt")
                drop_worktree(f"issue-{run.issue}")
                self.spawn_orchestrator(issue, question)
                return
            self.park(run.issue, "The worker needs a decision the PRD does not settle. "
                                 "See the `[question]` comment above.")
            return
        tail = log_tail(run.log)
        if self.state.attempts.get(n, 0) < 2:
            log(f"#{run.issue}: worker failed (exit {code}); retrying once with its log tail")
            self.spawn_worker(issue or Issue(run.issue, "", set(), "", "OPEN"),
                              extra=f"Previous attempt failed (exit {code}). Its last lines:\n\n```\n{tail}\n```\n"
                                    "Diagnose before repeating it.")
        else:
            self.park(run.issue, f"Two worker attempts failed (last exit {code}). Log tail:\n\n```\n{tail}\n```")

    def finish_reviewer(self, run: Run, code: int) -> None:
        n = str(run.issue)
        pr = pr_for(f"issue-{run.issue}")
        merged = pr and pr["state"].upper() == "MERGED"
        sent_back = bool(pr) and ((pr.get("reviewDecision") or "").upper() == "CHANGES_REQUESTED"
                                  or pr.get("verdict") == "send_back")
        drop_worktree(f"review-{run.issue}")
        if merged:
            self.state.merged.append(run.issue)
            self.state.save()
            set_flow_label(run.issue, None)
            log(f"#{run.issue}: merged PR #{pr['number']}")
            ok, output = verify_main()
            if not ok:
                p0 = gh("issue", "create", "--title", f"[build] `{INTEGRATION}` red after merging #{pr['number']}",
                        "--label", "bug,P0", "--milestone", self.milestone,
                        "--body", f"`build.verify_main` failed on `{INTEGRATION}` right after PR #{pr['number']} "
                                  f"(issue #{run.issue}) merged. The build stopped here.\n\n```\n{output}\n```")
                self.stop(f"`{INTEGRATION}` is red after merging PR #{pr['number']}; filed {p0.strip()}")
            return
        if not sent_back:
            # The reviewer neither merged nor requested changes: it did not finish (crash,
            # timeout, usage). One more reviewer, then park — never blame the worker for it.
            key = f"reviewer-fail-{n}"
            fails = self.state.attempts.get(key, 0) + 1
            self.state.attempts[key] = fails
            self.state.save()
            if fails < 2 and pr:
                log(f"#{run.issue}: reviewer did not finish (exit {code}); running another reviewer")
                self.spawn_reviewer(run.issue, pr["number"])
            else:
                self.park(run.issue, f"Two reviewers did not finish on PR #{run.pr} (last exit {code}). "
                                     f"Log tail:\n\n```\n{log_tail(run.log)}\n```")
            return
        rounds = self.state.review_rounds.get(n, 0) + 1
        self.state.review_rounds[n] = rounds
        self.state.save()
        if rounds <= CONFIG["review_rounds"]:
            log(f"#{run.issue}: sent back by the reviewer (round {rounds})")
            self.spawn_worker(Issue(run.issue, "", set(), "", "OPEN"),
                              extra=f"The reviewer sent PR #{run.pr} back (round {rounds}). Read its review "
                                    f"comments (`gh pr view {run.pr} --comments` and `gh api repos/{REPO}/pulls/{run.pr}/reviews`), "
                                    "address every finding, push, and mark the PR ready again.")
        else:
            self.park(run.issue, f"The reviewer sent PR #{run.pr} back {rounds} times; the findings are on the PR.")

    def finish_orchestrator(self, run: Run, code: int) -> None:
        text = log_tail(run.log, 200)
        issue = next((i for i in milestone_issues(self.milestone) if i.number == run.issue), None)
        if code == 0 and UNRESOLVED not in text and issue and "ready" in issue.labels and "blocked" not in issue.labels:
            log(f"#{run.issue}: orchestrator answered from the PRD; re-queued")
            return
        self.park(run.issue, "The worker asked a question and the PRD does not answer it. "
                             "Answer the `[question]` comment yourself, then unpark.")

    # ---- digest

    def digest(self, headline: str) -> None:
        issues = {i.number: i for i in milestone_issues(self.milestone)}
        open_left = [i for i in issues.values() if i.state == "OPEN" and str(i.number) not in self.state.parked]
        lines = [f"### Build digest — {dt.datetime.now():%Y-%m-%d %H:%M}", "", headline, ""]
        lines.append(f"**Merged ({len(self.state.merged)})**")
        lines += [f"- #{n} {issues[n].title}" if n in issues else f"- #{n}" for n in self.state.merged] or ["- none"]
        lines.append("")
        lines.append(f"**Parked ({len(self.state.parked)})**")
        lines += [f"- #{n} — {r.splitlines()[0]}" for n, r in self.state.parked.items()] or ["- none"]
        lines.append("")
        lines.append(f"**Still open ({len(open_left)})**")
        lines += [f"- #{i.number} {i.title}" for i in open_left] or ["- none"]
        lines += ["", f"Worker attempts: {sum(self.state.attempts.values())} · review rounds sent back: "
                      f"{sum(self.state.review_rounds.values())} · started {self.state.started}"]
        comment(self.tracking, "\n".join(lines))
        log("digest posted")

    # ---- main loop

    def tick(self) -> bool:
        """One pass. Returns False when the build is finished or stopped."""
        if self.state.stopped:
            return False
        if self.state.paused_until:
            if dt.datetime.now() < dt.datetime.fromisoformat(self.state.paused_until):
                return True
            self.state.paused_until = None
            self.state.save()
            log("pause over; resuming")

        for run in list(self.runs):
            code = run.proc.poll()
            if code is None and run.timed_out():
                run.proc.kill()
                run.proc.wait()
                code = 124
                log(f"{run.kind} for #{run.issue} timed out")
            if code is None:
                continue
            self.runs.remove(run)
            reset = hit_usage_limit(run.log)
            if reset:
                self.state.attempts[str(run.issue)] = max(0, self.state.attempts.get(str(run.issue), 1) - 1)
                self.pause(reset)
                return True
            {"worker": self.finish_worker, "reviewer": self.finish_reviewer,
             "orchestrator": self.finish_orchestrator}[run.kind](run, code)
            if self.state.stopped:
                return False

        issues = milestone_issues(self.milestone)
        self.reconcile(issues)
        for issue in self.dispatchable(issues)[: max(0, self.worker_slots())]:
            self.spawn_worker(issue)

        if not self.runs and not self.dispatchable(issues):
            open_left = [i for i in issues if i.state == "OPEN" and str(i.number) not in self.state.parked]
            if open_left:
                self.digest(f"Finished this pass: {len(open_left)} issue(s) still open but not dispatchable "
                            "(blocked by a parked issue, or missing the `ready` label).")
            else:
                self.digest("**Finished.** Every issue of the milestone is merged or parked.")
            return False
        return True

    def run(self) -> int:
        log(f"build of `{self.milestone}` — workers={CONFIG['workers']} area_exclusive={CONFIG['area_exclusive']}")
        while self.tick():
            if self.once and not self.runs:
                break
            time.sleep(CONFIG["poll_seconds"])
        return 1 if self.state.stopped else 0


# --------------------------------------------------------------------------- commands

def cmd_start(slug: str) -> int:
    ensure_build_dir()
    MILESTONE_FILE.write_text(slug + "\n")
    if STATE_FILE.exists() and json.loads(STATE_FILE.read_text()).get("milestone") != slug:
        STATE_FILE.unlink()
    unit = f"claude-build-{ROOT.name.lower()}"
    cmd = [sys.executable, str(Path(__file__).resolve()), "run"]
    if shutil.which("systemd-run"):
        subprocess.run(["systemctl", "--user", "stop", unit], capture_output=True)
        subprocess.run(["systemctl", "--user", "reset-failed", unit], capture_output=True)
        proc = subprocess.run(["systemd-run", "--user", "--unit", unit, "--collect",
                               "-p", f"WorkingDirectory={ROOT}", "-E", f"PATH={os.environ.get('PATH', '')}",
                               "-E", f"HOME={os.environ.get('HOME', '')}", *cmd], capture_output=True, text=True)
        if proc.returncode != 0:
            print(proc.stderr.strip() or proc.stdout.strip(), file=sys.stderr)
            return proc.returncode
        print(f"started {unit}. Follow it with: journalctl --user -u {unit} -f")
        return 0
    logf = BUILD_DIR / "run.log"
    with open(logf, "a") as fh:
        subprocess.Popen(cmd, cwd=ROOT, stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
    print(f"started in the background (no systemd-run here). Log: {logf}")
    return 0


def cmd_run(milestone: str | None, once: bool) -> int:
    milestone = milestone or (MILESTONE_FILE.read_text().strip() if MILESTONE_FILE.exists() else "")
    if not milestone:
        sys.exit("build: no milestone — pass --milestone or run `build.py start <slug>`")
    preflight()
    return Build(milestone, once=once).run()


def cmd_status() -> int:
    if not STATE_FILE.exists():
        print("no build state")
        return 0
    s = json.loads(STATE_FILE.read_text())
    print(f"milestone {s['milestone']} — merged {len(s['merged'])}, parked {len(s['parked'])}, "
          f"attempts {sum(s['attempts'].values())}"
          + (f", paused until {s['paused_until']}" if s.get("paused_until") else "")
          + (f", STOPPED: {s['stopped']}" if s.get("stopped") else ""))
    unit = f"claude-build-{ROOT.name.lower()}"
    if shutil.which("systemctl"):
        subprocess.run(["systemctl", "--user", "--no-pager", "status", unit], check=False)
    return 0


def cmd_stop() -> int:
    unit = f"claude-build-{ROOT.name.lower()}"
    if shutil.which("systemctl"):
        subprocess.run(["systemctl", "--user", "stop", unit], check=False)
    print(f"stopped {unit}; worktrees under .claude/worktrees/ are kept for inspection")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start"); s.add_argument("slug")
    r = sub.add_parser("run"); r.add_argument("--milestone"); r.add_argument("--once", action="store_true")
    sub.add_parser("status"); sub.add_parser("stop")
    a = ap.parse_args()
    if a.cmd == "start":
        return cmd_start(a.slug)
    if a.cmd == "run":
        return cmd_run(a.milestone, a.once)
    if a.cmd == "status":
        return cmd_status()
    return cmd_stop()


if __name__ == "__main__":
    sys.exit(main())
