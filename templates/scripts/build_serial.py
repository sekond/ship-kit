#!/usr/bin/env python3
"""build_serial.py — the serial build loop of @@PROJECT@@: `scripts/build_serial.py <milestone>`.

Per open issue, in `Blocked by #N` order, in the one worktree .claude/worktrees/build: a worker session
(one retry with the log tail); the integration branch merged in, build.generated_check and
build.verify_affected run, pushed; the checks waited for; up to build.serial_review_rounds fresh reviews,
each send-back to the worker again; an approved head with green checks squash-merged, pinned to that
commit. Else the issue is labelled `blocked` with the reason, and so are its dependents. A usage limit
sleeps until the reset. The end: one summary comment on the tracking issue, exit 0 when all merged,
else 1. State is GitHub only: a rerun continues, never a second PR.
"""
import datetime as dt, json, os, re, shlex, signal, subprocess, sys, time  # noqa: E401
from pathlib import Path
from zoneinfo import ZoneInfo

REPO, INTEGRATION = "@@REPO@@", "@@INTEGRATION_BRANCH@@"
CONFIG = json.loads(r'''@@BUILD_JSON@@''')
ROOT = Path(__file__).resolve().parent.parent
LOG_DIR, WT = ROOT / ".build" / "logs", ROOT / ".claude" / "worktrees" / "build"
TRACKING_PREFIX, FLOW_LABELS = "Build: ", ("ready", "in-progress", "in-review", "blocked")
BLOCKED_BY = re.compile(r"^[ \t]*(?:[-*+][ \t]+)?\**blocked[ -]by\**:?\**[ \t]+"
                        r"((?:#\d+[, \t]*(?:and[ \t]+)?)+)", re.I | re.M)
USAGE_LIMIT = re.compile(r"usage limit|rate limit|out of extra usage|limit reached|hit your [\w -]*limit|"
                         r"\d+-hour limit|weekly limit|resets? (?:at|in) |resets \d", re.I)
RESET_AT = re.compile(r"resets?\s+(?:at\s+|in\s+)?([^.\n·]+)", re.I)
VERDICT = re.compile(r"^\s*\**\s*(changes requested|send(?:ing)? back|approved?)\b", re.I)
POLL, LIMIT_PAUSES = 30, 8    # seconds between reads of the checks; usage-limit sleeps in a row for one step
os.environ.setdefault("GIT_TERMINAL_PROMPT", "0")


def now() -> dt.datetime:  # the tests replace now and sleep
    return dt.datetime.now(dt.timezone.utc)


sleep = time.sleep


def log(msg: str) -> None:
    print(f"[build] {msg}", flush=True)  # plain lines for the journal


class Stats:                       # what the summary says about one issue
    def __init__(self, number: int, title: str, outcome: str = "", reason: str = ""):
        self.number, self.title, self.outcome, self.reason = number, title, outcome, reason
        self.minutes, self.reviews, self.denials, self.ci, self.tail = 0.0, 0, 0, set(), ""


def sh(args, cwd: Path | None = None, check: bool = True,
       timeout: float | None = None) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_CONFIG_")}
    return subprocess.run(args, cwd=cwd or ROOT, capture_output=True, text=True, check=check,
                          timeout=timeout, shell=isinstance(args, str), env=env)


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess:   # git in the build worktree
    return sh(["git", *args], cwd=WT, check=check)


def gh(*args: str, check: bool = True, js: bool = False):
    out = sh(["gh", *args], check=check).stdout
    if not js:
        return out
    return json.loads(out) if out.strip() else []


def blockers(issue: dict) -> list[int]:
    found = set()
    for m in BLOCKED_BY.finditer(issue.get("body") or ""):
        found |= {int(n) for n in re.findall(r"#(\d+)", m.group(1))}
    return sorted(found - {issue["number"]})


def set_flow_label(n: int, label: str | None) -> None:
    args = []
    for name in FLOW_LABELS:
        args += ["--add-label" if name == label else "--remove-label", name]
    gh("issue", "edit", str(n), *args, check=False)


def comment(n: int, body: str) -> None:
    """One comment on issue n; the values in .env never reach GitHub."""
    env_file = ROOT / ".env"
    values = set()
    for line in env_file.read_text().splitlines() if env_file.is_file() else []:
        if "=" in line and not line.lstrip().startswith("#"):
            values.add(line.split("=", 1)[1].strip().strip("'\""))
    for value in sorted(values, key=len, reverse=True):
        if len(value) >= 6:
            body = body.replace(value, "[redacted]")
    gh("issue", "comment", str(n), "--body", body[:60000], check=False)  # GitHub refuses more than 65536


def tracking_issue(milestone: str) -> int:
    """The `Build: <milestone>` issue, outside the milestone, created once."""
    title = f"{TRACKING_PREFIX}{milestone}"
    rows = gh("issue", "list", "--search", f'in:title "{title}"', "--state", "all",
              "--json", "number,title", js=True)
    found = [r["number"] for r in rows if r["title"] == title]
    if found:
        return found[0]
    url = gh("issue", "create", "--title", title, "--label", "chore,no-changelog",
             "--body", "The build posts its summary here.")
    return int(url.strip().rsplit("/", 1)[-1])


def pr_for(n: int) -> dict | None:
    rows = gh("pr", "list", "--head", f"issue-{n}", "--state", "all", "--limit", "1",
              "--json", "number,isDraft,state,headRefOid", js=True)
    return rows[0] if rows else None


def verdicts(pr: int) -> list[tuple]:
    """(commit, verdict, body) per review, oldest first; verdict is approve, send_back or None.
    /review's first line is `**Approved.**` or `**Changes requested.**`."""
    rows = gh("api", f"repos/{REPO}/pulls/{pr}/reviews", js=True)
    out = []
    for r in sorted(rows, key=lambda r: r.get("submitted_at") or ""):
        body = r.get("body") or ""
        m = VERDICT.match(body)
        verdict = None
        if m:
            verdict = "approve" if m.group(1).lower().startswith("approv") else "send_back"
        out.append((r.get("commit_id"), verdict, body))
    return out


def pr_verdict(pr: dict) -> str | None:                 # the last verdict on the PR's current head
    on_head = [v for commit, v, _ in verdicts(pr["number"]) if commit == pr["headRefOid"] and v]
    return on_head[-1] if on_head else None


def head_checks(sha: str) -> tuple[str, list[str]]:
    """green|pending|red|none: build.required_checks (never run or only skipped = pending), else all
    that ran."""
    runs = gh("api", f"repos/{REPO}/commits/{sha}/check-runs?per_page=100", js=True)
    check_runs = runs.get("check_runs", []) if isinstance(runs, dict) else []
    latest = {}                                   # name -> its latest run that was not skipped
    for r in sorted(check_runs, key=lambda r: r.get("completed_at") or "~"):
        if r.get("conclusion") not in ("skipped", "neutral"):
            latest[r.get("name")] = r
    names = CONFIG.get("required_checks") or sorted(latest)
    pending = [x for x in names if x not in latest or latest[x].get("status") != "completed"]
    red = [x for x in names if x not in pending and latest[x].get("conclusion") != "success"]
    if not names:
        return "none", []
    if red:
        return "red", red
    if pending:
        return "pending", pending
    return "green", names


def wait_checks(sha: str, st: Stats) -> tuple[str, list[str]]:
    """Until the checks on `sha` finish or build.check_timeout_min passes; no checks at all for 3 min
    is `none`."""
    st.ci.add(sha)
    start, limit = now(), float(CONFIG.get("check_timeout_min", 15)) * 60
    while True:
        status, names = head_checks(sha)
        waited = (now() - start).total_seconds()
        no_checks = status == "none" and waited >= min(180, limit)
        if status in ("green", "red") or no_checks or waited >= limit:
            return ("still pending" if status == "pending" else status), names
        sleep(POLL)


def claude_cmd(prompt: str, model: str) -> list[str]:
    """The one place a session's command is built. Never with permission checks switched off.
    `--max-turns` is missing from `claude --help` (2.1.327) but accepted and enforced: a session over it ends
    with the result subtype error_max_turns."""
    return ["claude", "-p", prompt, "--model", model, "--permission-mode", "auto",
            "--max-turns", str(CONFIG.get("max_turns", 200)),
            "--max-budget-usd", str(CONFIG.get("max_budget_usd", 25)),
            "--output-format", "stream-json", "--verbose"]


def one_session(kind: str, n: int, prompt: str) -> tuple[str, str, str, int]:
    """One session in the worktree: (error or "", usage-limit text or "", log tail, permission denials)."""
    path = LOG_DIR / f"{kind}-{n}.{1 + len(list(LOG_DIR.glob(f'{kind}-{n}.*.log')))}.log"
    minutes = float(CONFIG.get(f"{kind}_timeout_min", 30))
    cmd = claude_cmd(prompt, CONFIG.get(f"{kind}_model", "claude-sonnet-5-5"))
    log(f"#{n}: {kind} session ({path.name})")
    with open(path, "w") as fh:
        fh.write("$ " + json.dumps(cmd) + "\n")
        fh.flush()
        proc = subprocess.Popen(cmd, cwd=WT, stdout=fh, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, start_new_session=True)
        try:
            code = proc.wait(timeout=minutes * 60)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            code = None
    lines = path.read_text(errors="replace").splitlines()[1:]
    text, result = [], {}
    for line in lines:                            # stream-json: one event per line
        ev = json.loads(line) if line.startswith("{") and line.endswith("}") else {"raw": line}
        if ev.get("type") == "result":
            result = ev
        if ev.get("type") == "assistant":
            for block in (ev.get("message") or {}).get("content") or []:
                command = (block.get("input") or {}).get("command") or block.get("name")
                text.append(block.get("text") or f"$ {command}")
        if "raw" in ev:
            text.append(ev["raw"])
        elif ev is result:
            text.append(str(ev.get("result")))
    errors = " ".join(str(e) for e in result.get("errors") or [])  # "Reached maximum number of turns (200)"
    failed = ""
    if result.get("is_error"):
        failed = f"{result.get('result') or ''} {result.get('error') or ''} {errors}".strip()
    if code is None:
        error = f"timed out after {minutes:g} min"
    else:
        error = failed or (f"exited with {code}" if code else "")
    said = failed                                 # a usage limit is the CLI's own failure, never its prose
    if not said and code and not result:
        said = "\n".join([line for line in lines if not line.startswith("{")][-60:])
    limit = said if USAGE_LIMIT.search(said) else ""
    tail = "\n".join("\n".join(text).splitlines()[-40:])[-6000:]
    return error, limit, tail, len(result.get("permission_denials") or [])


def until_reset(text: str) -> float:
    """Seconds until the reset the CLI named ("3pm (Europe/Berlin)", "10:50am (UTC)"); one hour if
    unreadable."""
    named = RESET_AT.search(text)
    m = re.search(r"\b(\d{1,2})(?::(\d\d))?\s*([ap]m)?\b\s*(?:\(([^)]+)\))?",
                  named.group(1) if named else "", re.I)
    if not m or not (m.group(2) or m.group(3)):
        return 3600.0
    hour = int(m.group(1))
    if m.group(3):
        hour = hour % 12 + (12 if m.group(3).lower() == "pm" else 0)
    try:
        local = now().astimezone(ZoneInfo(m.group(4)) if m.group(4) else None)
        at = local.replace(hour=hour, minute=int(m.group(2) or 0), second=0, microsecond=0)
    except (ValueError, KeyError):
        return 3600.0
    if at <= local:
        at += dt.timedelta(days=1)
    return max(300.0, (at - local).total_seconds() + 60)


def session(kind: str, n: int, prompt: str, st: Stats) -> str:
    """One session step: the error or "". A usage limit sleeps until the reset and repeats the step."""
    for _ in range(LIMIT_PAUSES):
        error, limit, st.tail, denials = one_session(kind, n, prompt)
        st.denials += denials
        if not limit:
            return error
        wait = until_reset(limit)
        log(f"#{n}: usage limit ({limit[:80]}); sleeping {wait / 60:.0f} min, "
            f"then the same {kind} step again")
        sleep(wait)
    return f"usage limit {LIMIT_PAUSES} times in a row"


def checkout(n: int) -> None:
    """The worktree on issue-N exactly as on origin (a new branch starts at the integration branch)."""
    sh(["git", "fetch", "-q", "--prune", "origin"])
    if not (WT / ".git").exists():
        sh(["git", "worktree", "add", "-q", "--force", "--detach", str(WT), f"origin/{INTEGRATION}"])
    remote = git("ls-remote", "--heads", "origin", f"issue-{n}").stdout.strip()
    start = f"origin/issue-{n}" if remote else f"origin/{INTEGRATION}"
    git("checkout", "-q", "-f", "--no-track", "-B", f"issue-{n}", start)
    git("clean", "-fdq")


def run_cmd(cmd: str) -> str | None:
    """A configured shell command in the worktree: None, or the end of its output. The output goes to a
    file, so a process it leaves behind holds no pipe open."""
    timeout = float(CONFIG.get("worker_timeout_min", 90)) * 60
    with open(LOG_DIR / "command.log", "w+") as out:
        code = subprocess.run(cmd, shell=True, cwd=WT, stdout=out, stderr=subprocess.STDOUT,
                              stdin=subprocess.DEVNULL, timeout=timeout).returncode
        if code == 0:
            return None
        return "\n".join(Path(out.name).read_text(errors="replace").splitlines()[-30:]) or f"exit {code}"


def prepare(n: int) -> str | None:
    """Integration branch merged in, generated files rebuilt, affected tests green, pushed.
    None or the problem."""
    checkout(n)
    if git("merge", "-q", "--no-edit", f"origin/{INTEGRATION}", check=False).returncode:
        git("merge", "--abort", check=False)
        return (f"`origin/{INTEGRATION}` does not merge cleanly into issue-{n}: "
                "merge it, resolve the conflict, push.")
    generated = CONFIG.get("generated_check")
    if generated and run_cmd(generated):
        git("add", "-A")
        git("commit", "-q", "-m", f"[#{n}] Regenerate derived files", check=False)
        out = run_cmd(generated)
        if out:
            return f"build.generated_check still fails after committing what it rebuilt:\n{out}"
    paths = git("diff", "--name-only", "--diff-filter=d", f"origin/{INTEGRATION}...HEAD").stdout.split()
    affected = CONFIG.get("verify_affected")
    if affected and paths:
        out = run_cmd(f"{affected} {shlex.join(paths)}")
        if out:
            return f"build.verify_affected failed:\n{out}"
    if git("rev-parse", "HEAD").stdout != git("rev-parse", f"origin/issue-{n}").stdout:
        git("push", "-q", "origin", f"HEAD:issue-{n}")
    return None


def deliver(n: int, extra: str, st: Stats, skip_worker: bool = False) -> tuple[dict | None, str | None]:
    """Worker session until its ready PR is prepared and green; one retry with the problem and the
    log tail."""
    problem, pr, error = None, None, ""
    for attempt in (1, 2):
        if not (skip_worker and attempt == 1):
            if attempt == 1:
                checkout(n)                       # a retry continues from what the last attempt left
            set_flow_label(n, "in-progress")
            error = session("worker", n, f"/issue {n} --orchestrated" + (f"\n\n{extra}" if extra else ""), st)
            labels = gh("issue", "view", str(n), "--json", "labels", js=True)["labels"]
            if "blocked" in {label["name"] for label in labels}:
                return None, ("The worker stopped and asked a question (its `[question]` comment is above); "
                              "nobody answers it during the build.")
        pr = pr_for(n)
        if not pr or pr["state"] != "OPEN" or pr["isDraft"]:
            problem = error or f"the session ended without a ready PR for issue-{n}"
        else:
            problem = prepare(n)
            if not problem:
                status, names = wait_checks(git("rev-parse", "HEAD").stdout.strip(), st)
                if status not in ("green", "none"):
                    problem = f"the check(s) {', '.join(names)} are {status} on the PR head"
        if not problem:
            return pr_for(n), None
        extra = f"The previous attempt did not finish: {problem}\n\nThe end of its log:\n{st.tail}"
    return pr, problem


def build_issue(n: int, st: Stats) -> str | None:
    """Worker, reviews and merge of one issue: None when it merged, else the reason it did not."""
    rounds_max, pr = int(CONFIG.get("serial_review_rounds", 2)), pr_for(n)
    if pr and pr["state"] != "OPEN":
        return None if pr["state"] == "MERGED" else f"PR #{pr['number']} was closed without a merge."
    v = pr_verdict(pr) if pr else None
    while v != "approve":
        backs = [body for _, verdict, body in verdicts(pr["number"]) if verdict == "send_back"] if pr else []
        if st.reviews >= rounds_max:
            last = backs[-1] if backs else "(no review gave a verdict)"
            return (f"PR #{pr['number']} got {st.reviews} review(s) in this run and none approved its head "
                    f"(build.serial_review_rounds is {rounds_max}). The last findings:\n\n{last}")
        if v == "send_back" or not pr or pr["isDraft"] or not st.ci:
            if not pr:
                extra = ""
            elif v == "send_back":
                extra = (f"PR #{pr['number']} was sent back. Address every finding below, push, "
                         f"keep it ready.\n\n{backs[-1]}\n\nDo not open a second PR.")
            else:
                extra = (f"PR #{pr['number']} already exists. Read its reviews and comments, finish, push, "
                         "mark it ready. Do not open a second PR.")
            pr, problem = deliver(n, extra, st, skip_worker=bool(pr) and not pr["isDraft"] and v is None)
            if problem:
                return problem
        checkout(n)                               # the reviewer starts from the pushed head
        set_flow_label(n, "in-review")
        st.reviews += 1
        prompt = (f"/review {pr['number']}\n\nReview depth: full. The checks have finished green on the "
                  "head; the build merges only the head you approve, after you end.")
        session("reviewer", n, prompt, st)
        pr = pr_for(n)
        v = pr_verdict(pr)
    head = pr["headRefOid"]
    status, names = wait_checks(head, st)
    if status not in ("green", "none"):
        return (f"PR #{pr['number']} is approved, but its check(s) {', '.join(names)} are {status} "
                f"on {head[:7]}.")
    merge = sh(["gh", "api", "-X", "PUT", f"repos/{REPO}/pulls/{pr['number']}/merge",
                "-f", "merge_method=squash", "-f", f"sha={head}"], check=False)
    if merge.returncode:
        why = (merge.stderr or merge.stdout).strip()[-300:]
        return f"GitHub refused the merge of PR #{pr['number']}: {why}"
    log(f"#{n}: merged PR #{pr['number']}")
    set_flow_label(n, None)
    gh("issue", "close", str(n), check=False)     # `Closes #N` acts only on the default branch
    sh(["git", "fetch", "-q", "origin", INTEGRATION])
    return None


def block(st: Stats, reason: str) -> None:
    st.outcome, st.reason = "blocked", reason
    set_flow_label(st.number, "blocked")
    tail = f"\n\nThe end of the last session's log:\n\n~~~\n{st.tail}\n~~~" if st.tail else ""
    comment(st.number, f"**Blocked by the build.** {reason}{tail}"
                       "\n\nTo continue: fix or answer, swap `blocked` for `ready`, start the build again.")
    log(f"#{st.number}: blocked: {reason.splitlines()[0]}")


def summary(milestone: str, rows: list[Stats]) -> str:
    merged = sum(r.outcome == "merged" for r in rows)
    lines = [f"### Build summary: `{milestone}`", "", f"**{merged} merged, {len(rows) - merged} blocked.**",
             "",
             "| Issue | Result | Minutes | Review rounds | CI runs | Permission denials |",
             "|---|---|---|---|---|---|"]
    for r in rows:
        result = "merged" if r.outcome == "merged" else "blocked: " + r.reason.splitlines()[0][:140]
        lines.append(f"| #{r.number} {r.title} | {result} | {r.minutes:.0f} | {r.reviews} | {len(r.ci)} "
                     f"| {r.denials} |")
    lines += ["", "Permission denials: the entries in `permission_denials` of the sessions' result records. "
                  "Deny-rule hits count there; whether auto mode's classifier blocks do is not yet observed."]
    return "\n".join(lines)


def dependency_order(issues: dict, todo: list[int]) -> list[int]:
    """Blockers first (by depth of the `Blocked by` chain), then by number; a cycle is cut where it closes."""
    depth: dict[int, int] = {}

    def d(n: int, path: tuple = ()) -> int:
        if n not in depth and n in path:
            depth[n] = 0
        elif n not in depth:
            depth[n] = 1 + max([d(b, path + (n,)) for b in blockers(issues[n]) if b in todo], default=-1)
        return depth[n]

    return sorted(todo, key=lambda n: (d(n), n))


def is_open(n: int) -> bool:
    return '"OPEN"' in gh("issue", "view", str(n), "--json", "state", check=False)


def run(milestone: str) -> int:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    (ROOT / ".build" / ".gitignore").write_text("*\n")
    rows = gh("issue", "list", "--milestone", milestone, "--state", "all", "--limit", "200",
              "--json", "number,title,labels,body,state", js=True)
    issues = {r["number"]: r for r in rows if not r["title"].startswith(TRACKING_PREFIX)}
    todo = sorted(n for n, i in issues.items() if i["state"].upper() == "OPEN")
    tracking, stats = tracking_issue(milestone), {}
    log(f"milestone {milestone}: {len(todo)} open issue(s), tracking issue #{tracking}")
    for n in dependency_order(issues, todo):
        st = stats[n] = Stats(n, issues[n]["title"])
        if "blocked" in {label["name"] for label in issues[n]["labels"]}:
            st.outcome, st.reason = "blocked", "labelled `blocked` before this run"
            continue
        bs = blockers(issues[n])
        reasons = [f"Blocked by #{b}, which is blocked." for b in bs
                   if b in stats and stats[b].outcome == "blocked"]
        reasons += [f"Blocked by #{b}, which waits for it in turn (a `Blocked by` cycle)."
                    for b in bs if b in todo and b not in stats]
        reasons += [f"Blocked by #{b}, open outside milestone `{milestone}`." for b in bs
                    if b not in issues and is_open(b)]
        if reasons:
            block(st, reasons[0])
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
    blocked = sum(r.outcome != "merged" for r in ordered)
    log(f"milestone {milestone}: {len(ordered) - blocked} merged, {blocked} blocked")
    return 1 if blocked else 0


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1].startswith("-"):
        sys.exit(__doc__)
    sys.exit(run(sys.argv[1]))
