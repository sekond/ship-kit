#!/usr/bin/env python3
"""build_serial.py — the serial build loop of @@PROJECT@@: `scripts/build_serial.py <milestone>`.

Per open issue, in `Blocked by #N` order, in the one worktree .claude/worktrees/build: a worker session (one
retry with the log tail); the integration branch merged in, build.generated_check and build.verify_affected run,
pushed; the checks waited for; up to build.serial_review_rounds fresh reviews, each send-back to the worker again;
an approved head with green checks squash-merged, pinned to that commit. Else the issue is labelled `blocked` with
the reason, and so are its dependents. A usage limit sleeps until the reset. The end: one summary comment on the
tracking issue, exit 0 when all merged, else 1. State is GitHub only: a rerun continues, never a second PR.
"""
import datetime as dt, json, os, re, shlex, signal, subprocess, sys, time  # noqa: E401
from pathlib import Path
from zoneinfo import ZoneInfo

REPO, INTEGRATION = "@@REPO@@", "@@INTEGRATION_BRANCH@@"
CONFIG = json.loads(r'''@@BUILD_JSON@@''')
ROOT = Path(__file__).resolve().parent.parent
LOG_DIR, WT = ROOT / ".build" / "logs", ROOT / ".claude" / "worktrees" / "build"
TRACKING_PREFIX, FLOW_LABELS = "Build: ", ("ready", "in-progress", "in-review", "blocked")
BLOCKED_BY = re.compile(r"^[ \t]*(?:[-*+][ \t]+)?\**blocked[ -]by\**:?\**[ \t]+((?:#\d+[, \t]*(?:and[ \t]+)?)+)", re.I | re.M)
USAGE_LIMIT = re.compile(r"usage limit|rate limit|out of extra usage|limit reached|hit your [\w -]*limit|"
                         r"\d+-hour limit|weekly limit|resets? (?:at|in) |resets \d", re.I)
RESET_AT = re.compile(r"resets?\s+(?:at\s+|in\s+)?([^.\n·]+)", re.I)
VERDICT = re.compile(r"^\s*\**\s*(changes requested|send(?:ing)? back|approved?)\b", re.I)
POLL, LIMIT_PAUSES = 30, 8          # seconds between check reads; usage-limit sleeps allowed for one step
os.environ.setdefault("GIT_TERMINAL_PROMPT", "0")
now, sleep = (lambda: dt.datetime.now(dt.timezone.utc)), time.sleep     # the tests replace both
log = lambda msg: print(f"[build] {msg}", flush=True)                    # noqa: E731 — plain lines for the journal
git = lambda *args, check=True: sh(["git", *args], cwd=WT, check=check)  # noqa: E731 — git in the build worktree

class Stats:                        # what the summary says about one issue
    def __init__(self, number: int, title: str, outcome: str = "", reason: str = ""):
        self.number, self.title, self.outcome, self.reason = number, title, outcome, reason
        self.minutes, self.reviews, self.denials, self.ci, self.tail = 0.0, 0, 0, set(), ""

def sh(args, cwd: Path | None = None, check: bool = True, timeout: float | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(args, cwd=cwd or ROOT, capture_output=True, text=True, check=check, timeout=timeout, shell=isinstance(args, str),
                          env={k: v for k, v in os.environ.items() if not k.startswith("GIT_CONFIG_")})

def gh(*args: str, check: bool = True, js: bool = False):
    out = sh(["gh", *args], check=check).stdout
    return (json.loads(out) if out.strip() else []) if js else out

def blockers(issue: dict) -> list[int]:
    found = {int(n) for m in BLOCKED_BY.finditer(issue.get("body") or "") for n in re.findall(r"#(\d+)", m.group(1))}
    return sorted(found - {issue["number"]})

def set_flow_label(n: int, label: str | None) -> None:
    gh("issue", "edit", str(n), *[a for l in FLOW_LABELS for a in ("--add-label" if l == label else "--remove-label", l)], check=False)

def comment(n: int, body: str) -> None:
    env = (ROOT / ".env").read_text().splitlines() if (ROOT / ".env").is_file() else []     # its values never reach GitHub
    for v in sorted({l.split("=", 1)[1].strip().strip("'\"") for l in env if "=" in l and not l.lstrip().startswith("#")}, key=len, reverse=True):
        body = body.replace(v, "[redacted]") if len(v) >= 6 else body
    gh("issue", "comment", str(n), "--body", body[:60000], check=False)       # GitHub refuses more than 65536

def tracking_issue(milestone: str) -> int:
    title = f"{TRACKING_PREFIX}{milestone}"           # outside the milestone, created once
    found = [r["number"] for r in gh("issue", "list", "--search", f'in:title "{title}"', "--state", "all", "--json", "number,title", js=True) if r["title"] == title]
    return found[0] if found else int(gh("issue", "create", "--title", title, "--label", "chore,no-changelog", "--body", "The build posts its summary here.").strip().rsplit("/", 1)[-1])

def pr_for(n: int) -> dict | None:
    return (gh("pr", "list", "--head", f"issue-{n}", "--state", "all", "--limit", "1", "--json", "number,isDraft,state,headRefOid", js=True) or [None])[0]

def verdicts(pr: int) -> list[tuple]:
    """(commit, verdict, body) per review, oldest first; /review's first line is `**Approved.**` or `**Changes requested.**`."""
    rows = sorted(gh("api", f"repos/{REPO}/pulls/{pr}/reviews", js=True), key=lambda r: r.get("submitted_at") or "")
    return [(r.get("commit_id"), (m := VERDICT.match(r.get("body") or "")) and
             ("approve" if m.group(1).lower().startswith("approv") else "send_back"), r.get("body") or "") for r in rows]

def pr_verdict(pr: dict) -> str | None:
    return ([v for commit, v, _ in verdicts(pr["number"]) if commit == pr["headRefOid"] and v] or [None])[-1]

def head_checks(sha: str) -> tuple[str, list[str]]:
    """green|pending|red|none: build.required_checks (never run or only skipped = pending), else all that ran."""
    runs = gh("api", f"repos/{REPO}/commits/{sha}/check-runs?per_page=100", js=True)
    latest = {r.get("name"): r for r in sorted(runs.get("check_runs", []) if isinstance(runs, dict) else [],
              key=lambda r: r.get("completed_at") or "~") if r.get("conclusion") not in ("skipped", "neutral")}
    names = CONFIG.get("required_checks") or sorted(latest)
    pending = [x for x in names if x not in latest or latest[x].get("status") != "completed"]
    red = [x for x in names if x not in pending and latest[x].get("conclusion") != "success"]
    return ("none", []) if not names else ("red", red) if red else ("pending", pending) if pending else ("green", names)

def wait_checks(sha: str, st: Stats) -> tuple[str, list[str]]:
    """Until the checks on `sha` finish or build.check_timeout_min passes; no checks at all for 3 min is `none`."""
    st.ci.add(sha)
    start, limit = now(), float(CONFIG.get("check_timeout_min", 15)) * 60
    while True:
        status, names = head_checks(sha)
        waited = (now() - start).total_seconds()
        if status in ("green", "red") or (status == "none" and waited >= min(180, limit)) or waited >= limit:
            return (status if status != "pending" else "still pending"), names
        sleep(POLL)

def claude_cmd(prompt: str, model: str) -> list[str]:
    """The one place a session's command is built. Never with permission checks switched off.
    `--max-turns` is missing from `claude --help` (2.1.327) but accepted and enforced: a session over it ends
    with the result subtype error_max_turns."""
    return ["claude", "-p", prompt, "--model", model, "--permission-mode", "auto", "--max-turns", str(CONFIG.get("max_turns", 200)),
            "--max-budget-usd", str(CONFIG.get("max_budget_usd", 25)), "--output-format", "stream-json", "--verbose"]

def one_session(kind: str, n: int, prompt: str) -> tuple[str, str, str, int]:
    """One session in the worktree: (error or "", usage-limit text or "", log tail, permission denials)."""
    path = LOG_DIR / f"{kind}-{n}.{1 + len(list(LOG_DIR.glob(f'{kind}-{n}.*.log')))}.log"
    minutes, cmd = float(CONFIG.get(f"{kind}_timeout_min", 30)), claude_cmd(prompt, CONFIG.get(f"{kind}_model", "claude-sonnet-5-5"))
    log(f"#{n}: {kind} session ({path.name})")
    with open(path, "w") as fh:
        fh.write("$ " + json.dumps(cmd) + "\n")
        fh.flush()
        proc = subprocess.Popen(cmd, cwd=WT, stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
        try:
            code = proc.wait(timeout=minutes * 60)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            code = proc.wait() and None
    text, result, lines = [], {}, path.read_text(errors="replace").splitlines()[1:]
    for line in lines:                                                  # stream-json: one event per line
        ev = json.loads(line) if line.startswith("{") and line.endswith("}") else {"raw": line}
        result = ev if ev.get("type") == "result" else result
        text += [b.get("text") or f"$ {(b.get('input') or {}).get('command') or b.get('name')}"
                 for b in ((ev.get("message") or {}).get("content") or [] if ev.get("type") == "assistant" else [])]
        text += [ev["raw"]] if "raw" in ev else [str(ev.get("result"))] if ev is result else []
    errors = " ".join(str(e) for e in result.get("errors") or [])     # e.g. "Reached maximum number of turns (200)"
    failed = f"{result.get('result') or ''} {result.get('error') or ''} {errors}".strip() if result.get("is_error") else ""
    error = f"timed out after {minutes:g} min" if code is None else failed or (f"exited with {code}" if code else "")
    said = failed or ("\n".join([l for l in lines if not l.startswith("{")][-60:]) if code and not result else "")   # never its prose
    return (error, said if USAGE_LIMIT.search(said) else "", "\n".join("\n".join(text).splitlines()[-40:])[-6000:],
            len(result.get("permission_denials") or []))

def until_reset(text: str) -> float:
    """Seconds until the reset the CLI named ("3pm (Europe/Berlin)", "10:50am (UTC)"); one hour if unreadable."""
    m = re.search(r"\b(\d{1,2})(?::(\d\d))?\s*([ap]m)?\b\s*(?:\(([^)]+)\))?", r.group(1) if (r := RESET_AT.search(text)) else "", re.I)
    if not m or not (m.group(2) or m.group(3)):
        return 3600.0
    hour = int(m.group(1)) % 12 + (12 if m.group(3).lower() == "pm" else 0) if m.group(3) else int(m.group(1))
    try:
        local = now().astimezone(ZoneInfo(m.group(4)) if m.group(4) else None)
        at = local.replace(hour=hour, minute=int(m.group(2) or 0), second=0, microsecond=0)
    except (ValueError, KeyError):
        return 3600.0
    return max(300.0, (at + dt.timedelta(days=1 if at <= local else 0) - local).total_seconds() + 60)

def session(kind: str, n: int, prompt: str, st: Stats) -> str:    # the error or ""; a usage limit repeats the step
    for _ in range(LIMIT_PAUSES):
        error, limit, st.tail, denials = one_session(kind, n, prompt)
        st.denials += denials
        if not limit:
            return error
        log(f"#{n}: usage limit ({limit[:80]}); sleeping {until_reset(limit) / 60:.0f} min, then the same {kind} step again")
        sleep(until_reset(limit))
    return f"usage limit {LIMIT_PAUSES} times in a row"

def checkout(n: int) -> None:
    """The worktree on issue-N exactly as on origin (a new branch starts at the integration branch)."""
    sh(["git", "fetch", "-q", "--prune", "origin"])
    if not (WT / ".git").exists():
        sh(["git", "worktree", "add", "-q", "--force", "--detach", str(WT), f"origin/{INTEGRATION}"])
    remote = git("ls-remote", "--heads", "origin", f"issue-{n}").stdout.strip()
    git("checkout", "-q", "-f", "--no-track", "-B", f"issue-{n}", f"origin/issue-{n}" if remote else f"origin/{INTEGRATION}")
    git("clean", "-fdq")

def run_cmd(cmd: str) -> str | None:
    """A configured shell command in the worktree: None or the end of its output (a file: a leftover process holds no pipe)."""
    with open(LOG_DIR / "command.log", "w+") as out:
        code = subprocess.run(cmd, shell=True, cwd=WT, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                              timeout=float(CONFIG.get("worker_timeout_min", 90)) * 60).returncode
        return None if code == 0 else "\n".join(Path(out.name).read_text(errors="replace").splitlines()[-30:]) or f"exit {code}"

def prepare(n: int) -> str | None:
    """Integration branch merged in, generated files rebuilt, affected tests green, pushed. None or the problem."""
    checkout(n)
    if git("merge", "-q", "--no-edit", f"origin/{INTEGRATION}", check=False).returncode:
        git("merge", "--abort", check=False)
        return f"`origin/{INTEGRATION}` does not merge cleanly into issue-{n}: merge it, resolve the conflict, push."
    if (gen := CONFIG.get("generated_check")) and run_cmd(gen):
        git("add", "-A")
        git("commit", "-q", "-m", f"[#{n}] Regenerate derived files", check=False)
        if out := run_cmd(gen):
            return f"build.generated_check still fails after committing what it rebuilt:\n{out}"
    paths = git("diff", "--name-only", "--diff-filter=d", f"origin/{INTEGRATION}...HEAD").stdout.split()
    if (aff := CONFIG.get("verify_affected")) and paths and (out := run_cmd(f"{aff} {shlex.join(paths)}")):
        return f"build.verify_affected failed:\n{out}"
    if git("rev-parse", "HEAD").stdout != git("rev-parse", f"origin/issue-{n}").stdout:
        git("push", "-q", "origin", f"HEAD:issue-{n}")
    return None

def deliver(n: int, extra: str, st: Stats, skip_worker: bool = False) -> tuple[dict | None, str | None]:
    """Worker session until its ready PR is prepared and green; one retry with the problem and the log tail."""
    problem, pr, error = None, None, ""
    for attempt in (1, 2):
        if not (skip_worker and attempt == 1):
            checkout(n) if attempt == 1 else None      # a retry continues from what the last attempt left
            set_flow_label(n, "in-progress")
            error = session("worker", n, f"/issue {n} --orchestrated" + (f"\n\n{extra}" if extra else ""), st)
            if "blocked" in {l["name"] for l in gh("issue", "view", str(n), "--json", "labels", js=True)["labels"]}:
                return None, "The worker stopped and asked a question (its `[question]` comment is above); nobody answers it during the build."
        pr = pr_for(n)
        if not pr or pr["state"] != "OPEN" or pr["isDraft"]:
            problem = error or f"the session ended without a ready PR for issue-{n}"
        elif not (problem := prepare(n)):
            status, names = wait_checks(git("rev-parse", "HEAD").stdout.strip(), st)
            problem = None if status in ("green", "none") else f"the check(s) {', '.join(names)} are {status} on the PR head"
        if not problem:
            return pr_for(n), None
        extra = f"The previous attempt did not finish: {problem}\n\nThe end of its log:\n{st.tail}"
    return pr, problem

def build_issue(n: int, st: Stats) -> str | None:
    rounds_max, pr = int(CONFIG.get("serial_review_rounds", 2)), pr_for(n)
    if pr and pr["state"] != "OPEN":
        return None if pr["state"] == "MERGED" else f"PR #{pr['number']} was closed without a merge."
    v = pr_verdict(pr) if pr else None
    while v != "approve":
        backs = [body for _, verdict, body in verdicts(pr["number"]) if verdict == "send_back"] if pr else []
        if st.reviews >= rounds_max:
            return (f"PR #{pr['number']} got {st.reviews} review(s) in this run and none approved its head (build.serial_review_rounds "
                    f"is {rounds_max}). The last findings:\n\n{backs[-1] if backs else '(no review gave a verdict)'}")
        if v == "send_back" or not pr or pr["isDraft"] or not st.ci:
            extra = "" if not pr else f"PR #{pr['number']} " + (f"was sent back. Address every finding below, push, keep it ready.\n\n{backs[-1]}\n\n"
                if v == "send_back" else "already exists. Read its reviews and comments, finish, push, mark it ready. ") + "Do not open a second PR."
            pr, problem = deliver(n, extra, st, skip_worker=bool(pr) and not pr["isDraft"] and v is None)
            if problem:
                return problem
        checkout(n)                                  # the reviewer starts from the pushed head
        set_flow_label(n, "in-review")
        st.reviews += 1
        session("reviewer", n, f"/review {pr['number']}\n\nReview depth: full. The checks have finished green on the head; "
                               "the build merges only the head you approve, after you end.", st)
        v = pr_verdict(pr := pr_for(n))
    status, names = wait_checks(head := pr["headRefOid"], st)
    if status not in ("green", "none"):
        return f"PR #{pr['number']} is approved, but its check(s) {', '.join(names)} are {status} on {head[:7]}."
    p = sh(["gh", "api", "-X", "PUT", f"repos/{REPO}/pulls/{pr['number']}/merge", "-f", "merge_method=squash", "-f", f"sha={head}"], check=False)
    if p.returncode:
        return f"GitHub refused the merge of PR #{pr['number']}: {(p.stderr or p.stdout).strip()[-300:]}"
    log(f"#{n}: merged PR #{pr['number']}")
    set_flow_label(n, None)
    gh("issue", "close", str(n), check=False)         # `Closes #N` acts only on the default branch
    sh(["git", "fetch", "-q", "origin", INTEGRATION])
    return None

def block(st: Stats, reason: str) -> None:
    st.outcome, st.reason = "blocked", reason
    set_flow_label(st.number, "blocked")
    comment(st.number, f"**Blocked by the build.** {reason}" + (f"\n\nThe end of the last session's log:\n\n~~~\n{st.tail}\n~~~" if st.tail else "")
            + "\n\nTo continue: fix or answer, swap `blocked` for `ready`, start the build again.")
    log(f"#{st.number}: blocked: {reason.splitlines()[0]}")

def summary(milestone: str, rows: list[Stats]) -> str:
    lines = [f"### Build summary: `{milestone}`", "", f"**{sum(r.outcome == 'merged' for r in rows)} merged, {sum(r.outcome != 'merged' for r in rows)} blocked.**",
             "", "| Issue | Result | Minutes | Review rounds | CI runs | Permission denials |", "|---|---|---|---|---|---|"]
    lines += [f"| #{r.number} {r.title} | {'merged' if r.outcome == 'merged' else 'blocked: ' + r.reason.splitlines()[0][:140]} "
              f"| {r.minutes:.0f} | {r.reviews} | {len(r.ci)} | {r.denials} |" for r in rows]
    return "\n".join(lines + ["", "Permission denials: the entries in `permission_denials` of the sessions' result records. Deny-rule "
                         "hits count there; whether auto mode's classifier blocks do is not yet observed."])

def dependency_order(issues: dict, todo: list[int]) -> list[int]:
    """Blockers first (by depth of the `Blocked by` chain), then by number; a cycle is cut where it closes."""
    depth: dict[int, int] = {}
    def d(n: int, path: tuple = ()) -> int:
        if n not in depth:
            depth[n] = 0 if n in path else 1 + max([d(b, path + (n,)) for b in blockers(issues[n]) if b in todo], default=-1)
        return depth[n]
    return sorted(todo, key=lambda n: (d(n), n))

def run(milestone: str) -> int:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    (ROOT / ".build" / ".gitignore").write_text("*\n")
    rows = gh("issue", "list", "--milestone", milestone, "--state", "all", "--limit", "200", "--json", "number,title,labels,body,state", js=True)
    issues = {r["number"]: r for r in rows if not r["title"].startswith(TRACKING_PREFIX)}
    todo, tracking, stats = sorted(n for n, i in issues.items() if i["state"].upper() == "OPEN"), tracking_issue(milestone), {}
    log(f"milestone {milestone}: {len(todo)} open issue(s), tracking issue #{tracking}")
    for n in dependency_order(issues, todo):
        st = stats[n] = Stats(n, issues[n]["title"])
        if "blocked" in {l["name"] for l in issues[n]["labels"]}:
            st.outcome, st.reason = "blocked", "labelled `blocked` before this run"
            continue
        bs = blockers(issues[n])
        reason = ([f"Blocked by #{b}, which is blocked." for b in bs if b in stats and stats[b].outcome == "blocked"] +
                  [f"Blocked by #{b}, which waits for it in turn (a `Blocked by` cycle)." for b in bs if b in todo and b not in stats] +
                  [f"Blocked by #{b}, open outside milestone `{milestone}`." for b in bs if b not in issues and '"OPEN"' in gh("issue", "view", str(b), "--json", "state", check=False)])
        if reason:
            block(st, reason[0])
            continue
        log(f"#{n}: start ({st.title})")
        started = time.monotonic()
        try:
            problem = build_issue(n, st)
        except Exception as e:  # noqa: BLE001 — one issue's failure never ends the run
            problem = f"the build loop failed on this issue: {e!r} {getattr(e, 'stderr', '') or ''}".strip()
        st.minutes = (time.monotonic() - started) / 60
        if problem:
            block(st, problem)
        else:
            st.outcome = "merged"
    ordered = [stats[n] for n in todo]
    comment(tracking, summary(milestone, ordered))
    log(f"milestone {milestone}: {sum(r.outcome == 'merged' for r in ordered)} merged, {(blocked := sum(r.outcome != 'merged' for r in ordered))} blocked")
    return 1 if blocked else 0

if __name__ == "__main__":
    sys.exit(run(sys.argv[1]) if len(sys.argv) == 2 and not sys.argv[1].startswith("-") else __doc__)
