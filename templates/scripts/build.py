#!/usr/bin/env python3
"""build.py — the dispatcher of an autonomous build of @@PROJECT@@.

One `/build` is a roadmap of GitHub milestones built in order. The orchestrator (a Claude
session) writes the PRD, creates the milestones, files the issues under them with
`Blocked by #N` lines and area labels, and then starts this script with the milestones in
build order. Each milestone that finishes with every issue merged is closed. From there on no model runs unless this script starts
it, and nothing asks the owner anything:

    poll   open `ready` issues of the milestone whose blockers are closed
    spawn  one worker per issue (`claude -p "/issue N --orchestrated"`) in its own worktree,
           at most `workers` at a time and never two on the same area label
    review a ready PR gets a fresh reviewer (`claude -p "/review PR"`) that approves the head
           or sends it back; a sent-back issue goes to a worker again with the findings, as
           long as the rounds converge (fewer findings, previous ones fixed)
    merge  an approved head whose checks finished green is merged here, pinned to that commit;
           a head that moved after the approval gets a new reviewer
    watch  workers stream their tool calls; the dispatcher computes signals from them
           (command loops, failing tests, silence, scope overlap, slowness) and wakes the
           task manager early instead of waiting for a timeout
    judge  the task manager — one Claude session per milestone, invoked on events,
           idle otherwise — decides what a counter cannot: answer a worker's question from
           the PRD, redirect a worker that is stuck, retry with guidance, let a PR merge
           with the remaining findings filed as follow-ups, split an issue, or park it
    retry  a worker that fails or times out runs once more with its log tail; what the
           task manager cannot settle is parked: label `blocked`, reason in a comment
    pause  a usage-limit error pauses the whole build until the reset, no credits spent
    stop   a red `@@INTEGRATION_BRANCH@@` after a merge files a P0; the task manager decides
           whether the rest can continue
    digest one comment on the build's tracking issue when it finishes, pauses or stops,
           written by the task manager when there is one

State lives in GitHub (labels, PRs) plus `.build/state.json` for counters; a restart
re-reads both and continues. Rendered by ship-kit from `.ship-kit.yml` (`build:` block);
do not edit here.

    scripts/build.py start <m1> [<m2> ...]   start the roadmap as a user service; while one runs, queue them
    scripts/build.py watch                   follow every session live in this terminal (Ctrl+C ends it)
    scripts/build.py retro [<milestone>]     the numbers of a build: where the time went, send-backs, parks
    scripts/build.py run [--milestone <slug>] [--once]
    scripts/build.py status
    scripts/build.py stop
"""
from __future__ import annotations

import argparse
import datetime as dt
import fnmatch
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

REPO = "@@REPO@@"
INTEGRATION = "@@INTEGRATION_BRANCH@@"
# No unit has a terminal: a git that wants a password fails at once instead of waiting for one
# until the unit's time limit (#196). Sessions get the same through session_env().
os.environ.setdefault("GIT_TERMINAL_PROMPT", "0")
CONFIG = json.loads(r'''@@BUILD_JSON@@''')

ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT / ".build"
STATE_FILE = BUILD_DIR / "state.json"          # pre-roadmap single-milestone state; read for migration
MILESTONE_FILE = BUILD_DIR / "milestone"       # the roadmap: one milestone title per line, in build order
LOG_DIR = BUILD_DIR / "logs"
WORKTREES = ROOT / ".claude" / "worktrees"
PRD_DIR = ROOT / "docs" / "prd"

# At the start of a line (a list marker or bold allowed), so prose and the reason after the
# numbers ("— uses the table #3 makes") never add a blocker.
BLOCKED_BY = re.compile(r"^[ \t]*(?:[-*+][ \t]+)?\**blocked[ -]by\**:?\**[ \t]+((?:#\d+[, \t]*(?:and[ \t]+)?)+)", re.I | re.M)
# `Serialise with: #N` — never side by side with #N, but no need of its output: a park of #N
# holds nothing. `Blocked by:` is for a content dependency only.
SERIALISE_WITH = re.compile(r"^[ \t]*(?:[-*+][ \t]+)?\**seriali[sz]e[ -]with\**:?\**[ \t]+((?:#\d+[, \t]*(?:and[ \t]+)?)+)", re.I | re.M)
USAGE_LIMIT = re.compile(r"usage limit|rate limit|out of extra usage|limit reached|hit your [\w -]*limit|"
                         r"\d+-hour limit|weekly limit|resets? (?:at|in) |resets \d", re.I)
RESET_AT = re.compile(r"resets?\s+(?:at\s+|in\s+)?([^.\n·]+)", re.I)
UNRESOLVED = "UNRESOLVED"
TRACKING_PREFIX = "Build: "
P0_PREFIX = f"[build] `{INTEGRATION}` red"
FLOW_LABELS = ("ready", "in-progress", "in-review", "blocked")


def log(msg: str) -> None:
    line = f"[build] {dt.datetime.now().isoformat(timespec='seconds')} {msg}"
    line = line.encode("utf-8", "backslashreplace").decode("utf-8")   # a name with odd bytes never stops the build
    print(line, flush=True)
    try:  # a copy for `build.py watch`; the journal stays the record
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with open(LOG_DIR / "dispatcher.log", "a") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def clean_git_env(env: dict[str, str] | None = None) -> dict[str, str]:
    base = os.environ if env is None else env
    return {k: v for k, v in base.items() if not k.startswith("GIT_CONFIG_")}


def sh(args: list[str], *, cwd: Path | None = None, check: bool = True, input: str | None = None,
       timeout: float | None = None, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    e = clean_git_env(env)
    return subprocess.run(args, cwd=cwd or ROOT, capture_output=True, text=True, check=check,
                          input=input, timeout=timeout, env=e)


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
    reason: str = ""    # why it closed, as GitHub says: COMPLETED, NOT_PLANNED (empty while open)

    @property
    def blockers(self) -> set[int]:
        found: set[int] = set()
        for m in BLOCKED_BY.finditer(self.body or ""):
            found.update(int(n) for n in re.findall(r"#(\d+)", m.group(1)))
        return found

    @property
    def serialise_with(self) -> set[int]:
        found: set[int] = set()
        for m in SERIALISE_WITH.finditer(self.body or ""):
            found.update(int(n) for n in re.findall(r"#(\d+)", m.group(1)))
        return found - {self.number}

    @property
    def areas(self) -> set[str]:
        return self.labels & set(CONFIG["areas"])

    @property
    def files(self) -> set[str]:
        """The `Files:` line /build writes for existing code: the paths the slice is expected
        to change, comma- or space-separated, backticks allowed. Empty when there is none."""
        m = re.search(r"^\s*\**files:?\**\s*(.+)$", self.body or "", re.I | re.M)
        if not m:
            return set()
        return {p.strip("`'\" ,;").rstrip("/") for p in re.split(r"[,\s]+", m.group(1)) if p.strip("`'\" ,;")}


def planned_files(issue: "Issue") -> set[str]:
    """The `Files:` line, strictly, for a check before any work: the colon required, fenced code
    skipped, and only path-shaped words (`src/a.py`, `docs/`, `site/*.html`), so prose never parks."""
    body = re.sub(r"```.*?```", "", issue.body or "", flags=re.S)
    m = re.search(r"^\s*\**files\**:\**\s*(.+)$", body, re.I | re.M)
    if not m:
        return set()
    words = [w.strip("`'\" ,;()") for w in re.split(r"[,\s]+", m.group(1))]
    return {w.rstrip("/") for w in words if w and re.fullmatch(r"[\w.*?\[\]/-]+", w) and ("/" in w or "." in w)}


def needs_of(issue: "Issue") -> list[str]:
    """`Needs: env:ENTSOE_API_TOKEN, secret:FIREBASE_TOKEN` — what a worker must have before it
    can do the issue. env: on this machine (environment or the repo's .env); secret: a GitHub
    Actions secret (for work that runs in a workflow)."""
    out: list[str] = []
    # Only a line that starts with `Needs:` (colon required), every such line, and only
    # well-formed names: "Needs more tests" or prose mentioning env:FOO is not a need.
    for m in re.finditer(r"^\s*\**Needs\**:\**\s*(.+)$", issue.body or "", re.I | re.M):
        for p in re.split(r"[,\s]+", m.group(1)):
            mm = re.fullmatch(r"`?(env|secret):([A-Za-z_][A-Za-z0-9_]*)`?[.;,]?", p.strip())
            if mm:
                out.append(f"{mm.group(1).lower()}:{mm.group(2)}")
    return out


def dotenv() -> dict[str, str]:
    """The repository's gitignored .env (KEY=value, `export KEY=value`, # comments)."""
    out: dict[str, str] = {}
    try:
        for line in (ROOT / ".env").read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[7:].lstrip()
            k, v = line.split("=", 1)
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
                v = v[1:-1]
            out[k.strip()] = v
    except OSError:
        pass
    return out


_SECRETS: tuple[float, set[str] | None] = (0.0, None)


CONTRACT = re.compile(r"```contract[ \t]*\r?\n(.*?)\r?\n```", re.S)
DONE_BOX = re.compile(r"^\s*[-*]\s*\[[ xX]\]\s*(.+)$", re.M)


def contract_of(issue: "Issue") -> dict | None:
    """The issue's contract: one fenced JSON block tagged `contract` in its body. Keys: `files`,
    `protected`, `risk`, `required`, `test_job`, `prd`, `budget_min` and `checks`, one per Done-when
    box: {"box": ..., "kind": "command" | "test" | "screen", "value": ...}. {} when unreadable."""
    m = CONTRACT.search(issue.body or "")
    if not m:
        return None
    try:
        data = json.loads(m.group(1))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def contract_exempt(issue: "Issue", milestone: str) -> bool:
    """Issues nobody planned at a gate: review follow-ups, a red-main P0, `no-contract`."""
    return (milestone == "polish" or bool(issue.labels & {"P3", "no-contract"})
            or issue.title.startswith(P0_PREFIX))


def contract_defect(issue: "Issue") -> str | None:
    c = contract_of(issue)
    if c is None:
        return "no ```contract block in the issue"
    if not c:
        return "the ```contract block is not valid JSON"
    boxes = DONE_BOX.findall(issue.body or "")
    checks = c.get("checks") or []
    incomplete = [k for k in checks if not (isinstance(k, dict) and k.get("kind") in ("command", "test", "screen") and k.get("value"))]
    if incomplete:
        return f"a check has no kind or value: {incomplete[0]}"
    if len(checks) < max(1, len(boxes)):
        return f"{len(boxes)} Done-when box(es) but {len(checks)} check(s): every box needs one"
    if c.get("budget_min") is not None and not isinstance(c["budget_min"], (int, float)):
        return "budget_min must be a number of minutes"
    return None


# ---- the build contract: one page per build, confirmed by the owner with `go`

CONFIRMED = re.compile(r"^Confirmed by the owner with go: (.+?) · sha256:([0-9a-f]{64})[ \t]*$", re.M)


def contract_body(text: str) -> str:
    """The build contract without its confirmation line, wherever it stands, normalised the way
    it is hashed: anything written above or below the line counts."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in text.split("\n") if not CONFIRMED.match(line.rstrip())]
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines) + "\n"


def contract_confirmation(text: str) -> re.Match | None:
    found = list(CONFIRMED.finditer(text.replace("\r\n", "\n").replace("\r", "\n")))
    return found[-1] if found else None


def contract_hash(text: str) -> str:
    return hashlib.sha256(contract_body(text).encode()).hexdigest()


CONTRACT_PAGES = "docs/prd/*.contract.md"    # no build PR may change one: only the owner confirms them
# The owner's standing rules: answers that apply beyond one issue. Every worker and reviewer
# prompt carries them; no build PR may change the file (the dispatcher's own rules PR adds to it).
RULES_FILE = "docs/agents/build-rules.md"
RULES_MAX = 8000                              # characters of rules pasted into a prompt


# What the build enforces lives in one fenced block, which GitHub shows character for character:
#
#   ```build-contract
#   milestones
#   - <exact milestone title>
#   may change
#   - <path>
#   never touches
#   - <path>
#   ```
#
# The rest of the page is prose for the owner; nothing in it limits the build.
BLOCK = "build-contract"
LABELS = ("milestones", "may change", "never touches")
PATH = re.compile(r"^[A-Za-z0-9._/*?-]+$")


def glob_defect(glob: str) -> str | None:
    """A path relative to the repository root, of ASCII letters, digits and `._-/`, with `*`
    and `?` inside one folder, `**` as a whole folder level, an optional trailing `/`."""
    if not PATH.match(glob or "") or glob.startswith(("/", "./")):
        return f"`{glob}` is not a path of letters, digits and `._-/*?` relative to the repository root"
    parts = glob[:-1].split("/") if glob.endswith("/") else glob.split("/")
    if any(part in ("", ".", "..") or ("**" in part and part != "**") for part in parts):
        return f"`{glob}` has an empty, `.` or `..` folder, or `**` that is not a whole folder"
    return None


def title_defect(title: str) -> str | None:
    import unicodedata
    if title != title.strip() or "  " in title or not title:
        return f"the milestone `{title}` has extra spaces"
    # Inside the block characters show as written; control, formatting and unusual spaces
    # (categories C and Z, bar the plain space) are refused. Letters, digits, marks,
    # punctuation and symbols pass, even the few among them that print as blank.
    odd = [c for c in title if c != " " and unicodedata.category(c)[0] not in "LNPSM"]
    return f"the milestone `{title}` holds a control, formatting or unusual space character: {odd[0]!r}" if odd else None


def render_block(data: dict) -> list[str]:
    return [line for label in LABELS for line in [label] + [f"- {v}" for v in data[label]]]


def contract_block(text: str) -> tuple[dict | None, str | None]:
    """(milestones, may change, never touches) from the page's one ```build-contract block, or
    why the page is refused. Accepted only if printing what was read gives back the block line for
    line, so what the owner sees there is what the build enforces."""
    body = contract_body(text)
    lines = body.split("\n")
    if "<!--" in body:
        return None, "it holds an HTML comment, which GitHub hides"
    html = next((line for line in lines if line.lstrip().startswith("<")), None)
    if html is not None:
        return None, f"a line starts with `<`, which GitHub may treat as hidden HTML: {html.strip()[:60]}"
    marks = [i for i, line in enumerate(lines) if BLOCK in line]
    if len(marks) != 1 or lines[marks[0]] != "```" + BLOCK:
        return None, f"it needs exactly one block opened by a line that is exactly ```{BLOCK}, and the word nowhere else"
    close = next((j for j in range(marks[0] + 1, len(lines)) if lines[j] == "```"), None)
    if close is None:
        return None, "its ```build-contract block is not closed by a line that is exactly ```"
    written = [line for line in lines[marks[0] + 1:close] if line.strip()]
    data: dict = {label: [] for label in LABELS}
    label = None
    for line in written:
        if line in LABELS:
            label = line
        elif label and line.startswith("- "):
            data[label].append(line[2:])
    if render_block(data) != written:
        bad = next((w for w, r in zip(written + [""] * 99, render_block(data) + [""] * 99) if w != r), "")
        return None, (f"its block must be the labels `milestones`, `may change`, `never touches` in that order, each "
                      f"followed by lines `- <value>`; this line does not fit: {bad[:80]!r}")
    for label in LABELS:
        if not data[label]:
            return None, f"its block lists nothing under `{label}`"
    defect = next((d for t in data["milestones"] if (d := title_defect(t))), None) or \
        next((d for g in data["may change"] + data["never touches"] if (d := glob_defect(g))), None)
    return (None, defect) if defect else (data, None)


def page_defect(text: str) -> str | None:
    """What makes a page unusable as a build contract, whatever its confirmation."""
    return contract_block(text)[1]


def contract_section(text: str, heading: str) -> list[str]:
    """`May change` or `Never touches` of a usable page; [] otherwise."""
    data = contract_block(text)[0]
    return list(data[heading.lower()]) if data else []


def delivers(text: str, milestone: str) -> bool:
    """The page governs the milestones its block names, by exact title."""
    data = contract_block(text)[0]
    return bool(data) and milestone in data["milestones"]


def limit_regex(glob: str) -> re.Pattern:
    """A limit as a regular expression: what it names, and everything inside it."""
    out, i, g = "", 0, glob.rstrip("/")
    while i < len(g):
        if g.startswith("**/", i):
            out, i = out + "(?:[^/]+/)*", i + 3
        elif g.startswith("**", i):
            out, i = out + ".*", i + 2
        elif g[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif g[i] == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(g[i]), i + 1
    return re.compile(rf"^{out}(?:/.*)?\Z", re.S)


def limit_match(name: str, globs: list[str]) -> bool:
    return any(limit_regex(g).match(name) for g in globs)


def contract_summary(text: str) -> str:
    """What the build will enforce, printed from what it read: the same lines as the block."""
    data = contract_block(text)[0] or {label: [] for label in LABELS}
    return "\n".join(["What the build will enforce from this page:", "", *("  " + line for line in render_block(data)), "",
                      "`*` and `?` match inside one folder, `**` across folders, and a folder covers what is inside it."]
                     + ["A planned issue may change a protected file under `never touches` only if it names that exact file in its "
                        "own contract's `protected` and the file is listed by name under `may change`, and only for the kit's "
                        "protected paths, never for one the owner added."])


def contract_pages() -> list[str] | None:
    """The build contract pages on the integration branch, any file name (bytes that are not
    UTF-8 kept as they are, for git); None if the branch cannot be read."""
    ls = subprocess.run(["git", "ls-tree", "-z", "--name-only", f"origin/{INTEGRATION}", "docs/prd/"],
                        cwd=ROOT, capture_output=True)
    if ls.returncode != 0:
        return None
    names = (os.fsdecode(n) for n in ls.stdout.split(b"\0") if n)
    return sorted(n for n in names if n.endswith(".contract.md"))


def utf8_name(rel: str) -> bool:
    """Whether the page's file name is UTF-8, judged on its bytes: under a locale that is not
    UTF-8, a valid UTF-8 name decodes with escapes and would otherwise look broken."""
    try:
        os.fsencode(rel).decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def shown_name(rel: str) -> str:
    """A page's file name for a message, with any byte that is not UTF-8 shown as an escape."""
    return os.fsencode(rel).decode("utf-8", "backslashreplace")


def read_page(rel: str) -> tuple[str | None, str | None]:
    """(text, None), or (None, why) for a page git cannot show or that is not UTF-8 text."""
    proc = subprocess.run(["git", "show", f"origin/{INTEGRATION}:{rel}"], cwd=ROOT, capture_output=True)
    if proc.returncode != 0:
        return None, "git could not show it"
    try:
        return proc.stdout.decode("utf-8"), None
    except UnicodeDecodeError:
        return None, "it is not UTF-8 text"


def read_build_contract(milestone: str) -> tuple[str, str | None, str | None]:
    """(path, text, problem) of the page that names the milestone, as merged on the integration
    branch: what counts is what landed, not a local edit or another branch."""
    pages = contract_pages()
    if pages is None:
        return "docs/prd/<name>.contract.md", None, (
            f"`origin/{INTEGRATION}` could not be read, so its build contract cannot be checked.")
    found, unusable, odd = [], [], []
    for rel in pages:
        if not utf8_name(rel):
            unusable.append(f"`{shown_name(rel)}` (its file name is not UTF-8; rename it)")
            text, _ = read_page(rel)
            if text is not None and delivers(text, milestone):
                odd.append(shown_name(rel))     # names this milestone too: never skipped silently
            continue
        text, unreadable = read_page(rel)
        if text is None:
            unusable.append(f"`{shown_name(rel)}` ({unreadable})")
        elif delivers(text, milestone):
            found.append((rel, text))
        elif page_defect(text):
            unusable.append(f"`{shown_name(rel)}` ({page_defect(text)})")
    if found and odd:
        return found[0][0], None, (f"two build contracts name it: `{found[0][0]}` and `{odd[0]}`, whose file name is not "
                                   "UTF-8. Keep one, and rename or remove the other.")
    if not found:
        why = (f" A page that may be meant for it is not usable: {'; '.join(unusable)}." if unusable else "")
        return "docs/prd/<name>.contract.md", None, (
            f"there is no usable build contract for it: no `docs/prd/*.contract.md` on `{INTEGRATION}` names "
            f"`{milestone}` under `milestones` in a usable build-contract block.{why} `/build` writes it, and the build "
            "starts once the owner has read it and said `go`.")
    if len(found) > 1:
        return found[0][0], None, f"two build contracts name it: {', '.join(f'`{r}`' for r, _ in found)}. Keep one."
    return found[0][0], found[0][1], None


def build_contract_required(milestone: str) -> bool:
    # Polish holds review follow-ups of builds the owner already confirmed.
    return bool(CONFIG.get("build_contract")) and milestone != "polish"


def build_contract_problem(milestone: str) -> str | None:
    """Why the milestone may not start new work, or None."""
    if not build_contract_required(milestone):
        return None
    rel, text, missing = read_build_contract(milestone)
    if missing:
        return missing
    defect = page_defect(text)
    if defect:
        return f"the build contract `{rel}` is not usable: {defect}."
    found = contract_confirmation(text)
    if not found:
        return f"the build contract `{rel}` has not been confirmed by the owner. Read it, then: `python3 scripts/build.py confirm-contract {rel}`"
    if found.group(2) != contract_hash(text):
        return (f"the build contract `{rel}` changed after the owner confirmed it ({found.group(1)}). Read it again, "
                f"then: `python3 scripts/build.py confirm-contract {rel}`, and merge that to `{INTEGRATION}`.")
    return None


def confirm_contract(path: Path, when: str | None = None) -> str:
    """Write the owner's confirmation under the contract; returns the line written."""
    text = path.read_text()
    when = when or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    line = f"Confirmed by the owner with go: {when} · sha256:{contract_hash(text)}"
    path.write_text(contract_body(text) + "\n" + line + "\n")
    return line


def path_allowed(name: str, patterns: list[str]) -> bool:
    import fnmatch
    for pat in patterns:
        pat = pat.rstrip("/")
        for p in ([pat, pat[3:]] if pat.startswith("**/") else [pat]):
            if name == p or name.startswith(p + "/") or fnmatch.fnmatch(name, p):
                return True
    return False


def session_token() -> str:
    """The GitHub token for sessions: ~/.config/claude-build/session_token-<repo>, else
    session_token. A fine-grained token for this repository without the Workflows permission.
    Empty when there is none; sessions then use whatever `gh` is logged in with."""
    for name in (f"session_token-{ROOT.name}", "session_token"):
        try:
            token = (HOST_DIR / name).read_text().strip()
        except OSError:
            continue
        if token:
            return token
    return ""


def session_env(needs: list[str] | None = None) -> dict[str, str]:
    """What a session may see: the machine's basics (`build.session_env`, names or globs), the
    variables its issue names with `Needs: env:…`, and the session token. Nothing else from the
    dispatcher's environment or the repository's .env: a session runs with permissions skipped,
    and what it does not hold it cannot leak."""
    import fnmatch
    allowed = CONFIG.get("session_env") or []
    env = {k: v for k, v in os.environ.items() if any(fnmatch.fnmatchcase(k, pat) for pat in allowed)}
    file_values = dotenv()
    for need in needs or []:
        kind, _, name = need.partition(":")
        if kind == "env":
            value = os.environ.get(name) or file_values.get(name)
            if value:
                env[name] = value
    token = session_token()
    if token:
        env["GH_TOKEN"] = token
    env["BUILD_MILESTONE"] = MILESTONE_FILE.read_text().strip() if MILESTONE_FILE.exists() else ""
    env.setdefault("GIT_TERMINAL_PROMPT", "0")      # a session has no terminal either (#196)
    return env


def repo_secrets() -> set[str] | None:
    """Names of the repository's Actions secrets, cached for a few minutes; None when the token
    cannot list them (then secret: needs are not checked at all, never guessed)."""
    global _SECRETS
    if time.time() - _SECRETS[0] < 300:
        return _SECRETS[1]
    try:
        names: set[str] | None = {s["name"] for s in gh_json("secret", "list", "--json", "name")}
    except Exception:  # noqa: BLE001
        names = None
    _SECRETS = (time.time(), names)
    return names


def missing_needs(needs: list[str]) -> list[str]:
    if not needs:
        return []
    env_file = dotenv()
    missing = []
    for need in needs:
        kind, _, name = need.partition(":")
        if kind == "env" and not (os.environ.get(name) or env_file.get(name)):
            missing.append(need)
        elif kind == "secret":
            # Repository secrets only: an org or environment secret the workflow has would read as
            # missing, so an unreadable list or an org setup means "not checked", not "missing".
            secrets = repo_secrets()
            if secrets is not None and name not in secrets and not CONFIG.get("org_secrets"):
                missing.append(need)
    return missing


def files_overlap(a: set[str], b: set[str]) -> bool:
    """Same file, one path inside the other's directory, or a glob that matches the other."""
    import fnmatch
    for x in a:
        for y in b:
            if x == y or x.startswith(y + "/") or y.startswith(x + "/") \
                    or fnmatch.fnmatch(x, y) or fnmatch.fnmatch(y, x):
                return True
    return False


def collides(a: Issue, b: Issue, mode) -> bool:
    """Whether two issues may not run at the same time. `Serialise with:` either way, whatever
    the mode. `files`: by their `Files:` lines, falling back to the area when either has none.
    Any other true value: by area."""
    if b.number in a.serialise_with or a.number in b.serialise_with:
        return True
    if not mode:
        return False
    if mode == "files" and a.files and b.files:
        return files_overlap(a.files, b.files)
    return bool(a.areas & b.areas)


def blocker_reasons(issue: Issue) -> dict[int, str]:
    """`Blocked by` number -> the text after the numbers on its line ("" when there is none)."""
    out: dict[int, str] = {}
    body = issue.body or ""
    for m in BLOCKED_BY.finditer(body):
        # From the last number, not the match end: the match may run on over the line break.
        pos = m.start(1) + [x for x in re.finditer(r"#\d+", m.group(1))][-1].end()
        end = body.find("\n", pos)
        rest = body[pos: None if end < 0 else end].strip(" \t*_`.,;:—–-()")
        for n in re.findall(r"#(\d+)", m.group(1)):
            out[int(n)] = out.get(int(n)) or rest
    return out


def names_an_output(reason: str) -> bool:
    """`uses its parser`, `needs the table #3 makes`: the form /build asks for. Shared files are
    not an output: two issues that only share files need no blocker."""
    return bool(re.match(r"(uses|needs|reads|calls|imports|extends)\b", reason, re.I)) \
        and not re.search(r"\b(shares?|same|overlap\w*)\b.*\bfiles?\b|\bfiles?\b.*\b(shared|overlap\w*)\b", reason, re.I)


def contract_flags(by_milestone: dict[str, list[Issue]]) -> list[str]:
    """With `build.contract` on: every open, non-exempt issue whose contract block the dispatcher
    would park it for, with the same defect text. Checked before the owner's `go`, so a plan that
    cannot run is fixed at the gate and not one pass after it."""
    if not CONFIG.get("contract"):
        return []
    flags = []
    for milestone, issues in by_milestone.items():
        for i in issues:
            if i.state != "OPEN" or contract_exempt(i, milestone):
                continue
            defect = contract_defect(i)
            if defect:
                flags.append(f"#{i.number} {i.title[:60]}: {defect} (the build would park it on its first pass)")
    return flags


def plan_flags(issues: list[Issue]) -> tuple[list[str], list[str]]:
    """The plan check of /build, over every `Blocked by` between two issues whose `Files:` lines
    do not overlap (a park of the blocker holds everything behind it): (flags, explained). A
    flag names no output (`— uses <what>`); explained ones are listed for the gate to show.
    Pairs where either issue has no `Files:` line are not judged."""
    by_number = {i.number: i for i in issues}
    flags, explained = [], []
    for i in sorted(issues, key=lambda i: i.number):
        for b, reason in sorted(blocker_reasons(i).items()):
            other = by_number.get(b)
            if other is None or not i.files or not other.files or files_overlap(i.files, other.files):
                continue
            if names_an_output(reason):
                explained.append(f"#{i.number} blocked by #{b} — {reason}")
                continue
            flags.append(f"#{i.number} is blocked by #{b}, but their Files: lines do not overlap and the line names "
                         f"no output{f' ({reason!r})' if reason else ''}. If #{i.number} needs #{b}'s output, say "
                         f"which (`Blocked by: #{b} — uses <what>`); if they only must not run side by side, write "
                         f"`Serialise with: #{b}`; otherwise drop it.")
    return flags, explained


def milestone_issues(milestone: str, state: str = "all") -> list[Issue]:
    rows = gh_json("issue", "list", "--milestone", milestone, "--state", state, "--limit", "200",
                   "--json", "number,title,labels,body,state,stateReason")
    out = []
    for r in rows:
        if r["title"].startswith(TRACKING_PREFIX):
            continue
        out.append(Issue(r["number"], r["title"], {l["name"] for l in r["labels"]},
                         r.get("body") or "", r["state"].upper(), (r.get("stateReason") or "").upper()))
    return out


def dispatchable_now(issues: list[Issue]) -> list[Issue]:
    """The open issues a dispatcher could start on now: `ready`, none of `blocked`, `in-review`
    or `needs-plan`, every `Blocked by` closed. What reopens a finished milestone: an unparked
    issue, a new follow-up, a `ready` added later, a blocker the owner closed by hand. An issue
    waiting on a parked blocker does not count, so a build that ended in a park stays ended."""
    here = {i.number: i for i in issues}
    elsewhere: dict[int, bool] = {}

    def closed(n: int) -> bool:
        if n in here:
            return here[n].state == "CLOSED"
        if n not in elsewhere:
            try:
                row = gh_json("issue", "view", str(n), "--json", "state")
            except (subprocess.CalledProcessError, ValueError) as e:
                # A `Blocked by` that names no issue (or a GitHub hiccup): treat it as open, so
                # nothing resumes on it, and say so instead of stopping the whole run.
                log(f"`Blocked by: #{n}` could not be read, counted as open: {str(e)[:120]}")
                row = None
            elsewhere[n] = isinstance(row, dict) and row.get("state", "").upper() == "CLOSED"
        return elsewhere[n]

    return [i for i in issues if i.state == "OPEN" and "ready" in i.labels
            and not i.labels & {"blocked", "in-review", "needs-plan"} and all(closed(b) for b in i.blockers)]


def milestone_wait(milestone: str, issues: list[Issue] | None = None) -> dict[int, str]:
    """The open issues of other milestones that every open issue of this one waits on, as
    {number: "its milestone title"}, or {} when something here could start (or nothing is open).
    An issue waits when one of its `Blocked by` is open outside the milestone, or is an issue here
    that waits. An issue with no blocker, one in flight, or one blocked only from inside counts as
    able to start: the dispatcher runs as before. So does an unreadable blocker (a GitHub hiccup
    must not end a build): the queue re-reads it after ten minutes."""
    issues = milestone_issues(milestone) if issues is None else issues
    open_ = {i.number: i for i in issues if i.state == "OPEN"}
    if not open_ or any(not i.blockers or i.labels & {"in-progress", "in-review"} for i in open_.values()):
        return {}
    here = {i.number for i in issues}
    outside: dict[int, tuple[bool, str]] = {}
    for b in sorted({b for i in open_.values() for b in i.blockers} - here):
        try:
            row = gh_json("issue", "view", str(b), "--json", "state,milestone,labels")
        except (subprocess.CalledProcessError, ValueError):
            row = None
        if not isinstance(row, dict):
            return {}
        title = (row.get("milestone") or {}).get("title") or ""
        parked = "blocked" in {l.get("name") for l in row.get("labels") or []}
        # Merged by a dispatcher a moment ago, and GitHub has not closed the issue yet: closed.
        merged = bool(title) and b in State.load(title).merged
        outside[b] = (row.get("state", "").upper() != "CLOSED" and not merged, title + (" (parked)" if parked else ""))
    waits = {n for n, i in open_.items() if any(outside.get(b, (False,))[0] for b in i.blockers)}
    grew = True
    while grew:
        grew = False
        for n, i in open_.items():
            if n not in waits and i.blockers & waits:
                waits.add(n)
                grew = True
    if waits != set(open_):
        return {}
    return {b: outside[b][1] for i in open_.values() for b in i.blockers if outside.get(b, (False,))[0]}


def wait_text(wait: dict[int, str]) -> str:
    """`audit 1`: #1049 (parked), #1050; no milestone: #7"""
    groups: dict[str, list[str]] = {}
    for n, where in sorted(wait.items()):
        parked = where.endswith(" (parked)")
        groups.setdefault(where[:-9] if parked else where, []).append(f"#{n}" + (" (parked)" if parked else ""))
    return "; ".join(f"`{t}`: {', '.join(ns)}" if t else f"no milestone: {', '.join(ns)}" for t, ns in groups.items())


def set_flow_label(number: int, label: str | None) -> None:
    """Exactly one flow label at a time; `None` clears them all."""
    args = ["issue", "edit", str(number)]
    for l in FLOW_LABELS:
        if l != label:
            args += ["--remove-label", l]
    if label:
        args += ["--add-label", label]
    gh(*args, check=False)


HOST_DIR = Path.home() / ".config" / "claude-build"     # settings shared by every repository on this machine


def notify_url() -> str:
    """`build.notify_url` of this repository, else the machine's one in ~/.config/claude-build/notify_url,
    so one phone subscription covers every build on the host."""
    url = (CONFIG.get("notify_url") or "").strip()
    if not url:
        try:
            url = (HOST_DIR / "notify_url").read_text().strip()
        except OSError:
            url = ""
    return url


def push(title: str, text: str) -> bool:
    """Post to `notify_url` (an ntfy.sh topic URL, or anything that accepts a text POST) so the
    phone buzzes. Best effort: a push that fails never touches the build. True if delivered."""
    url = notify_url()
    if not url:
        return False
    try:
        req = urllib.request.Request(url, data=text.encode(), method="POST",
                                     headers={"Title": title.encode("ascii", "replace").decode(), "Tags": "checkered_flag"})
        urllib.request.urlopen(req, timeout=10).close()
        return True
    except Exception as e:  # noqa: BLE001
        log(f"push to notify_url failed: {e}")
        return False


def redact(text: str) -> str:
    """No value from .env reaches GitHub: session tails and startup logs can carry keys. Longest
    first: a short value inside a longer one would otherwise break the longer match."""
    for v in sorted(dotenv().values(), key=len, reverse=True):
        if len(v) >= 6:
            text = text.replace(v, "[redacted]")
    return text


def comment(number: int, body: str) -> str | None:
    """Post a comment; returns its id (from the URL gh prints) or None."""
    ensure_build_dir()
    path = BUILD_DIR / f"comment-{number}.md"
    path.write_text(redact(body))
    out = gh("issue", "comment", str(number), "--body-file", str(path))
    path.unlink(missing_ok=True)
    m = re.search(r"issuecomment-(\w+)", out)
    return m.group(1) if m else None


def edit_comment(comment_id: str, body: str) -> bool:
    ensure_build_dir()
    path = BUILD_DIR / f"comment-edit-{comment_id}.md"
    path.write_text(redact(body))
    proc = sh(["gh", "api", "-X", "PATCH", f"repos/{REPO}/issues/comments/{comment_id}", "-F", f"body=@{path}"], check=False)
    path.unlink(missing_ok=True)
    return proc.returncode == 0


def issue_comments(number: int) -> list[str]:
    rows = gh_json("issue", "view", str(number), "--json", "comments")
    rows = rows.get("comments", []) if isinstance(rows, dict) else []
    return [c.get("body", "") for c in rows]


_RULES: tuple[float, str] = (0.0, "")


def standing_rules(fresh: bool = False) -> str:
    """The rules file as it is on the integration branch on origin (a worker's or reviewer's own
    branch may be older, or may be the one changing it). Fetched at most every two minutes."""
    global _RULES
    if not fresh and time.time() - _RULES[0] < 120:
        return _RULES[1]
    sh(["git", "fetch", "-q", "origin", INTEGRATION], check=False)
    shown = sh(["git", "show", f"origin/{INTEGRATION}:{RULES_FILE}"], check=False)
    text = shown.stdout.strip() if shown.returncode == 0 else ""
    _RULES = (time.time(), text)
    return text


def rules_prompt() -> str:
    text = standing_rules()
    if not text:
        return ""
    if len(text) > RULES_MAX:
        # The newest rules are at the end: cut the oldest, and say where they are.
        tail = text[-RULES_MAX:]
        tail = tail[tail.find("\n") + 1:] if "\n" in tail else tail     # from the start of a line
        text = f"[… older rules cut; read them in {RULES_FILE} on {INTEGRATION}]\n" + tail
    return (f"Standing rules of this repository ({RULES_FILE} on {INTEGRATION}): the owner's answers that apply "
            "beyond one issue. Every one binds this work; a PR that breaks one is sent back.\n\n" + text)


def secret_route(issue: int, names: list[str]) -> str:
    """How a worker uses a secret only GitHub Actions has: the workflow `build.secret_workflows`
    maps it to, run on the worker's own branch. The branch's code runs with the secret, so the owner
    maps only workflows meant to run on a branch; the workflow file itself must be the integration
    branch's copy (and exist there), so a branch cannot change what the workflow does with it."""
    out = []
    for name in names:
        wf = (CONFIG.get("secret_workflows") or {}).get(name)
        if not wf:
            continue
        path = f".github/workflows/{wf}"
        if sh(["git", "cat-file", "-e", f"origin/{INTEGRATION}:{path}"], check=False).returncode != 0:
            continue        # no such workflow on the integration branch: nothing to run
        branch = f"origin/issue-{issue}"
        pushed = sh(["git", "rev-parse", "--verify", "-q", branch], check=False).returncode == 0
        same = not pushed or sh(["git", "diff", "--quiet", f"origin/{INTEGRATION}", branch, "--", path],
                                check=False).returncode == 0
        if not same:
            out.append(f"`{name}` is used by `{wf}`, but this branch changes {path}, so it must not run with the secret "
                       "here: leave the workflow file as it is on the integration branch, or ask the owner.")
            continue
        out.append(f"`{name}` exists only as a GitHub Actions secret; no session can read it, so do not ask for it or stop "
                   f"for it. Push your branch, then run it through the workflow that has it: `gh workflow run {wf} --ref "
                   f"issue-{issue}`, follow it with `gh run watch $(gh run list --workflow {wf} --branch issue-{issue} "
                   "--limit 1 --json databaseId -q '.[0].databaseId')`, then `git pull` what it committed and go on.")
    return "\n\n".join(out)


def mapped_secrets(text: str) -> list[str]:
    """The `build.secret_workflows` names a worker's words mention."""
    return [n for n in (CONFIG.get("secret_workflows") or {}) if re.search(rf"\b{re.escape(n)}\b", text or "")]


# The first failing line of a CI log: an assertion first; an error line only when there is none.
# API noise (a 503 of a retried call) is an error line, and it is what a reader must not see first.
FAILURE_LINES = (re.compile(r"AssertionError|^\S*\s*E\s+assert|\bassert(?:ion)?\b.*(?:==|!=|<=|>=|<|>)|expected .* (?:got|but|to)"),
                 re.compile(r"FAILED |Error: "))


def park_evidence(issue: int) -> str:
    """What the worker and CI said, for the park comment: the PR's `Known gaps` section and the
    first failing line of a red check. The owner should not have to open the PR to learn the cause."""
    pr = pr_for(f"issue-{issue}")
    if not pr or pr.get("state", "").upper() != "OPEN":
        return ""
    out = []
    view = gh_json("pr", "view", str(pr["number"]), "--json", "body")
    body = view.get("body", "") if isinstance(view, dict) else ""
    m = re.search(r"^#+\s*Known gaps\s*$(.*?)(?=^#+\s|\Z)", body, re.M | re.S | re.I)
    if m and m.group(1).strip():
        out.append(f"The PR's known gaps (#{pr['number']}):\n" + "\n".join(f"> {l}" for l in m.group(1).strip()[:600].splitlines()))
    where, line = first_failing_line(pr.get("headRefOid") or "")
    if line:
        out.append(f"First failing line of `{where}`:\n```\n{line}\n```")
    return "\n\n".join(out)


_WRITERS: dict[str, bool] = {}


def can_write(login: str) -> bool:
    """Whether a GitHub user may push to this repository (admin, maintain or write)."""
    if login not in _WRITERS:
        out = sh(["gh", "api", f"repos/{REPO}/collaborators/{login}/permission", "-q", ".permission"], check=False)
        _WRITERS[login] = out.returncode == 0 and out.stdout.strip() in ("admin", "maintain", "write")
    return _WRITERS[login]


BUILD_MARKERS = ("[question]", "[answer]", "**Parked by the build", "**Independent review", "### ", "⏸", "🏁",
                 "_Task manager", "**Held by", "Split by the task manager")
def owner_answer(issue: int) -> str:
    """What someone with write access wrote on an issue after its last park comment, without the
    build's own comments (sessions post under the owner's account too: they are told apart by
    their markers, `[question]`, `[answer]` and the rest). Only the owner's words may become a rule."""
    rows = gh_json("api", f"repos/{REPO}/issues/{issue}/comments?per_page=100")
    rows = rows if isinstance(rows, list) else []
    last = max((k for k, c in enumerate(rows) if (c.get("body") or "").lstrip().startswith("**Parked by the build")),
               default=None)
    if last is None:
        return ""
    said = [(c.get("body") or "").strip() for c in rows[last + 1:]
            if not (c.get("body") or "").lstrip().startswith(BUILD_MARKERS) and can_write((c.get("user") or {}).get("login", ""))]
    return "\n\n".join(t for t in said if t)[:4000]


RULES_PR_FILE = "rules-pr.json"     # under .build: the open standing-rules PR, across milestones


def read_rules_pr() -> dict | None:
    try:
        data = json.loads((BUILD_DIR / RULES_PR_FILE).read_text())
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) and data.get("pr") else None


def write_rules_pr(data: dict | None) -> None:
    ensure_build_dir()
    if data is None:
        (BUILD_DIR / RULES_PR_FILE).unlink(missing_ok=True)
    else:
        (BUILD_DIR / RULES_PR_FILE).write_text(json.dumps(data) + "\n")


def rules_text_with(current: str, rules: list[str], issue: int) -> str:
    head = current.rstrip() if current.strip() else (
        "# Standing build rules\n\nThe owner's answers that apply beyond one issue. Every worker and reviewer of an "
        "autonomous build reads them, and review sends back a PR that breaks one. Edit by hand to change or drop a "
        "rule; the build only adds lines here, through its own pull request.")
    stamp = dt.date.today().isoformat()
    return head + "\n" + "".join(f"\n- {r} (from #{issue}, {stamp})" for r in rules) + "\n"


VERDICT = re.compile(r"^\s*\**\s*(changes requested|send(?:ing)? back|approved?)\b", re.I)


def pr_for(branch: str) -> dict | None:
    rows = gh_json("pr", "list", "--head", branch, "--state", "all", "--limit", "1",
                   "--json", "number,isDraft,state,url,reviewDecision,headRefOid,mergeable")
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


def billing_refused(run: dict) -> bool:
    """A job GitHub never started for billing reasons: no commit can fix that."""
    if not run.get("id") or not (run.get("output") or {}).get("annotations_count"):
        return False
    notes = gh_json("api", f"repos/{REPO}/check-runs/{run['id']}/annotations")
    return any(re.search(r"spending limit|account payments|The job was not started because", n.get("message") or "", re.I) for n in notes)


def head_checks(sha: str, extra: list[str] | None = None) -> tuple[str, list[str]]:
    """The checks on one commit: (`green` | `pending` | `red` | `refused` | `none`, the names that matter).

    A job can appear twice on a commit (a push and a pull_request run, one of them skipped), so
    each name is judged on its own: still running is pending, otherwise its latest run that was
    not skipped decides. With `build.required_checks` only those names count, and one that never
    ran is pending: a skipped test job is not a passed test job."""
    data = gh_json("api", f"repos/{REPO}/commits/{sha}/check-runs?per_page=100")
    runs = data.get("check_runs", []) if isinstance(data, dict) else []
    configured = CONFIG.get("required_checks") or []
    required = set(configured) | set(extra or [])       # must have run and passed
    by_name: dict[str, list[dict]] = {}
    for r in runs:
        by_name.setdefault(r.get("name", ""), []).append(r)
    if not required and not by_name:
        return "none", []
    pending, red, refused = [], [], 0
    judged = list(dict.fromkeys((configured or sorted(by_name)) + (extra or [])))
    for name in judged:
        group = by_name.get(name, [])
        if any(r.get("status") != "completed" for r in group):
            pending.append(name)
            continue
        ran = sorted((r for r in group if r.get("conclusion") not in ("skipped", "neutral", "cancelled")),
                     key=lambda r: r.get("completed_at") or "")
        if not ran:
            # Cancelled is neither red nor passed: it waits for a re-run.
            if name in required or any(r.get("conclusion") == "cancelled" for r in group):
                pending.append(name)
        elif ran[-1].get("conclusion") != "success":
            red.append(name)
            refused += billing_refused(ran[-1])
    if red:
        return ("refused" if refused == len(red) else "red"), red
    if pending:
        return "pending", pending
    return "green", judged


def tracking_issue(milestone: str) -> int:
    """The `Build: <milestone>` issue. It stays outside the milestone, so the milestones page
    counts only real work (5 of 5, not 5 of 6 until the end). One made by an older kit sits in
    the milestone and is still found there."""
    title = f"{TRACKING_PREFIX}{milestone}"
    rows = gh_json("issue", "list", "--search", f'in:title "{title}"', "--state", "all", "--limit", "50",
                   "--json", "number,title")
    rows += gh_json("issue", "list", "--milestone", milestone, "--state", "all", "--limit", "200",
                    "--json", "number,title")
    for r in rows:
        if r["title"] == title:
            return r["number"]
    out = gh("issue", "create", "--title", title,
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
    limit_notified: bool = False   # a usage-limit push went out; the next only after a session ran normally
    retro_at: int = -1          # merged count at the last retro; one retro per finished state
    retro_end: float = 0.0      # last work event of an ending without finish that got its retro
    disk_low: bool = False      # a disk-full pause was reported; report the next one only after recovery
    stopped: str | None = None
    started: str = field(default_factory=lambda: dt.datetime.now().isoformat(timespec="seconds"))
    findings: dict[str, int] = field(default_factory=dict)      # issue -> new findings in the last review
    tm_session: str | None = None                               # the task manager's session, resumed within a milestone
    tm_actions: dict[str, int] = field(default_factory=dict)    # issue -> RETRY/REDIRECT verdicts used
    durations: dict[str, list] = field(default_factory=dict)    # area -> finished worker durations (s)
    events: list[str] = field(default_factory=list)             # one line per task-manager decision
    last_heartbeat: float = 0.0
    finished: bool = False                                      # the final digest is posted; `run` exits at once
    verify_owed: dict | None = None                             # {issue, pr}: a merge whose check of the branch has not finished
    verify_failing_since: float = 0.0                           # when that check started failing to complete
    last_digest: list = field(default_factory=list)             # what the last digest said, to post each state once
    agreed: dict[str, bool] = field(default_factory=dict)       # issue -> the pre-code agreement ran; True if it agreed
    board_comment: str | None = None                            # id of the status-board comment on the tracking issue
    board_updated: float = 0.0
    sessions: dict[str, list] = field(default_factory=dict)     # issue -> [[kind, session_id], ...] for `claude --resume`
    council_pending: list = field(default_factory=list)         # [[issue, pr], ...]: merged while the council answered
    contract_required: bool | None = None                       # needs a confirmed build contract (None: not decided yet)
    contract_hold: str | None = None                            # why no new work starts: the build contract is missing or changed
    contract_confirmed: str | None = None                       # the last build contract page found confirmed, for its limits
    privileged_noted: bool = False                              # the tracking issue was told this runs as a privileged user
    tm_carry: str = ""                                          # what the task manager of the milestone before handed on
    waiting_on: str = ""                                        # not started: every open issue waits on these (wait_text)
    wait_told: str = ""                                         # what the owner was told when it was first held ("" = not yet)
    answers: dict[str, list] = field(default_factory=dict)      # issue -> files the task manager allowed (`Allowed files:`) in its answer to a question

    @classmethod
    def load(cls, milestone: str) -> "State":
        for path in (state_file(milestone), STATE_FILE):
            if path.exists():
                data = json.loads(path.read_text())
                if data.get("milestone") == milestone:
                    known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
                    return cls(**known)
        return cls(milestone=milestone)

    def save(self) -> None:
        ensure_build_dir()
        state_file(self.milestone).write_text(json.dumps(self.__dict__, indent=2) + "\n")

    def save_own(self, names: tuple[str, ...]) -> None:
        """Save only these fields over what is on disk now: a process that does not own the
        milestone (the retro of an ended build) must not write back a stale `stopped`."""
        fresh = State.load(self.milestone)
        for n in names:
            setattr(fresh, n, getattr(self, n))
        fresh.save()


def state_file(milestone: str) -> Path:
    return BUILD_DIR / f"state-{re.sub(r'[^A-Za-z0-9._-]+', '_', milestone)}.json"


def events_file(milestone: str) -> Path:
    return BUILD_DIR / f"events-{re.sub(r'[^A-Za-z0-9._-]+', '_', milestone)}.jsonl"


def record(milestone: str, kind: str, issue: int | None = None, **extra) -> None:
    """One line per thing that happened, for the retro: what the build spent its time on."""
    try:
        ensure_build_dir()
        with open(events_file(milestone), "a") as fh:
            fh.write(json.dumps({"t": round(time.time()), "kind": kind, "issue": issue, **extra}) + "\n")
    except OSError:
        pass


# A changelog line given as a label rather than under a `## Changelog` heading.
CHANGELOG_LABEL = re.compile(r"^[ \t]*(?:>[ \t]*)?(?:[-*][ \t]+)?(?:\*\*|__)?changelog(?:[ \t]+line)?"
                             r"(?:[ \t]*:[ \t]*(?:\*\*|__)|(?:\*\*|__)[ \t]*:|[ \t]*:)[ \t]*([^\s*_].*)$", re.I | re.M)


def reviewed_out(e: dict) -> bool:
    """A send-back from the dispatcher's own check (metadata, an agreed command), not a review."""
    return str(e.get("by", "")).startswith("dispatcher")


def read_events(milestone: str) -> list[dict]:
    path = events_file(milestone)
    if not path.exists():
        return []
    out = []
    for line in path.read_text().splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


PARK_CAUSES = [("missing secret", r"environment: missing (secret|env)"),
               ("usage limit", r"usage limit|\d-hour limit|weekly limit"),
               ("disk full", r"EDQUOT|ENOSPC|disk|quota on"),
               ("owner decision", r"question for the owner|needs a decision|PRD does not settle"),
               ("reviewer did not finish", r"reviewers? did not finish"),
               ("worker failed", r"worker attempts failed|hit an error twice"),
               ("review not converging", r"sent .* back \d+ times")]


def park_cause(reason: str) -> str:
    return next((name for name, pat in PARK_CAUSES if re.search(pat, reason, re.I)), "other")


def stats(milestone: str, since: float | None = None) -> dict:
    """The build's numbers from its event record, computed here and never by a model: the window,
    each issue's lead time by holder, minutes by number of live sessions, idle gaps, and a table
    per role with costs as per-call deltas."""
    ev = [e for e in read_events(milestone) if since is None or e.get("t", 0) >= since]
    if not ev:
        return {"milestone": milestone, "events": 0}
    t0, t1 = ev[0]["t"], ev[-1]["t"]
    by_issue: dict[int, list[dict]] = {}
    for e in ev:
        if e.get("issue") is not None:
            by_issue.setdefault(e["issue"], []).append(e)
    ends = [e for e in ev if e["kind"] == "run_end"]
    issues = {}
    for n, es in by_issue.items():
        start = min((e["t"] for e in es if e["kind"] == "worker_start"), default=es[0]["t"])
        done = max((e["t"] for e in es if e["kind"] == "merged"), default=None)
        mins = lambda kinds, role=None: round(sum(e.get("minutes", 0) for e in es if e["kind"] in kinds
                                                  and (role is None or e.get("role") == role)), 1)
        parked, since_park = 0.0, None
        for e in es:
            if e["kind"] == "parked" and since_park is None:
                since_park = e["t"]
            elif e["kind"] == "unparked" and since_park is not None:
                parked += (e["t"] - since_park) / 60
                since_park = None
        if since_park is not None:
            parked += ((done or t1) - since_park) / 60
        lead = ((done or t1) - start) / 60
        row = {"worker": mins(("run_end",), "worker"), "review": mins(("run_end",), "reviewer"),
               "checks": mins(("checks_waited", "checks_red")), "merge_checks": mins(("checks_waited_merge",)), "parked": round(parked, 1), "lead": round(lead, 1),
               "merged": done is not None}
        row["other"] = round(max(0.0, lead - row["worker"] - row["review"] - row["checks"] - row["merge_checks"] - row["parked"]), 1)
        issues[n] = row
    # Minutes by number of live sessions (workers and reviewers), and idle gaps of 30 minutes or more.
    marks = []
    for e in ends:
        if e.get("role") in ("worker", "reviewer"):
            marks += [(e["t"] - e.get("minutes", 0) * 60, 1), (e["t"], -1)]
    marks.sort()
    live, at, by_count, gaps = 0, t0, {}, []
    for t, d in marks + [(t1, 0)]:
        t = max(t, t0)
        if t > at:
            by_count[live] = by_count.get(live, 0) + (t - at) / 60
            if live == 0 and t - at >= 1800:
                gaps.append({"from": dt.datetime.fromtimestamp(at).isoformat(timespec="minutes"),
                             "minutes": round((t - at) / 60)})
            at = t
        live += d
    roles = {}
    for e in ends:
        r = roles.setdefault(e.get("role", "?"), {"sessions": 0, "minutes": 0.0, "turns": 0, "tokens": 0, "cost": 0.0})
        r["sessions"] += 1
        r["minutes"] = round(r["minutes"] + e.get("minutes", 0), 1)
        r["turns"] += e.get("turns") or 0
        r["tokens"] += e.get("tokens") or 0
        r["cost"] = round(r["cost"] + (e.get("cost") or 0), 2)
    tm = [e for e in ev if e["kind"] == "tm"]
    if tm:
        # Calls recorded before 1.42 carry the session's running total as their cost: not added.
        known = [e for e in tm if "session" in e]
        kept = [e for e in known if not e.get("light")]     # quick looks are one-off sessions: counted apart
        roles["task manager"] = {"sessions": len({e.get("session") for e in kept}) + (1 if len(known) < len(tm) else 0),
                                 "calls": len(tm), "minutes": None, "turns": None,
                                 "tokens": sum(e.get("tokens") or 0 for e in known),
                                 "cost": round(sum(e.get("cost") or 0 for e in known), 2),
                                 "uncounted_calls": len(tm) - len(known),
                                 "quick_looks": len(known) - len(kept)}
    merged = [n for n, r in issues.items() if r["merged"]]
    return {"milestone": milestone, "events": len(ev),
            "window": {"from": dt.datetime.fromtimestamp(t0).isoformat(timespec="minutes"),
                       "to": dt.datetime.fromtimestamp(t1).isoformat(timespec="minutes"), "hours": round((t1 - t0) / 3600, 1)},
            "merged": len(merged), "parked": len({e["issue"] for e in ev if e["kind"] == "parked"}),
            "attempts": sum(1 for e in ev if e["kind"] == "worker_start"),
            "sent_back": sum(1 for e in ev if e["kind"] == "sent_back" and not reviewed_out(e)),
            "sent_back_by_checks": sum(1 for e in ev if e["kind"] == "sent_back" and reviewed_out(e)),
            "first_pass": sum(1 for n in merged if not any(e["kind"] == "sent_back" and not reviewed_out(e) for e in by_issue[n])),
            "issues": issues, "live_minutes": {str(k): round(v) for k, v in sorted(by_count.items())},
            "idle_gaps": gaps, "roles": roles}


def github_counts(milestone: str) -> str:
    """What GitHub says about the milestone, whatever this clone's event record holds: passes
    run in another clone (before a move to the build user) or before a restart still count."""
    try:
        issues = milestone_issues(milestone)
    except Exception:  # noqa: BLE001
        return ""
    closed = [i for i in issues if i.state == "CLOSED"]
    parked = [i for i in issues if i.state == "OPEN" and "blocked" in i.labels]
    ev = read_events(milestone)
    here = {e["issue"] for e in ev if e["kind"] == "merged"}
    note = "" if len(here) >= len(closed) else (f" This clone's event record holds {len(here)} merges: the others were "
                                                "closed without a merge here (a split, by hand) or merged in passes run "
                                                "elsewhere.")
    return (f"**On GitHub**: {len(closed)} closed (merged or closed by hand), {len(parked)} parked now (open, `blocked`), "
            f"{len(issues) - len(closed) - len(parked)} other open.{note}")


def stats_text(st: dict) -> str:
    if not st.get("events"):
        return f"No event record for `{st['milestone']}`."
    w = st["window"]
    total = sum(st["live_minutes"].values()) or 1
    lines = [f"**{st['milestone']}**: {w['from']} to {w['to']} ({w['hours']} h) · {st['merged']} merged · "
             f"{st['parked']} parked · {st['attempts']} worker attempts · {st['sent_back']} send-backs by the reviewer"
             + (f" and {st['sent_back_by_checks']} by the dispatcher's checks" if st.get("sent_back_by_checks") else "") + " · "
             f"{st['first_pass']} merged on the first review", "",
             "| Issue | Lead | Worker | Review | Checks before review | Checks before merge | Parked | Other |", "|---|---|---|---|---|---|---|---|"]
    for n, r in sorted(st["issues"].items()):
        lines.append(f"| #{n}{'' if r['merged'] else ' (open)'} | {r['lead']:.0f} | {r['worker']:.0f} | {r['review']:.0f} | "
                     f"{r['checks']:.0f} | {r['merge_checks']:.0f} | {r['parked']:.0f} | {r['other']:.0f} |")
    lines += ["", "Live sessions: " + ", ".join(f"{k}: {100 * v // total}%" for k, v in st["live_minutes"].items())]
    if st["idle_gaps"]:
        lines.append("Idle gaps: " + ", ".join(f"{g['minutes']} min from {g['from']}" for g in st["idle_gaps"]))
    lines += ["", "| Role | Sessions | Calls | Active min | Turns | Tokens | Cost ($) |", "|---|---|---|---|---|---|---|"]
    for role, r in st["roles"].items():
        lines.append(f"| {role} | {r['sessions']} | {r.get('calls', r['sessions'])} | "
                     f"{'' if r['minutes'] is None else round(r['minutes'])} | {'' if r['turns'] is None else r['turns']} | "
                     f"{r.get('tokens') or ''} | {r['cost']:.2f}"
                     + (f" (+{r['uncounted_calls']} older calls not counted)" if r.get("uncounted_calls") else "")
                     + (f" (incl. {r['quick_looks']} quick looks)" if r.get("quick_looks") else "") + " |")
    return "\n".join(lines)


def alert_spans(ev: list[dict]) -> list[dict]:
    """The health alerts of an event record, each with how long it was open (None: never cleared)."""
    out, open_ = [], {}
    for e in ev:
        if e["kind"] == "alert":
            a = {"key": e.get("key"), "severity": e.get("severity") or "routine", "text": e.get("text") or e.get("key"),
                 "issue": e.get("issue"), "minutes": None}
            open_[a["key"]] = a
            out.append(a)
        elif e["kind"] == "alert_cleared" and e.get("key") in open_:
            open_.pop(e["key"])["minutes"] = e.get("minutes")
    return out


def previous_milestone(milestone: str) -> str | None:
    """The milestone built before this one: the one before it on the roadmap that has an event
    record, else the one that started last before it. Never `polish`: it runs alongside."""
    ev = read_events(milestone)
    if not ev:
        return None
    roadmap = read_roadmap()
    if milestone in roadmap:
        earlier = [m for m in roadmap[:roadmap.index(milestone)] if m != "polish" and read_events(m)]
        if earlier:
            return earlier[-1]
    first = ev[0]["t"]
    best = None
    for path in BUILD_DIR.glob("events-*.jsonl"):
        name = path.stem[len("events-"):]
        if path == events_file(milestone) or name == "polish":
            continue
        other = read_events(name)
        if other and other[0]["t"] < first and (best is None or other[0]["t"] > best[0]):
            best = (other[0]["t"], name)
    if not best:
        return None
    # The file name is the title made safe for a path: the state file keeps the title itself.
    try:
        return json.loads(state_file(best[1]).read_text()).get("milestone") or best[1]
    except (OSError, ValueError, AttributeError):
        return best[1]


def retro_comparison(milestone: str) -> str:
    """This milestone's headline numbers beside the previous milestone's, from both event records."""
    prev = previous_milestone(milestone)
    if not prev:
        return "**Compared with the previous milestone:** none recorded in this clone."

    def headline(m: str) -> dict:
        st = stats(m)
        if not st.get("events"):
            return {}
        leads = sorted(r["lead"] for r in st["issues"].values() if r["merged"])
        return {"Wall clock (h)": st["window"]["hours"], "Merged": st["merged"], "Parked": st["parked"],
                "Median lead per merged issue (min)": round(leads[len(leads) // 2]) if leads else "-",
                "Send-backs by the reviewer": st["sent_back"], "Merged on the first review": st["first_pass"],
                "Cost ($)": round(sum(r["cost"] for r in st["roles"].values()), 2),
                "Critical health alerts": sum(1 for a in alert_spans(read_events(m)) if a["severity"] == "critical")}
    cur, old = headline(milestone), headline(prev)
    rows = [f"| {k} | {cur.get(k, '-')} | {old.get(k, '-')} |" for k in cur]
    return "\n".join([f"**Compared with the previous milestone** (`{prev}`)", "", f"| | This one | `{prev}` |",
                      "|---|---|---|", *rows])


COUNCIL_HEAD = re.compile(r"\*\*Council: ([A-Za-z ]+?)\*\*\s*·\s*(\d+) of (\d+) members agree")
RESPONSE_LABELS = (("fixed", re.compile(r"fixed\b[^:\n]*:", re.I)),
                   ("rejected", re.compile(r"rejected\b[^:\n]*:", re.I)),
                   ("owner", re.compile(r"left for the owner\b[^:\n]*:", re.I)))
RESPONSE_HEADINGS = (("fixed", re.compile(r"fixed\b", re.I)), ("rejected", re.compile(r"rejected\b", re.I)),
                     ("owner", re.compile(r"(left )?for the owner\b", re.I)))
LIST_ITEM = re.compile(r"\s*(?:[-*+]|\d+[.)])\s+(.*\S)")


def council_response_counts(section: str) -> dict[str, int] | None:
    """Count the points of the `## Orchestrator response` section in the form /build §3½ asks
    for: `fixed: …`, `rejected because: …`, `left for the owner: …` and `blockers: …`, each label
    plain or bold, on a line of its own or a list item, with its points inline or as list items
    below (a `###` subheading with one of the names works the same). Inline points are counted by
    their `;` or numbers (`1) … 2) …`), else as one; text starting with `none` counts nothing; the
    `blockers:` line and its items count for no one. None when no label is recognised."""
    empty = re.compile(r"(none|nothing|n/a)\b.*|-+\W*", re.I | re.S)     # inline: "none that change scope"
    empty_item = re.compile(r"(none|nothing|n/a|-+)\W*", re.I)             # a list item that only says none
    inline = {"fixed": 0, "rejected": 0, "owner": 0}     # points written on the label line
    below = dict(inline)                                  # list items under a label or subheading
    current, seen = None, False
    for raw in section.splitlines():
        line = raw.strip()
        if not line:
            continue
        head = re.match(r"#{3,6}\s+(.*)", line)
        if head:
            current = next((k for k, rx in RESPONSE_HEADINGS if rx.match(head.group(1).strip().strip("*_ "))), None)
            seen = seen or current is not None
            continue
        item = LIST_ITEM.match(raw)
        text = (item.group(1) if item else line)
        plain = re.sub(r"[*_]", "", text).strip()
        if re.match(r"blockers\b[^:\n]*:", plain, re.I):
            current = None
            continue
        label = next((k for k, rx in RESPONSE_LABELS if rx.match(plain)), None)
        if label:
            current, seen = label, True
            rest = plain.split(":", 1)[1].strip()
            if rest and not empty.fullmatch(rest):
                numbered = len(re.findall(r"(?:^|\s)\(?\d+[.)]\s", " " + rest))
                inline[label] += numbered if numbered > 1 else len([x for x in rest.split(";") if x.strip()])
        elif current and item and not empty_item.fullmatch(plain):
            below[current] += 1
    if not seen:
        return None
    # Items listed below a label are the points; otherwise the points written on the label line.
    return {k: below[k] or inline[k] for k in inline}


def council_plan(milestone: str) -> dict | None:
    """The council's verdict on the milestone's plan and the orchestrator's answer to it, read from
    `docs/prd/<name>.council.md` (header line `**Council: REVISE**  ·  3 of 3 members agree`, then
    `## Orchestrator response`). None when there is no such report."""
    prd = prd_of(milestone)
    slug = milestone.split()[0] if milestone.split() else milestone
    path = (prd.with_name(prd.stem + ".council.md") if prd else PRD_DIR / f"{slug}.council.md")
    try:
        text = path.read_text()
    except OSError:
        return None
    head = COUNCIL_HEAD.search(text)
    if not head:
        return None
    out = {"verdict": head.group(1).strip(), "agree": int(head.group(2)), "members": int(head.group(3)),
           "file": str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path), "response": None}
    m = re.search(r"^##\s+Orchestrator response\s*$(.*?)(?=^##\s|\Z)", text, re.I | re.M | re.S)
    if m:
        out["response"] = council_response_counts(m.group(1)) or {}
    return out


def council_plan_line(milestone: str) -> str:
    """`Council: REVISE (3 of 3) → 13 fixed, 3 rejected, 0 for the owner`; a REVISE nobody answered
    reads `unanswered`. Empty when the milestone has no council report."""
    c = council_plan(milestone)
    if not c:
        return ""
    line = f"Council: {c['verdict']} ({c['agree']} of {c['members']})"
    if c["verdict"].upper() == "REVISE":
        r = c["response"]
        if r is None:
            line += " → unanswered"
        elif not r:
            line += " → answered, but the response lists no fixed/rejected/owner points"
        else:
            line += f" → {r['fixed']} fixed, {r['rejected']} rejected, {r['owner']} for the owner"
    return line + f" (`{c['file']}`)"


def retro_report(milestone: str) -> str:
    """The numbers of one milestone's build, from the event record: where the time went, what
    came back from review and why, what was parked and why. No model involved."""
    ev = read_events(milestone)
    if not ev:
        return f"No event record for `{milestone}` (built before ship-kit 1.17, or nothing ran)."
    med = lambda xs: sorted(xs)[len(xs) // 2] if xs else 0
    by_issue: dict[int, list[dict]] = {}
    for e in ev:
        if e.get("issue") is not None:
            by_issue.setdefault(e["issue"], []).append(e)
    merged = [n for n, es in by_issue.items() if any(e["kind"] == "merged" for e in es)]
    work = {n: sum(e.get("minutes", 0) for e in es if e["kind"] == "run_end" and e.get("role") == "worker") for n, es in by_issue.items()}
    review = {n: sum(e.get("minutes", 0) for e in es if e["kind"] == "run_end" and e.get("role") == "reviewer") for n, es in by_issue.items()}
    total = {}
    for n in merged:
        es = by_issue[n]
        first = min(e["t"] for e in es if e["kind"] == "worker_start") if any(e["kind"] == "worker_start" for e in es) else es[0]["t"]
        total[n] = (max(e["t"] for e in es if e["kind"] == "merged") - first) / 60
    sent_back = [e for e in ev if e["kind"] == "sent_back" and not reviewed_out(e)]
    checks_back = [e for e in ev if e["kind"] == "sent_back" and reviewed_out(e)]
    first_pass = [n for n in merged if not any(e["kind"] == "sent_back" and not reviewed_out(e) for e in by_issue[n])]
    parks = [e for e in ev if e["kind"] == "parked"]
    box_backs = [e for e in sent_back + checks_back if re.search(r"done.when|\bbox(es)?\b|agreed check", e.get("finding") or "", re.I)]
    skipped_agree = [e for e in ev if e["kind"] == "agreement_skipped"]
    not_checked = [e for e in ev if e["kind"] == "not_checked"]
    pauses = [e for e in ev if e["kind"] in ("paused_limit", "paused_disk")]
    tm = [e for e in ev if e["kind"] == "tm"]
    # Calls recorded before 1.42 carry the session's running total as their cost: not added (as in stats).
    tm_known = [e for e in tm if "session" in e]
    tm_cost = sum(e.get("cost") or 0 for e in tm_known)
    wall = (ev[-1]["t"] - ev[0]["t"]) / 60
    checks = {n: sum(e.get("minutes", 0) for e in es if e["kind"] in ("checks_waited", "checks_red")) for n, es in by_issue.items()}
    mchecks = {n: sum(e.get("minutes", 0) for e in es if e["kind"] == "checks_waited_merge") for n, es in by_issue.items()}
    m_sum = sum(mchecks[n] for n in merged)
    w_sum, r_sum, t_sum = sum(work[n] for n in merged), sum(review[n] for n in merged), sum(total.values())
    c_sum = sum(checks[n] for n in merged)
    depths = [e.get("depth") for e in ev if e["kind"] == "review_depth"]
    red_ci = [e for e in ev if e["kind"] == "checks_red"]
    lines = [f"**{len(merged)} merged · {len(parks)} parks · {len(pauses)} pauses** in {wall / 60:.1f} h wall clock", ""]
    if merged:
        lines += ["| Per merged issue | Median | Share of its time |", "|---|---|---|",
                  f"| Worker sessions | {med([work[n] for n in merged]):.0f} min | {100 * w_sum / max(t_sum, 1):.0f}% |",
                  f"| Reviewer sessions | {med([review[n] for n in merged]):.0f} min | {100 * r_sum / max(t_sum, 1):.0f}% |",
                  f"| Waiting for checks before review | {med([checks[n] for n in merged]):.0f} min | {100 * c_sum / max(t_sum, 1):.0f}% |",
                  f"| Waiting for checks before merge | {med([mchecks[n] for n in merged]):.0f} min | {100 * m_sum / max(t_sum, 1):.0f}% |",
                  f"| Waiting (verify, queue, pauses, other) | {med([max(0, total[n] - work[n] - review[n] - checks[n] - mchecks[n]) for n in merged]):.0f} min | {100 * max(0, t_sum - w_sum - r_sum - c_sum - m_sum) / max(t_sum, 1):.0f}% |",
                  f"| Start to merge | {med(list(total.values())):.0f} min | |", "",
                  f"Merged on the first review: {len(first_pass)} of {len(merged)} ({100 * len(first_pass) // len(merged)}%). "
                  f"Workers in parallel on average: {sum(work.values()) / max(wall, 1):.1f} of {CONFIG['workers']}.", ""]
        if depths or red_ci:
            short = sorted({e["issue"] for e in ev if e["kind"] == "review_depth" and e.get("depth") == "short"})
            lines += [f"Reviews: {depths.count('short')} short" + (f" ({', '.join(f'#{n}' for n in short)})" if short else "")
                      + f", {depths.count('full')} full. Red checks sent straight back to the worker: {len(red_ci)} "
                      "(no review round spent).", ""]
    if sent_back:
        lines.append(f"**Sent back by the reviewer: {len(sent_back)} times**")
        lines += [f"- #{e['issue']} round {e.get('round', '?')}: {e.get('finding') or '(no finding text)'}" for e in sent_back[:25]]
        lines.append("")
    if checks_back:
        lines.append(f"**Sent back by the dispatcher's own checks: {len(checks_back)} times** "
                     "(metadata, agreed commands, red checks or a refused merge; no reviewer session spent)")
        lines += [f"- #{e['issue']}: {e.get('finding') or '(no finding text)'}" for e in checks_back[:25]]
        lines.append("")
    if sent_back or checks_back:
        lines += [f"Send-backs on a failed Done-when box (reviewer or agreed check): {len(box_backs)}; on something else: "
                  f"{len(sent_back) + len(checks_back) - len(box_backs)}.", ""]
    if skipped_agree or not_checked:
        lines += [f"**Contract** agreements skipped on a timeout: {len(skipped_agree)}; required checks not run: {len(not_checked)}.", ""]
    if parks:
        causes: dict[str, list[int]] = {}
        for e in parks:
            causes.setdefault(park_cause(e.get("reason", "")), []).append(e["issue"])
        lines.append("**Parked**")
        lines += [f"- {c}: {len(ns)} ({', '.join('#' + str(n) for n in ns)})" for c, ns in sorted(causes.items(), key=lambda kv: -len(kv[1]))]
        lines.append("")
    if pauses:
        lines += ["**Paused** " + ", ".join(f"{sum(1 for e in pauses if e['kind'] == k)}× {label}" for k, label in
                                             (("paused_limit", "usage limit"), ("paused_disk", "disk full")) if any(e["kind"] == k for e in pauses)), ""]
    alerts = alert_spans(ev)
    if alerts:
        crit = [a for a in alerts if a["severity"] == "critical"]
        lines.append(f"**Health alerts: {len(alerts)}** ({len(crit)} critical, from `scripts/build.py health`)")
        lines += [f"- {a['severity']}: {a['text']} ("
                  + (f"open {a['minutes']} min" if a["minutes"] is not None else "still open at the end") + ")"
                  for a in alerts[:25]]
        lines.append("")
    if tm_cost:
        lines += [f"**Task manager usage** {len(tm)} calls, ${tm_cost:.2f} at API prices"
                  + (f" (+{len(tm) - len(tm_known)} older calls not counted)" if len(tm_known) < len(tm) else ""), ""]
    if tm:
        counts: dict[str, int] = {}
        for e in tm:
            if e.get("event") in ("heartbeat", "finished", "retro") or e.get("light"):
                continue
            key = f"{e.get('event')} → {e.get('verdict') or 'no verdict'}"
            counts[key] = counts.get(key, 0) + 1
        if counts:
            lines += ["**Task manager decisions** " + ", ".join(f"{k} ×{v}" for k, v in sorted(counts.items())), ""]
    asked = [e for e in ev if e["kind"] == "council_merge"]
    # A verdict that arrived after the merge replaces the miss recorded for the same PR.
    missed = [e for e in ev if e["kind"] == "council_missed" and not any(a.get("pr") == e.get("pr") for a in asked)]
    spec = []
    try:
        for line in (BUILD_DIR / "council.jsonl").read_text().splitlines():
            c = json.loads(line)
            if c.get("purpose") == "spec" and ev[0]["t"] - 86400 <= c.get("t", 0) <= ev[-1]["t"]:
                spec.append(c)
    except (OSError, ValueError):
        pass
    plan_line = council_plan_line(milestone)
    if plan_line:
        lines += [plan_line, ""]
        spec = []   # the report says more than the call's record
    if asked or missed or spec:
        parts = [f"plan reviewed: {c.get('verdict') or 'no verdict'} ({c.get('agree', '?')} of {c.get('members', '?')} agree)" for c in spec]
        parts += [f"risky merges with a verdict: {len(asked)} (" + ", ".join(f"#{e['issue']} {e.get('verdict')}" for e in asked) + ")"] if asked else []
        parts += [f"risky merges WITHOUT a verdict: {len(missed)} (" + ", ".join(f"#{e['issue']}" for e in missed) + ")"] if missed else []
        blocks = {e["pr"] for e in asked if e.get("verdict") == "BLOCK"} | \
            {e.get("pr") for e in ev if e["kind"] in ("council_overruled", "council_upheld")}
        overruled = {e.get("pr") for e in ev if e["kind"] == "council_overruled"} & blocks
        if blocks:
            upheld = {e.get("pr") for e in ev if e["kind"] == "council_upheld"} & blocks
            parts += [f"BLOCK overruled by the reviewer and merged: {len(overruled)} of {len(blocks)}"
                      + (f", upheld and fixed: {len(upheld)}" if upheld else "")
                      + (" — a high share means the council lacks context, not that the code is fine" if len(overruled) * 2 > len(blocks) else "")]
        lines += ["**Council** " + "; ".join(parts), ""]
    slow = sorted(total.items(), key=lambda kv: -kv[1])[:3]
    if slow:
        lines.append("**Slowest** " + ", ".join(f"#{n} {m_:.0f} min ({sum(1 for e in by_issue[n] if e['kind'] == 'sent_back')} sent back)" for n, m_ in slow))
    return "\n".join(lines).rstrip() + "\n"


def read_roadmap() -> list[str]:
    if not MILESTONE_FILE.exists():
        return []
    return [l.strip() for l in MILESTONE_FILE.read_text().splitlines() if l.strip()]


def prune_logs(now: float | None = None) -> list[str]:
    """Remove the raw session logs (worker, reviewer, agree, task manager) of older milestones:
    keep those written since the first event of the last `keep_logs_milestones` milestones, or in
    the last `keep_logs_days` days, whichever keeps more. dispatcher.log, the events, state, retro
    and council files stay: they are small, and the retro compares against them. Returns the
    names it removed."""
    keep_n = int(CONFIG.get("keep_logs_milestones", 5) or 0)
    keep_days = float(CONFIG.get("keep_logs_days", 14) or 0)
    if (not keep_n and not keep_days) or not LOG_DIR.is_dir():
        return []
    now = time.time() if now is None else now
    spans = []                  # (last event, first event) of every milestone with events
    for path in BUILD_DIR.glob("events-*.jsonl"):
        times = []
        for line in path.read_text(errors="replace").splitlines():
            try:
                times.append(float(json.loads(line)["t"]))
            except (ValueError, KeyError, TypeError):
                continue
        if times:
            spans.append((max(times), min(times)))
    spans.sort(reverse=True)
    cutoffs = []
    if keep_n:
        # Fewer milestones than N: every log stays (nothing proves a log is older than them all).
        cutoffs.append(min(first for _, first in spans[:keep_n]) if len(spans) >= keep_n else 0.0)
    if keep_days:
        cutoffs.append(now - keep_days * 86400)
    cutoff = min(cutoffs)
    removed = []
    for path in sorted(LOG_DIR.iterdir()):
        if path.name == "dispatcher.log" or not path.is_file():
            continue
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
                removed.append(path.name)
        except OSError:
            continue
    if removed:
        log(f"pruned {len(removed)} old session log(s) from {LOG_DIR} "
            f"(kept the last {keep_n} milestones or {keep_days:g} days)")
    return removed


def ensure_build_dir() -> None:
    """`.build/` is local scratch: logs, counters, the milestone. It ignores itself so no
    repository needs a .gitignore line for it."""
    BUILD_DIR.mkdir(exist_ok=True)
    ignore = BUILD_DIR / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n")


# --------------------------------------------------------------------------- guards

VERSION_PATHS = {"VERSION", "@@VERSION_FILE@@"} - {""}


def deploying_workflows() -> list[str]:
    """Workflows that deploy on a push to the integration branch. Autonomy is only safe
    when `/ship` stands between merges and users; a repo that deploys every merge opts in
    with `build.allow_main_deploy: true` and knows what it is doing."""
    hits = []
    for wf in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        text = wf.read_text()
        head = text.split("\njobs:")[0]
        looks_deploy = "deploy" in wf.name.lower() or "action-hosting-deploy" in text
        if not looks_deploy or "ship-kit: deploys the released tag" in text:
            # The marker is for a workflow that checks out the latest release tag before it
            # deploys (with fresh data on top), so merges cannot reach users through it.
            continue
        # A deploy that a scheduled or chained job starts publishes whatever is at the head of
        # the branch at that moment: an unreleased merge goes live at an unpredictable time
        # (sekond/wattlas: data refresh, OG cards, Instagram jobs, 16 deploys in three weeks).
        if re.search(r"^\s*(schedule|workflow_run|repository_dispatch):", head, re.M):
            hits.append(f"{wf.name} (scheduled/chained)")
            continue
        # `on: [push, ...]` or a `push:` block.
        if re.search(r"^on:\s*\[[^\]]*\bpush\b", head, re.M):
            hits.append(wf.name)
            continue
        m = re.search(r"^\s*push:\s*\n((?:[ \t]+.*\n?)*)", head, re.M)
        if not m:
            continue
        block = m.group(1)
        # A `paths:` filter gates the deploy only when every path is the version file
        # (release.yml: VERSION). `paths: [site/**]` still deploys every merge that touches
        # the site, which is most of them (sekond/wattlas deploy-firebase.yml).
        pm = re.search(r"^\s*paths:\s*(\[[^\]]*\]|(?:\n\s*-\s*.+)+)", block, re.M)
        if pm:
            paths = [p.strip().strip("'\"") for p in re.split(r"[,\n]", pm.group(1).strip("[]")) if p.strip()]
            paths = [p.lstrip("- ").strip().strip("'\"") for p in paths]
            if paths and all(p in VERSION_PATHS for p in paths):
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
                 f"`{INTEGRATION}`: {', '.join(deploys)}. A merge by the build would reach "
                 "users without `/ship`. Set `build.allow_main_deploy: true` in .ship-kit.yml "
                 "to accept that. Or gate it: deploy on `paths: [VERSION]` only, and make scheduled or chained "
                 "deploys check out the latest release tag, marked with a `# ship-kit: deploys the released tag` comment.")


def skill_installed(name: str) -> bool:
    """Whether Claude Code on this machine has a skill called `name`: a personal one
    (~/.claude/skills/<name>), one of the claude.ai account's skills or plugins synced to
    ~/.claude/skills/synced/ or ~/.claude/plugins/synced/, or one from an installed plugin
    (~/.claude/plugins/cache/)."""
    claude = Path.home() / ".claude"
    if (claude / "skills" / name / "SKILL.md").is_file():
        return True
    named = re.compile(rf"^name:\s*[\"']?{re.escape(name)}[\"']?\s*$", re.M)
    # the account's synced skills and plugins, and installed plugins (cache); not marketplaces/,
    # which also holds plugins that are not installed
    for base in (claude / "skills" / "synced", claude / "plugins" / "synced", claude / "plugins" / "cache"):
        if not base.is_dir():
            continue
        for skill in base.rglob("SKILL.md"):
            try:
                text = skill.read_text(errors="replace")[:2000]
            except OSError:
                continue
            parts = text.split("---", 2)
            if text.startswith("---") and len(parts) == 3 and named.search(parts[1]):
                return True
    return False


def git_identity() -> bool:
    """Whether git can make a commit here: user.name and user.email are both set (#197)."""
    get = lambda key: subprocess.run(["git", "config", key], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    return bool(get("user.name") and get("user.email"))


def quality_gaps() -> list[str]:
    """Checks the configuration asks for but this machine cannot run: the sessions would skip
    them and say so in every review. Said once at start, so the owner can install them."""
    gaps = []
    if CONFIG.get("design", True) and not skill_installed("impeccable"):
        gaps.append("build.design is on but the impeccable skill is not installed "
                    "(npx skills add pbakaus/impeccable -g): UI PRs get no design audit")
    if CONFIG.get("humanize", True) and not skill_installed("humanizer"):
        gaps.append("build.humanize is on but no humanizer skill reaches this machine (add the "
                    "Anthropic Directory humanizer plugin on claude.ai and sign this terminal in "
                    "with the account): user-facing text is not checked for AI tells")
    return gaps


# --------------------------------------------------------------------------- claude runs

@dataclass
class Run:
    kind: str           # worker | reviewer
    issue: int
    proc: subprocess.Popen
    log: Path           # raw session output (stream-json for workers)
    readable: Path      # the same, as text: assistant prose and `$ command` lines
    started: float
    cwd: Path
    pr: int | None = None
    offset: int = 0                       # how far the raw log has been parsed
    tool_calls: list = field(default_factory=list)   # (t, name, summary, is_error)
    answered: set = field(default_factory=set)       # tool_use ids that got their result
    ready_at_start: bool = False                     # its PR was already open and ready (a send-back round)
    edited: set = field(default_factory=set)
    turns: int = 0
    last_event: float = field(default_factory=time.time)
    first_edit: float | None = None
    last_commit: float | None = None
    signaled: set = field(default_factory=set)
    extensions: int = 0
    pending_error: str | None = None      # a tool_use id whose result is still to come
    failed_text: str = ""                 # the CLI's own error result, when the session ended on one
    disk_error: bool = False              # a tool call failed because the disk is full
    expired: bool = False                 # the watchdog ended it for running past its limit
    heartbeat_calls: int = 0              # tool calls seen at the last heartbeat
    heartbeat_seen: bool = False          # a heartbeat has looked at this session
    heartbeat_told: bool = False          # the task manager already heard it stalled
    ceiling_min: float = 0                # hard limit in minutes, extensions included; 0 = none
    session_id: str | None = None         # from the stream's init event; `claude --resume <id>` reopens it
    cost_total: float = 0.0               # the result record's total_cost_usd: the session's running total
    tokens: int = 0                       # input + output tokens the result record reports

    def timed_out(self) -> bool:
        limit = {"worker": CONFIG["worker_timeout_min"], "reviewer": CONFIG["reviewer_timeout_min"],
                 "agree": CONFIG.get("agree_timeout_min", 5)}[self.kind]
        allowed = limit * 60 * (1 + self.extensions)
        if self.ceiling_min:
            allowed = min(allowed, self.ceiling_min * 60)
        return time.time() - self.started > allowed


def descendants(root: int) -> list[int]:
    """Every live process below `root`, from /proc. The CLI runs each shell call in a session of
    its own, so a process group alone does not reach what a session started."""
    children: dict[int, list[int]] = {}
    try:
        for entry in os.listdir("/proc"):
            if entry.isdigit():
                try:
                    stat = Path(f"/proc/{entry}/stat").read_text(errors="replace")
                except OSError:
                    continue
                children.setdefault(int(stat.rsplit(")", 1)[1].split()[1]), []).append(int(entry))
    except OSError:
        return []
    found, todo = [], [root]
    while todo:
        for child in children.get(todo.pop(), []):
            found.append(child)
            todo.append(child)
    return found


def with_marker(env: dict[str, str]) -> tuple[dict[str, str], str]:
    """Tag a session's environment. Whatever it starts inherits the tag, even a server backgrounded
    from a subshell that has since exited, which is no longer anyone's descendant."""
    import uuid
    marker = uuid.uuid4().hex
    return {**env, "BUILD_SESSION_ID": marker}, marker


def marked(marker: str) -> list[int]:
    needle = f"BUILD_SESSION_ID={marker}".encode()
    found = []
    my_uid = os.getuid()
    try:
        entries = [e for e in os.listdir("/proc") if e.isdigit()]
    except OSError:
        return []
    for entry in entries:
        try:
            p = Path(f"/proc/{entry}")
            if p.stat().st_uid != my_uid:
                continue
            if needle in (p / "environ").read_bytes().split(b"\0"):
                found.append(int(entry))
        except OSError:
            continue
    return found


def end_orphans(proc: subprocess.Popen) -> None:
    """After a session ended on its own: what it started and left running (a server it backgrounded
    and forgot) still carries its marker. Nothing a session starts is meant to outlive it."""
    import signal
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    for pid in marked(getattr(proc, "build_marker", "")) if getattr(proc, "build_marker", "") else []:
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def kill_tree(proc: subprocess.Popen) -> None:
    """End a session and what it started (a dev server, a browser, a test runner): its process
    group, every descendant that left the group, and every orphan carrying its marker."""
    import signal
    below = descendants(proc.pid)       # before the kill: orphans lose their parent link
    marker = getattr(proc, "build_marker", "")
    if marker:
        below += [p for p in marked(marker) if p != proc.pid and p not in below]
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        proc.kill()
    for pid in below:
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def run_group(cmd, *, timeout: float, cwd=None, env=None, shell: bool = False, tick=None) -> subprocess.CompletedProcess:
    """subprocess.run in its own process group, killed whole on a timeout. `tick` runs every few
    seconds meanwhile, so a long call does not stop the watch on the live sessions."""
    clean_env = clean_git_env(env if env is not None else dict(os.environ))
    tagged, marker = with_marker(clean_env)
    proc = subprocess.Popen(cmd, cwd=cwd, env=tagged, shell=shell, text=True, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    proc.build_marker = marker
    deadline = time.time() + timeout
    while True:
        try:
            out, err = proc.communicate(timeout=max(0.1, min(3, deadline - time.time())))
            end_orphans(proc)    # the demo's app, a server the suite left
            return subprocess.CompletedProcess(cmd, proc.returncode, out, err)
        except subprocess.TimeoutExpired:
            if time.time() >= deadline:
                kill_tree(proc)
                try:
                    proc.communicate(timeout=10)
                except subprocess.TimeoutExpired:   # something still holds the pipes: leave it
                    pass
                raise subprocess.TimeoutExpired(cmd, timeout) from None
            if tick:
                try:
                    tick()
                except Exception as e:  # noqa: BLE001 — the watch must not end the call it watches
                    log(f"watchdog failed: {e!r}")


def claude_cmd(prompt: str, model: str, *, stream: bool) -> list[str]:
    cmd = ["claude", "-p", prompt, "--model", model, "--dangerously-skip-permissions",
           "--max-turns", str(CONFIG["max_turns"])]
    # Workers and reviewers stream every tool call as it happens: the dispatcher watches workers,
    # and both report their turns and cost in the stream's result record.
    cmd += ["--output-format", "stream-json", "--verbose"] if stream else ["--output-format", "text"]
    return cmd


def start_run(kind: str, issue: int, prompt: str, model: str, cwd: Path, attempt: int, pr: int | None = None,
              needs: list[str] | None = None) -> Run:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    stream = kind in STREAMED
    # One pair of files per session. A redirected worker keeps its attempt number, so the
    # name gets a letter suffix rather than overwriting the session it replaced.
    stem = f"{kind}-{issue}.{attempt}"
    for suffix in ("", *"bcdefghijklmnopqrstuvwxyz"):
        if not (LOG_DIR / f"{stem}{suffix}.log").exists():
            stem += suffix
            break
    logf = LOG_DIR / f"{stem}.log"
    readable = LOG_DIR / f"{stem}.txt"
    cmd = claude_cmd(prompt, model, stream=stream)
    header = f"$ {' '.join(shlex.quote(a) for a in cmd)}\n\n"
    readable.write_text(header)
    fh = open(logf, "w")
    if not stream:
        fh.write(header)
        fh.flush()
    tagged, marker = with_marker(session_env(needs))
    proc = subprocess.Popen(cmd, cwd=cwd, stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            env=tagged, start_new_session=True)
    proc.build_marker = marker
    log(f"{kind} for #{issue} started (attempt {attempt}, pid {proc.pid}, {cwd.name})")
    return Run(kind, issue, proc, logf, readable, time.time(), cwd, pr)


def log_tail(path: Path, lines: int = 40) -> str:
    """The session's output, without the command header (whose prompt could itself contain
    the words the outcome checks look for)."""
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return ""
    body = text.split("\n\n", 1)[1] if "\n\n" in text else text
    return "\n".join(body.splitlines()[-lines:])


STREAMED = ("worker", "reviewer")     # roles whose raw log is stream-json, with a readable .txt beside it


def run_tail(run: Run, lines: int = 40) -> str:
    return log_tail(run.readable if run.kind in STREAMED else run.log, lines)


DISK_FULL = re.compile(r"EDQUOT|ENOSPC|No space left on device|Disk quota exceeded", re.I)


def hit_disk_full(run: Run, code: int) -> bool:
    """The machine, not the issue: a full temp folder makes every command fail, and the session
    may still exit 0 (sekond/wattlas, 2026-11-10: five issues parked in an hour). Read from what
    failed, never from what the session wrote: an issue about ENOSPC handling talks about it."""
    said = run.failed_text if run.kind in STREAMED else run_tail(run, 60)
    return (run.kind == "worker" and run.disk_error) or (code != 0 and bool(DISK_FULL.search(said)))


def low_disk() -> str | None:
    """The first folder sessions write to that has less than `min_free_mb` left, or None."""
    floor = CONFIG.get("min_free_mb", 500)
    places = [ROOT, Path(os.environ.get("TMPDIR") or "/tmp")]
    if os.environ.get("CLAUDE_CODE_TMPDIR"):
        places.append(Path(os.environ["CLAUDE_CODE_TMPDIR"]))
    for place in places:
        try:
            free = shutil.disk_usage(place).free // (1024 * 1024)
        except OSError:
            continue
        if free < floor:
            return f"{place}: {free} MB free (needs {floor})"
    return None


def code_failed(run: Run) -> bool:
    return bool(run.failed_text) or run.expired


def hit_usage_limit(run: Run, code: int) -> str | None:
    """A limit is the CLI's own failure. A session that ended normally can say "rate limit" or
    "resets at midnight" about its work as much as it likes."""
    if run.kind in STREAMED:     # their readable log is prose and commands: only the CLI's own failure counts
        text = run.failed_text
    else:
        text = run_tail(run, 60) if code != 0 else ""
    if USAGE_LIMIT.search(text):
        m = RESET_AT.search(text)
        return m.group(1).strip() if m else "unknown"
    return None


def ingest(run: Run) -> None:
    """Read the worker's new stream-json lines: tool calls, edits, turns, prose. The readable
    sidecar gets the prose and one `$ command` line per shell call. Reviewers stream too."""
    if run.kind not in STREAMED:
        return
    try:
        with open(run.log, "rb") as fh:
            fh.seek(run.offset)
            chunk = fh.read()
    except OSError:
        return
    if not chunk:
        return
    lines = chunk.split(b"\n")
    if not chunk.endswith(b"\n"):
        chunk_complete = b"\n".join(lines[:-1]) + (b"\n" if len(lines) > 1 else b"")
        lines = lines[:-1]
    else:
        chunk_complete = chunk
    run.offset += len(chunk_complete)
    out = []
    now = time.time()
    for raw in lines:
        if not raw.strip():
            continue
        try:
            ev = json.loads(raw)
        except json.JSONDecodeError:
            out.append(raw.decode(errors="replace"))
            continue
        run.last_event = now
        kind = ev.get("type")
        if kind == "system" and ev.get("session_id") and not run.session_id:
            run.session_id = ev["session_id"]
            out.append(f"(session {run.session_id} — reopen with: claude --resume {run.session_id})")
        if kind == "assistant":
            run.turns += 1
            for block in (ev.get("message") or {}).get("content") or []:
                if block.get("type") == "text" and block.get("text"):
                    out.append(block["text"])
                elif block.get("type") == "tool_use":
                    name = block.get("name", "")
                    inp = block.get("input") or {}
                    if name == "Bash":
                        summary = (inp.get("command") or "").strip()
                        out.append(f"$ {summary}")
                        if re.search(r"\bgit\b[^\n]*\bcommit\b", summary):
                            run.last_commit = now
                    else:
                        summary = inp.get("file_path") or inp.get("pattern") or inp.get("path") or ""
                    if name in ("Edit", "Write", "MultiEdit", "NotebookEdit") and inp.get("file_path"):
                        run.edited.add(inp["file_path"])
                        run.first_edit = run.first_edit or now
                    run.tool_calls.append([now, name, summary[:300], False, block.get("id")])
        elif kind == "user":
            for block in (ev.get("message") or {}).get("content") or []:
                if block.get("type") == "tool_result" and block.get("tool_use_id"):
                    run.answered.add(block["tool_use_id"])
                if block.get("type") == "tool_result" and block.get("is_error"):
                    if DISK_FULL.search(str(block.get("content") or "")):
                        run.disk_error = True
                    tid = block.get("tool_use_id")
                    for call in reversed(run.tool_calls):
                        if call[4] == tid:
                            call[3] = True
                            break
        elif kind == "result":
            usage = ev.get("usage") or {}
            if isinstance(usage, dict):
                run.tokens = sum(int(usage.get(k) or 0) for k in ("input_tokens", "output_tokens",
                                                                   "cache_read_input_tokens", "cache_creation_input_tokens"))
            if isinstance(ev.get("num_turns"), int):
                run.turns = max(run.turns, ev["num_turns"])       # the CLI's own count, when it gives one
            if ev.get("total_cost_usd") is not None:
                try:
                    run.cost_total = float(ev["total_cost_usd"])     # the session's running total
                except (TypeError, ValueError):
                    pass
            if ev.get("result"):
                out.append(str(ev["result"]))
            if ev.get("is_error") and ev.get("error"):
                out.append(str(ev["error"]))
            if ev.get("is_error"):
                run.failed_text = f"{ev.get('result') or ''} {ev.get('error') or ''}"
    if out:
        with open(run.readable, "a") as fh:
            fh.write("\n".join(out) + "\n")


# --------------------------------------------------------------------------- signals

def signals(run: Run, live: list[Run], state: "State", issue: Issue | None) -> list[tuple[str, str]]:
    """The patterns that predict a stuck worker, from what it has done so far. Each fires
    once per run. Thresholds come from `build.watch` in .ship-kit.yml."""
    w = CONFIG["watch"]
    now = time.time()
    found = []
    bash = [c for c in run.tool_calls if c[1] == "Bash"]
    k = w["repeat_commands"]
    if k and len(bash) >= k and len({c[2] for c in bash[-k:]}) == 1:
        found.append(("loop", f"the same command ran {k} times in a row: `{bash[-1][2][:120]}`"))
    k = w["failed_tests"]
    tests = [c for c in bash if re.search(r"pytest|npm test|\btest\b|verify", c[2])]
    if k and len(tests) >= k and all(c[3] for c in tests[-k:]):
        found.append(("thrash", f"the test command failed {k} times in a row: `{tests[-1][2][:120]}`"))
    # A worker waiting on its own test run is working: a foreground suite emits nothing for minutes.
    testing = own_test_running(run)
    if w["silent_min"] and now - run.last_event > w["silent_min"] * 60 and run.tool_calls and not testing:
        found.append(("silent", f"no tool call for {int((now - run.last_event) / 60)} minutes"))
    if w["turns_pct"] and run.turns >= CONFIG["max_turns"] * w["turns_pct"] / 100:
        found.append(("turns", f"{run.turns} of {CONFIG['max_turns']} turns used"))
    for other in live:
        if other is not run and other.kind == "worker":
            overlap = run.edited & other.edited
            if overlap:
                found.append(("overlap", f"edits the same files as the worker on #{other.issue}: "
                                         + ", ".join(sorted(overlap)[:5])))
                break
    if w["slow_factor"] and issue and not testing:
        samples = [d for a in issue.areas for d in state.durations.get(a, [])]
        if len(samples) >= SLOW_MIN_SAMPLES:
            samples.sort()
            median = samples[len(samples) // 2]
            # Never below what one full CI run of the tests takes: a worker running them is not slow.
            limit = max(w["slow_factor"] * median, suite_seconds())
            if now - run.started > limit:
                found.append(("slow", f"running {int((now - run.started) / 60)} min; the median of {len(samples)} "
                                      f"delivered sessions in this area is {int(median / 60)} min"))
    if w["no_commit_min"] and run.first_edit:
        since = now - max(run.first_edit, run.last_commit or 0)
        if since > w["no_commit_min"] * 60:
            found.append(("no_commit", f"editing for {int(since / 60)} minutes without a commit"))
    return [(name, text) for name, text in found if name not in run.signaled]


SHORT_REVIEW_LINES = 150


def first_failing_line(head: str) -> tuple[str, str]:
    """(check name, first failing line) of a red check on a commit; ("", "") when none is found
    or GitHub cannot say right now: a quote is a courtesy, never a reason to stop."""
    try:
        data = gh_json("api", f"repos/{REPO}/commits/{head}/check-runs?per_page=100") if head else {}
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, ValueError):
        return "", ""
    for r in (data.get("check_runs", []) if isinstance(data, dict) else []):
        if r.get("conclusion") != "failure" or not r.get("id"):
            continue
        try:
            log_text = sh(["gh", "api", f"repos/{REPO}/actions/jobs/{r['id']}/logs"], check=False, timeout=60).stdout
        except subprocess.TimeoutExpired:
            continue
        lines = log_text[:4_000_000].splitlines()
        line = next((l.strip() for pat in FAILURE_LINES for l in lines if pat.search(l)), "")
        if line:
            return r.get("name", ""), re.sub(r"^\S+Z\s+", "", line)[:300]     # without the log's timestamp
    return "", ""


def pr_ready(issue: int) -> bool:
    try:
        pr = pr_for(f"issue-{issue}")
    except Exception:  # noqa: BLE001
        return False
    return bool(pr) and pr["state"].upper() == "OPEN" and not pr["isDraft"]


SLOW_MIN_SAMPLES = 5
TEST_COMMAND = re.compile(r"pytest|(?:npm|pnpm|yarn) (?:run )?test|make test|python3? -m unittest|\bjest\b|vitest"
                          r"|playwright test|go test|cargo test|\bverify\b|/verify")


def own_test_running(run: Run) -> bool:
    """The worker's last tool call is a test command (or `build.verify_affected`) that has not
    returned yet."""
    if not run.tool_calls:
        return False
    last = run.tool_calls[-1]
    if last[1] != "Bash" or last[4] in run.answered:
        return False
    affected = (CONFIG.get("verify_affected") or "").strip()
    return bool(TEST_COMMAND.search(last[2]) or (affected and affected in last[2]))


_SUITE: tuple[float, float] = (0.0, 0.0)


def suite_seconds() -> float:
    """How long the required test job took in its latest successful run on the integration
    branch (the newest of its last 15 commits that has one): the floor of the slow signal. Only
    with `build.required_checks`; release and bot commits often run no tests, so the head alone
    says little. A value is kept for an hour; a failed read keeps the last value it had."""
    global _SUITE
    names = set(CONFIG.get("required_checks") or [])
    if not names:
        return 0.0
    if time.time() - _SUITE[0] < 3600:
        return _SUITE[1]
    seconds = 0.0
    try:
        shas = sh(["git", "rev-list", "-n", "15", f"origin/{INTEGRATION}"], check=False).stdout.split()
        for sha in shas:
            data = gh_json("api", f"repos/{REPO}/commits/{sha}/check-runs?per_page=100")
            took = [run_seconds(r) for r in (data.get("check_runs", []) if isinstance(data, dict) else [])
                    if r.get("name") in names and r.get("conclusion") == "success"]
            if any(took):
                seconds = max(took)
                break
    except Exception:  # noqa: BLE001 — keep the last value
        seconds = 0.0
    _SUITE = (time.time(), seconds or _SUITE[1])
    return _SUITE[1]


def run_seconds(r: dict) -> float:
    try:
        return (dt.datetime.fromisoformat(r["completed_at"].replace("Z", "+00:00"))
                - dt.datetime.fromisoformat(r["started_at"].replace("Z", "+00:00"))).total_seconds()
    except (KeyError, TypeError, ValueError, AttributeError):
        return 0.0


def recent_calls(run: Run, n: int = 20) -> str:
    rows = []
    for t0, name, summary, err, _ in run.tool_calls[-n:]:
        mark = " (error)" if err else ""
        rows.append(f"- {dt.datetime.fromtimestamp(t0):%H:%M:%S} {name}{mark}: {summary[:160]}")
    return "\n".join(rows) or "- (no tool calls yet)"


# --------------------------------------------------------------------------- worktrees

class BranchBusy(RuntimeError):
    """The branch is checked out in a worktree the dispatcher does not own (another session)."""


def branch_holder(branch: str, mine: Path) -> str | None:
    """The worktree, other than `mine`, that has `branch` checked out, or None. Registrations
    whose directory is gone are pruned first: they hold nothing, and git refuses them anyway."""
    sh(["git", "worktree", "prune"], check=False)
    out = sh(["git", "worktree", "list", "--porcelain"], check=False).stdout
    where = None
    for line in out.splitlines():
        if line.startswith("worktree "):
            where = line[len("worktree "):]
        elif line == f"branch refs/heads/{branch}" and where and Path(where).resolve() != mine.resolve():
            return where
    return None


def foreign_holder(branch: str, mine: Path) -> str | None:
    """A worktree that is not one of the dispatcher's own (`issue-N`, `review-N` under
    .claude/worktrees) and has `branch` checked out. Claude Code sessions keep their worktrees in
    the same folder, so the folder alone says nothing."""
    holder = branch_holder(branch, mine)
    if not holder:
        return None
    h = Path(holder).resolve()
    own = h.parent == WORKTREES.resolve() and re.fullmatch(r"(issue|review)-\d+", h.name)
    return None if own else holder


def worktree(name: str, branch: str, *, create_branch: bool) -> Path:
    path = WORKTREES / name
    holder = foreign_holder(branch, path)
    if holder:
        # Another session works on this branch: a temporary conflict, not a fault of the issue.
        raise BranchBusy(f"branch {branch} is checked out in {holder}")
    sh(["git", "fetch", "origin", "--prune"])
    if path.exists():
        save_leftovers(path, branch)
        sh(["git", "worktree", "remove", "--force", str(path)], check=False)
    WORKTREES.mkdir(parents=True, exist_ok=True)
    remote = sh(["git", "ls-remote", "--heads", "origin", branch]).stdout.strip()
    base = f"origin/{branch}" if remote else f"origin/{INTEGRATION}"
    ahead = sh(["git", "rev-list", "--count", f"{base}..{branch}"], check=False)
    unpushed = int(ahead.stdout.strip() or 0) if ahead.returncode == 0 else 0
    if unpushed and (remote or create_branch):
        # A worker that committed and then died before pushing (a usage limit, a timeout):
        # its commits exist only here. Continue from them; never delete them.
        log(f"{branch}: {unpushed} local commit(s) never pushed — the next attempt continues from them")
        sh(["git", "worktree", "add", "--force", str(path), branch])
    elif remote:
        # Pushed work survives: a retry or a review continues from what is on origin.
        sh(["git", "worktree", "add", "--force", str(path), "-B", branch, f"origin/{branch}"])
    elif create_branch:
        # Nothing pushed: whatever a failed attempt left locally is noise. Start clean.
        sh(["git", "branch", "-D", branch], check=False)
        sh(["git", "worktree", "add", "--force", str(path), "-b", branch, f"origin/{INTEGRATION}"])
    else:
        raise RuntimeError(f"branch {branch} does not exist on origin")
    if not path.is_dir():
        # Seen on 2026-11-09: `git worktree add` returned 0 and the directory was not there
        # (a stale registration from an earlier remove). Prune and try once more.
        sh(["git", "worktree", "prune"], check=False)
        if unpushed:
            add = sh(["git", "worktree", "add", "--force", str(path), branch], check=False)
        else:
            sh(["git", "branch", "-D", branch], check=False) if not remote else None
            add = sh(["git", "worktree", "add", "--force", str(path), "-B" if remote else "-b", branch,
                      f"origin/{branch}" if remote else f"origin/{INTEGRATION}"], check=False)
        if not path.is_dir():
            raise RuntimeError(f"worktree {path} missing after `git worktree add` (exit {add.returncode}): "
                               f"{(add.stdout + add.stderr).strip()[-500:]}")
    sh(["git", "branch", "--set-upstream-to", f"origin/{branch}", branch], cwd=path, check=False)
    trust(path)
    return path


def save_leftovers(path: Path, branch: str) -> None:
    """Before a worktree is removed, commit what an interrupted attempt left uncommitted on its
    branch, so the next attempt sees it instead of losing it. Only on the issue's own branch."""
    head = sh(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=path, check=False).stdout.strip()
    if head != branch or not sh(["git", "status", "--porcelain"], cwd=path, check=False).stdout.strip():
        return
    sh(["git", "add", "-A"], cwd=path, check=False)
    done = sh(["git", "commit", "-q", "--no-verify", "-m", "wip: left uncommitted by an interrupted attempt"],
              cwd=path, check=False)
    if done.returncode == 0:
        log(f"{branch}: saved uncommitted changes of the last attempt as a wip commit")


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


def verify_main(needs: list[str] | None = None, tick=None, ref: str = "") -> tuple[str, str, str]:
    """Run the suite on the integration branch: (`green` | `red` | `environment`, output, commit).
    `environment` is a machine that could not run it: nothing is known about the code then.
    `ref` checks out that commit instead of the branch head (the bisect of a batch of merges)."""
    cmd = CONFIG.get("verify_main") or ""
    if not cmd:
        return "green", "no build.verify_main configured — skipped", ""
    where = low_disk()
    if where:
        return "environment", where, ""
    path = WORKTREES / "build-main"
    sh(["git", "fetch", "origin"])
    if not path.exists():
        WORKTREES.mkdir(parents=True, exist_ok=True)
        sh(["git", "worktree", "add", "--detach", str(path), f"origin/{INTEGRATION}"])
    # The dispatcher's own scratch worktree: nothing in it is ever work, so a file a test run
    # rewrote there (bytecode, say) must not block the checkout of the next commit.
    sh(["git", "checkout", "--force", "--detach", ref or f"origin/{INTEGRATION}"], cwd=path)
    sha = sh(["git", "rev-parse", "HEAD"], cwd=path).stdout.strip()
    try:
        proc = run_group(cmd, shell=True, cwd=path, env=session_env(needs), timeout=CONFIG["reviewer_timeout_min"] * 60, tick=tick)
    except subprocess.TimeoutExpired:
        return "red", f"`{cmd}` timed out", sha
    output = (proc.stdout + proc.stderr)[-3000:]
    if proc.returncode == 0:
        return "green", output, sha
    return ("environment" if DISK_FULL.search(output) else "red"), output, sha


# --------------------------------------------------------------------------- task manager

TM_VERDICT = re.compile(r"^\s*VERDICT:\s*([A-Z_]+)\s*(.*)$", re.M)
TM_LINE = re.compile(r"^\s*#(\d+):\s*([A-Z_]+)\s*(.*)$", re.M)


COSTS_FILE = "costs.json"     # under .build: every session's running totals seen, across milestones


def cost_delta(session: str | None, total: float, resumed: bool = False) -> float:
    """What one call cost. `total_cost_usd` is a running total of the whole session, and a resumed
    session can run as two chains from different points; the call's cost is its total minus the
    highest total already seen in that session that is not above it."""
    if not total:
        return 0.0
    if not session:
        return round(total, 4)
    path = BUILD_DIR / COSTS_FILE
    try:
        seen = json.loads(path.read_text())
    except (OSError, ValueError):
        seen = {}
    totals = seen.setdefault(session, [])
    # A resumed session this file never saw (one from before ship-kit 1.42): its earlier spend is
    # unknown, so its first total is a starting point, not this call's cost.
    base = max((t for t in totals if t <= total), default=total if resumed and not totals else 0.0)
    totals.append(total)
    seen[session] = totals[-50:]
    try:
        ensure_build_dir()
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(seen))
        os.replace(tmp, path)       # a crash mid-write must not wipe the history
    except OSError:
        pass
    return round(total - base, 4)


def tokens_of(stdout: str) -> int:
    """All tokens from the CLI's JSON result (input, output, cache reads and writes); 0 when it says nothing."""
    try:
        usage = (json.loads(stdout.strip().splitlines()[-1]) or {}).get("usage") or {}
        return sum(int(usage.get(k) or 0) for k in ("input_tokens", "output_tokens",
                                                   "cache_read_input_tokens", "cache_creation_input_tokens"))
    except (ValueError, IndexError, TypeError, AttributeError):
        return 0


def cost_of(stdout: str) -> float:
    """What the CLI reports a session cost, from its JSON result; 0 when it says nothing."""
    try:
        data = json.loads(stdout.strip().splitlines()[-1])
        return float(data.get("total_cost_usd") or 0) if isinstance(data, dict) else 0.0
    except (ValueError, IndexError, TypeError):
        return 0.0


def prd_excerpt(text: str, issue: int, limit: int = 20_000) -> str:
    """The PRD for the council: the section that names `#<issue>` first (a heading, else the line
    and what follows it up to the next heading), then the rest from the top as the room allows, and a
    note saying how much was cut. No section names the issue: the PRD from the top."""
    lines = text.splitlines(keepends=True)
    hit = re.compile(rf"#{issue}(?!\d)")
    heads, fenced = [], False
    for i, ln in enumerate(lines):      # a `#` line inside a code fence is no heading
        if re.match(r"[ \t]*(```|~~~)", ln):
            fenced = not fenced
        elif not fenced and re.match(r"#{1,6}\s", ln):
            heads.append(i)
    start = next((i for i in heads if hit.search(lines[i])), None)
    if start is None:
        start = next((i for i, ln in enumerate(lines) if hit.search(ln)), None)
    if start is None:
        out = text[:limit]
    else:
        level = len(re.match(r"#*", lines[start]).group()) if start in heads else 7
        end = next((i for i in heads if i > start and len(re.match(r"#*", lines[i]).group()) <= level), len(lines))
        section = "".join(lines[start:end])[:limit]
        before, after = "".join(lines[:start]), "".join(lines[end:])
        rest = (before + after)[:max(0, limit - len(section))]
        out = f"[the section that names #{issue}]\n{section}\n[the rest of the PRD]\n{rest}"
        return out + _cut_note(len(text), len(section) + len(rest))
    return out + _cut_note(len(text), len(out))


def _cut_note(total: int, shown: int) -> str:
    return f"\n[… cut: {total - shown} more characters of the PRD]" if total > shown else ""


def done_boxes(body: str) -> list[str]:
    """The Done-when boxes: only from the Done-when section when the issue has one."""
    m = re.search(r"^[ \t]*(?:#{1,6}[ \t]*|\*\*)?done[ -]when\b.*$", body, re.I | re.M)
    if m:
        nxt = re.search(r"^#{1,6}\s", body[m.end():], re.M)
        body = body[m.end():m.end() + nxt.start()] if nxt else body[m.end():]
    return DONE_BOX.findall(body)


PRD_LINE = re.compile(r"^PRD:\s*`?([^`\s]+\.md)`?", re.M)


def prd_of(milestone: str) -> Path | None:
    """The PRD of a milestone: the `PRD:` line of the build contract page that lists it, else
    docs/prd/<milestone>.md, with spaces as hyphens (`kitdemo v2` -> kitdemo-v2.md, the `/build`
    convention), before and after a ` — ` subtitle, else the first word (`storage-board 3 — prices`
    -> storage-board.md). The first word alone would give `kitdemo v2` the v1 PRD."""
    if CONFIG.get("build_contract") and milestone != "polish":
        try:
            _, text, _ = read_build_contract(milestone)
        except Exception:  # noqa: BLE001 - a PRD is a help, never a reason to stop
            text = None
        m = PRD_LINE.search(text or "")
        if m:
            path = (ROOT / m.group(1)).resolve()
            # The page is free text: only a file inside the repository counts as its PRD.
            if path.is_file() and path.is_relative_to(ROOT.resolve()):
                return path
    head = milestone.split(" — ")[0].strip()
    names = [milestone, re.sub(r"\s+", "-", milestone.strip()), head, re.sub(r"\s+", "-", head)]
    names += [milestone.split()[0]] if milestone.split() else []
    for name in dict.fromkeys(n for n in names if n):
        path = PRD_DIR / f"{name}.md"
        if path.is_file():
            return path
    return None


class TaskManager:
    """One Claude session per build, resumed on every event, idle in between. It receives
    summaries, never raw transcripts, and acts through `gh` where a decision has side effects
    (answering a question, filing follow-ups, splitting an issue). The dispatcher reads its
    verdict from the first `VERDICT:` line and does the mechanical part."""

    def __init__(self, build: "Build"):
        self.build = build
        self.state = build.state

    @property
    def enabled(self) -> bool:
        return bool(CONFIG.get("task_manager", True))

    def _save(self) -> None:
        if getattr(self.build, "retro_only", False):
            self.state.save_own(("tm_session", "events"))
        else:
            self.state.save()

    def ask_watch(self, event: str, body: str, timeout_min: float | None = None) -> tuple[str, str, str]:
        """`signal` and `heartbeat`: nearly always WAIT. A small model looks first, in a one-off
        session; only what it does not answer with WAIT goes to the task manager's own session."""
        light = CONFIG.get("task_manager_light_model")
        if light:
            verdict, text, raw = self.ask(event, body, timeout_min, light=light)
            lines = TM_LINE.findall(raw or "")
            if verdict == "LIMIT" or (event == "signal" and verdict == "WAIT") \
                    or (event == "heartbeat" and verdict == "OK" and all(x[1] == "WAIT" for x in lines)):
                return verdict, text, raw
            log(f"task manager: the quick look on {event} said {verdict or 'nothing'}; asking the full session")
        return self.ask(event, body, timeout_min)

    def ask(self, event: str, body: str, timeout_min: float | None = None, light: str = "") -> tuple[str, str, str]:
        """Returns (verdict, text, full output). verdict is '' when the session failed. With
        `light`, a one-off session on that model: no resume, and its session is not kept."""
        prd = prd_of(self.state.milestone)
        if prd is None and self.state.milestone != "polish" and not self.build.prd_warned:
            self.build.prd_warned = True
            log(f"warning: no PRD found for `{self.state.milestone}` under docs/prd/; the task manager decides without one")
        header = (f"EVENT: {event}\nMILESTONE: {self.state.milestone}\nREPO: {REPO}\n"
                  f"PRD: {prd.relative_to(ROOT) if prd else '(none found under docs/prd/)'}\n\n")
        prompt = header + body
        if light:
            # No skill, no write rights: the quick look only reads the numbers and says WAIT or ESCALATE.
            prompt = (prompt + "\n\nYou are the quick first look at this event, for the build's task manager. Change "
                      "nothing and run nothing. If the numbers above look like normal work, answer WAIT (for a "
                      "heartbeat: one line `#N: WAIT` per worker, then VERDICT: OK); otherwise answer ESCALATE (for a "
                      "heartbeat: `#N: ESCALATE` for that worker, then VERDICT: OK). End with the VERDICT line.")
        elif not self.state.tm_session:
            carry = f"Carried from the milestone before (a summary; you start fresh here):\n{self.state.tm_carry}\n\n" \
                if self.state.tm_carry else ""
            # No argument after the skill's name: Claude Code would hand the whole message to it as
            # the argument. The skill takes the milestone from the MILESTONE line.
            prompt = "/task-manager\n\n" + carry + prompt
        cmd = (["claude", "-p", prompt, "--model", light, "--max-turns", "2", "--output-format", "json",
                "--disallowedTools", "Bash", "Edit", "Write", "NotebookEdit", "WebFetch"] if light else
               ["claude", "-p", prompt, "--model", CONFIG["task_manager_model"], "--dangerously-skip-permissions",
                "--max-turns", str(CONFIG["task_manager_turns"]), "--output-format", "json"])
        if self.state.tm_session and not light:
            cmd += ["--resume", self.state.tm_session]
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        stamp = dt.datetime.now().strftime("%H%M%S")
        logf = LOG_DIR / f"task-manager.{stamp}.{event}.log"
        logf.write_text(f"$ {' '.join(shlex.quote(a) for a in cmd)}\n\n")
        # One budget for both tries: a second try after a failed resume gets what is left of it.
        deadline = time.time() + (timeout_min or CONFIG["task_manager_timeout_min"]) * 60
        for attempt in (1, 2):
            try:
                proc = run_group(cmd, cwd=ROOT, timeout=max(1.0, deadline - time.time()), env=session_env(), tick=self.build.watchdog)
            except subprocess.TimeoutExpired:
                with open(logf, "a") as fh:
                    fh.write("(timed out)\n")
                log(f"task manager timed out on {event}")
                return "", "", ""
            with open(logf, "a") as fh:
                fh.write(proc.stdout + proc.stderr)
            result, session = self._parse(proc.stdout)
            if result is None and attempt == 1 and "--resume" in cmd:
                # The stored session is gone (compaction, cleanup, another machine): start
                # a new one with the skill loaded; the build's history is on GitHub anyway.
                log("task manager session could not be resumed; starting a new one")
                cmd = cmd[: cmd.index("--resume")]
                cmd[2] = "/task-manager\n\n" + (
                    f"Carried from the milestone before:\n{self.state.tm_carry}\n\n" if self.state.tm_carry else "") + header + body
                self.state.tm_session = None
                continue
            break
        raw = (result or "") + "\n" + proc.stdout + proc.stderr
        if USAGE_LIMIT.search(raw) and not TM_VERDICT.search(result or ""):
            m = RESET_AT.search(raw)
            log(f"task manager hit the usage limit on {event}")
            return "LIMIT", (m.group(1).strip() if m else "unknown"), raw
        if result is None:
            log(f"task manager gave no result on {event} (exit {proc.returncode})")
            return "", "", proc.stdout + proc.stderr
        if session and not light:
            self.state.tm_session = session
            self._save()
        m = TM_VERDICT.search(result)
        verdict = m.group(1) if m else ""
        text = (m.group(2).strip() + "\n" + result[m.end():].strip()).strip() if m else result.strip()
        if not light:   # a quick look is not a decision: not in the digest, the carry or the retro's counts
            self.state.events.append(f"{dt.datetime.now():%H:%M} {event}: {verdict or 'no verdict'} — "
                                     + (text.splitlines()[0][:140] if text else ""))
            self._save()
        log(f"task manager on {event}: {verdict or 'no verdict'}")
        # A quick look is a one-off session of its own: never charged to the kept session.
        # Its whole total is its cost, so it adds nothing to .build/costs.json.
        sid = session if light else (session or self.state.tm_session)
        record(self.state.milestone, "tm", event=event, verdict=verdict, session=sid,
               cost=cost_delta(None if light else sid, cost_of(proc.stdout), resumed="--resume" in cmd),
               tokens=tokens_of(proc.stdout), **({"light": True} if light else {}))
        return verdict, text, result

    @staticmethod
    def _parse(stdout: str) -> tuple[str | None, str | None]:
        text = stdout.strip()
        if not text:
            return None, None
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            # Several JSON objects, or prose: take the last object that parses.
            data = None
            for line in reversed(text.splitlines()):
                try:
                    data = json.loads(line)
                    break
                except json.JSONDecodeError:
                    continue
            if data is None:
                return None, None
        if isinstance(data, list):
            data = next((d for d in reversed(data) if isinstance(d, dict) and d.get("type") == "result"), None) or {}
        if not isinstance(data, dict):
            return None, None
        if data.get("is_error") and not data.get("result"):
            return None, data.get("session_id")
        return str(data.get("result") or ""), data.get("session_id")


# --------------------------------------------------------------------------- the loop

SLOTS_DIR = Path.home() / ".cache" / "claude-build" / "slots"


def slot_file() -> Path:
    # Keyed by the checkout's full path: two checkouts with the same folder name stay apart.
    import hashlib
    return SLOTS_DIR / f"{ROOT.name}-{hashlib.sha1(str(ROOT.resolve()).encode()).hexdigest()[:8]}.json"


def publish_sessions(n: int) -> None:
    """Tell the other dispatchers on this machine how many sessions this repository runs. The
    file carries this process's pid: it counts for as long as the dispatcher lives, however long
    one pass takes (a verify_main or a task-manager call can block for many minutes)."""
    try:
        SLOTS_DIR.mkdir(parents=True, exist_ok=True)
        tmp = slot_file().with_suffix(".tmp")
        tmp.write_text(json.dumps({"pid": os.getpid(), "n": n, "t": time.time()}))
        tmp.replace(slot_file())
    except OSError:
        pass


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def host_sessions_elsewhere() -> int:
    """Live sessions of the other dispatchers on this machine. A file whose dispatcher process
    is gone counts nothing."""
    total = 0
    try:
        files = list(SLOTS_DIR.glob("*.json"))
    except OSError:
        return 0
    for f in files:
        if f == slot_file():
            continue
        try:
            d = json.loads(f.read_text())
            if d.get("pid") and pid_alive(int(d["pid"])) and int(d["pid"]) != os.getpid():
                total += int(d["n"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return total


REVIEW_DURING_CHECKS = (
    "The PR's checks may still be running: the dispatcher starts the review at once and merges only "
    "on green. Look at them once with `gh pr checks` (no --watch): a red check is a send-back with "
    "the job name; pending ones are the dispatcher's to wait for. Run the affected tests yourself.")


class Build:
    host_note = 0.0
    prd_warned = False
    verify_retry_at = 0.0

    def __init__(self, milestone: str, once: bool = False, roadmap: list[str] | None = None, retro_only: bool = False):
        trust(ROOT)
        self.retro_only = retro_only              # the retro of an ended build: no heartbeat, owns no state
        self.milestone = milestone
        self.roadmap = roadmap or [milestone]
        self.closed_elsewhere: set[int] = set()   # blockers in other milestones known to be closed
        self.unreadable_blockers: dict[int, float] = {}  # `Blocked by` number -> when GitHub last could not show it
        self.once = once
        self.state = State.load(milestone)
        self.runs: list[Run] = []
        self.approved: dict[int, dict] = {}       # issue -> the approved head waiting for its merge
        self.batch_ok: set[int] = set()           # approved PRs that merge as one batch with one check of the branch
        self.just_merged: dict[int, float] = {}   # issue -> when: GitHub closes it a moment after the merge
        self.councils: dict[int, dict] = {}       # PR -> the council call running for it
        self.contract_checked = 0.0               # when the build contract was last read
        self.contract_text: str | None = self.state.contract_confirmed   # the last confirmed page, for its limits
        self.polish_never: list[str] = []         # polish: every confirmed page's Never touches
        self.polish_read = False                  # polish: the pages were read at least once
        self.polish_page_never: dict[str, list] = {}  # polish: each page's never touches, as last read
        self.polish_blind: list[str] = []         # polish: unusable pages whose limits were never read
        self.polish_kept_logged: set[str] = set() # polish: pages whose fallback was logged already
        self.polish_wait_since = 0.0              # polish: since when a merge waits for that read
        self.contract_fetch_failed = False        # the last read of the pages could not fetch first
        self.flag_tries: dict[int, int] = {}      # PR -> failed tries to flag a merge without a council verdict
        self.review_queue: dict[int, tuple] = {}  # issue -> (PR, extra): ready, waiting for a reviewer slot
        self.tracking = tracking_issue(milestone)
        self.tm = TaskManager(self)
        self.checks_wait: dict[int, dict] = {}   # issue -> {pr, head, since}: ready, its checks still running
        self.busy_branches: dict[int, list] = {}  # issue -> [first seen, told]: its branch is checked out elsewhere
        self.pending_extra: dict[int, str] = {}   # issue -> guidance for a worker that waited for its branch
        self.rules_checked = 0.0                # when the open standing-rules PR was last looked at
        self.last_pass = time.time()            # when the loop last completed a pass (health: stuck)
        self.beat_written = 0.0

    # ---- queue

    def blockers_closed(self, issue: Issue, closed_here: set[int], here: set[int]) -> bool:
        """`Blocked by` may name an issue of an earlier milestone of the roadmap."""
        for b in issue.blockers:
            if b in closed_here or b in self.closed_elsewhere:
                continue
            if b in here or time.time() - self.unreadable_blockers.get(b, 0) < 600:
                return False
            try:
                row = gh_json("issue", "view", str(b), "--json", "state")
            except (subprocess.CalledProcessError, ValueError) as e:
                # Logged once, read again after ten minutes (a 502 passes; a missing issue stays open).
                if b not in self.unreadable_blockers:
                    log(f"#{issue.number}: `Blocked by: #{b}` could not be read, counted as open: {str(e)[:120]}")
                self.unreadable_blockers[b] = time.time()
                return False
            if isinstance(row, dict) and row.get("state", "").upper() == "CLOSED":
                self.closed_elsewhere.add(b)
                continue
            return False
        return True

    def held(self) -> set[int]:
        """Issues something is working on or waiting to finish: not to be started again."""
        return {r.issue for r in self.runs} | set(self.approved) | set(self.review_queue) | set(self.checks_wait)

    def dispatchable(self, issues: list[Issue]) -> list[Issue]:
        running = self.held()
        # An issue whose reviewer is still live is not done yet, even when GitHub already shows it
        # closed: the dispatcher has not checked the integration branch after that merge, and a
        # dependent started now would build on a main that may be red.
        closed = {i.number for i in issues if i.state == "CLOSED" and i.number not in running}
        here = {i.number for i in issues}
        mode = CONFIG["area_exclusive"]
        by_number = {i.number: i for i in issues}
        busy: list[Issue] = [by_number[n] for n in running if n in by_number]
        # A wait for a branch ends when its issue is no longer open and ready (closed, parked, relabelled).
        waiting_ok = {i.number for i in issues if i.state == "OPEN" and "ready" in i.labels and str(i.number) not in self.state.parked}
        waiting_ok |= set(self.review_queue)    # a reviewer waiting for its branch keeps its wait (and its notice)
        self.busy_branches = {n: v for n, v in self.busy_branches.items() if n in waiting_ok}
        out = []
        for i in sorted(issues, key=lambda i: i.number):
            if i.state != "OPEN" or i.number in running:
                continue
            if "ready" not in i.labels or i.labels & {"blocked", "in-review", "needs-plan"}:
                continue
            if str(i.number) in self.state.parked:
                continue
            if not self.blockers_closed(i, closed, here):
                continue
            holder = foreign_holder(f"issue-{i.number}", WORKTREES / f"issue-{i.number}")
            if holder:
                # Waiting for another session to let go of its branch: no slot, no collision.
                self.branch_in_use(i.number, f"branch issue-{i.number} is checked out in {holder}")
                continue
            self.busy_branches.pop(i.number, None)
            if any(collides(i, other, mode) for other in busy):
                continue
            lacking = missing_needs(needs_of(i))
            if lacking:
                kinds = sorted({x.partition(':')[0] for x in lacking})
                self.park(i.number, f"environment: missing {' and '.join('secret' if k == 'secret' else 'env' for k in kinds)} "
                                    f"— needs from the owner before a worker can start: {', '.join(lacking)}. "
                                    "env: goes into this machine's environment or the repository's .env (gitignored); "
                                    "secret: is a GitHub Actions secret (`gh secret set NAME`). No attempt was used.")
                continue
            if CONFIG.get("contract") and not contract_exempt(i, self.milestone):
                defect = contract_defect(i)
                if defect:
                    self.park(i.number, f"This issue has no usable contract: {defect}. Add one (see `/build`, section 3) "
                                        "or the label `no-contract`. No attempt was used.")
                    continue
            # The planned files against the build contract page, before a worker spends a session on a PR
            # that could never merge: the contract block's files, or else the issue's `Files:` line.
            beyond = self.beyond_build_contract(i)
            if beyond:
                self.park(i.number, f"It plans files the build contract does not allow: {', '.join(beyond[:8])}. "
                                    "Narrow the issue, or the owner changes the build contract and confirms it again. "
                                    "No attempt was used.")
                continue
            out.append(i)
            busy.append(i)
        return out

    def needs_agreement(self, issue: Issue) -> bool:
        return (bool(CONFIG.get("contract")) and bool(CONFIG.get("agree_before_code"))
                and not contract_exempt(issue, self.milestone) and str(issue.number) not in self.state.agreed)

    def spawn_agreement(self, issue: Issue) -> None:
        """One short session, no code to read: is every check of the contract a real proof of its
        box? It agrees or amends once; the worker starts after it either way."""
        record(self.milestone, "agree_start", issue.number)
        self.runs.append(start_run("agree", issue.number, f"/agree {issue.number}", CONFIG["reviewer_model"], ROOT, 1))
        publish_sessions(len(self.runs))

    def finish_agreement(self, run: Run, code: int) -> None:
        answers = [c for c in issue_comments(run.issue) if c.lstrip().startswith("**Contract agreed.**")]
        agreed = bool(answers)
        issue = self.issue_of(run.issue)
        amended = CONTRACT.search(answers[-1]) if answers else None
        if amended and issue:
            # The issue body is what everyone reads: the amendment has to land there.
            # Only the checks are the evaluator's to change; files and the rest stay as planned.
            try:
                merged = {**(contract_of(issue) or {}), "checks": json.loads(amended.group(1))["checks"]}
                block = "```contract\n" + json.dumps(merged) + "\n```"
            except (ValueError, KeyError, TypeError):
                block = "```contract\nnot usable\n```"
            new = Issue(issue.number, issue.title, issue.labels, CONTRACT.sub(lambda _: block, issue.body, count=1), issue.state)
            if contract_defect(new):
                log(f"#{run.issue}: the amended contract is unusable ({contract_defect(new)}); keeping the written one")
            else:
                ensure_build_dir()
                path = BUILD_DIR / f"issue-body-{run.issue}.md"
                path.write_text(new.body)
                gh("issue", "edit", str(run.issue), "--body-file", str(path))
                path.unlink(missing_ok=True)
        self.state.agreed[str(run.issue)] = agreed
        self.state.save()
        log(f"#{run.issue}: contract {'agreed' if agreed else 'not agreed in time; the worker starts on the written one'}")
        record(self.milestone, "agreed" if agreed else "agreement_skipped", run.issue)

    def contract_applies(self) -> bool:
        """Does this milestone need a confirmed build contract? A milestone already under way
        before the rule (or before the option was turned on) does not; decided once, while the
        option is on."""
        if not build_contract_required(self.milestone):
            return False
        if self.state.contract_required is None:
            self.state.contract_required = not (self.state.merged or self.state.attempts or self.state.parked
                                                or self.state.agreed)
            self.state.save()
        return bool(self.state.contract_required)

    def refresh_polish_limits(self) -> None:
        """Polish has no page of its own, but its follow-ups come from builds the owner confirmed:
        what any confirmed page says it never touches stays off limits."""
        if self.milestone != "polish" or not CONFIG.get("build_contract"):
            return
        if self.contract_checked and time.time() - self.contract_checked < CONFIG.get("contract_read_seconds", 300):
            return
        self.contract_checked = time.time()
        sh(["git", "fetch", "origin", INTEGRATION], check=False)
        pages = contract_pages()
        if pages is None:
            log("could not list the build contracts; polish keeps the last never touches")
            if not self.polish_read:
                self.contract_checked = 0.0     # nothing read yet: try again on the next pass
            return
        never: list[str] = []
        blind = []
        for rel in pages:
            text, unreadable = read_page(rel)
            if text is None and unreadable == "git could not show it":
                log(f"could not read {shown_name(rel)}; polish keeps the last never touches")
                if not self.polish_read:
                    self.contract_checked = 0.0
                return
            # Confirmed or not, changed or not: a path a page forbids stays forbidden to polish.
            # A page that no longer reads keeps the list it last had; one never read holds merges.
            if text is None or page_defect(text):
                if rel in self.polish_page_never:
                    if rel not in self.polish_kept_logged:
                        log(f"{shown_name(rel)} is not usable; polish keeps its last never touches")
                        self.polish_kept_logged.add(rel)
                    never += self.polish_page_never[rel]
                else:
                    blind.append(shown_name(rel))
                continue
            self.polish_kept_logged.discard(rel)
            self.polish_page_never[rel] = contract_section(text, "Never touches")
            never += self.polish_page_never[rel]
        self.polish_never = sorted(set(never))
        self.polish_blind = blind
        self.polish_read = True
        if not blind:
            self.polish_wait_since = 0.0        # every page reads: a later wait starts its own hour

    def build_contract_ok(self) -> bool:
        """True when new work may start: the owner confirmed this build's contract with `go` and
        it has not changed since. Otherwise nothing new starts, work in flight finishes, and the
        owner is told once per reason. Read at most every `build.contract_read_seconds` (300),
        and afresh right before every merge."""
        self.refresh_polish_limits()
        if not self.contract_applies():
            return True
        if time.time() - self.contract_checked < CONFIG.get("contract_read_seconds", 300) and self.contract_checked:
            return self.state.contract_hold is None
        self.contract_checked = time.time()
        fetched = sh(["git", "fetch", "origin", INTEGRATION], check=False)
        self.contract_fetch_failed = fetched.returncode != 0
        if fetched.returncode != 0:
            log(f"could not fetch {INTEGRATION} to read the build contract; judging the last fetched copy: "
                f"{(fetched.stderr or '').strip()[-200:]}")
        problem = build_contract_problem(self.milestone)
        if not problem:
            text = read_build_contract(self.milestone)[1]
            if text != self.state.contract_confirmed:
                self.state.contract_confirmed = text
                self.state.save()
        # While held, PRs still finishing are checked against the last page the owner confirmed.
        self.contract_text = self.state.contract_confirmed
        if problem and problem != self.state.contract_hold:
            self.state.contract_hold = problem
            self.state.save()
            log(f"no new work: {problem}")
            push(f"{REPO}: build waits for your go", f"`{self.milestone}`: {problem}")
            try:
                comment(self.tracking, f"⏸ **No new work starts:** {problem}\n\nWork already running finishes.")
            except Exception as e:  # noqa: BLE001 — the push went out; the build waits either way
                log(f"could not comment on the tracking issue: {e}")
        elif not problem and self.state.contract_hold:
            self.state.contract_hold = None
            self.state.save()
            log("build contract confirmed; new work starts again")
            try:
                comment(self.tracking, "▶ The build contract is confirmed; new work starts again.")
            except Exception as e:  # noqa: BLE001
                log(f"could not comment on the tracking issue: {e}")
        return problem is None

    def unlocked(self, issue: Issue | None) -> list[str]:
        """Files an issue may change although the kit protects them: named one by one in its own
        contract's `protected`, for a planned issue under `build.contract` only, and listed by that
        exact name in the page's `May change`. Never a glob, never a path the owner added."""
        if (not issue or not CONFIG.get("contract") or contract_exempt(issue, self.milestone) or not self.contract_text
                or not self.contract_applies()):
            return []
        may = contract_section(self.contract_text, "May change")
        kit = CONFIG.get("contract_protected") or []
        return [str(f) for f in (contract_of(issue) or {}).get("protected") or []
                if str(f) in may and path_allowed(str(f), kit) and not any(ch in str(f) for ch in "*?[")]

    def forbidden(self, name: str, unlocked: list[str]) -> bool:
        if path_allowed(name, [CONTRACT_PAGES]):
            return True
        never = contract_section(self.contract_text or "", "Never touches")
        if not limit_match(name, never):
            return False
        kit = CONFIG.get("contract_protected") or []
        # Unlocked only when every glob that forbids it is one of the kit's, not the owner's.
        return not (name in unlocked and all(g in kit for g in never if limit_match(name, [g])))

    def outside_build_contract(self, names: list[str], issue: Issue | None = None) -> list[str]:
        """Paths a build PR may not change: a build contract page, in every milestone; and with a
        confirmed page, anything it forbids or does not list under `may change`."""
        unlocked = self.unlocked(issue)
        out = [n for n in names if n == TOO_MANY_FILES or path_allowed(n, [CONTRACT_PAGES]) or n == RULES_FILE]
        out += [n for n in names if n not in out and limit_match(n, self.polish_never)]
        if self.contract_text and self.contract_applies():
            may = contract_section(self.contract_text, "May change")
            out += [n for n in names if n not in out and (self.forbidden(n, unlocked) or not limit_match(n, may))]
        return out

    def beyond_build_contract(self, issue: Issue) -> list[str]:
        """An issue's planned files the build contract does not allow, caught before any work
        instead of after a whole worker session: the contract block's `files`, or else its `Files:`
        line (not for a P0, whose body holds raw output). A folder counts when what is inside it
        does. In polish, only the pages' `never touches` applies, as at the merge."""
        files = [str(f) for f in (contract_of(issue) or {}).get("files") or []]
        if not files and "P0" not in issue.labels:
            files = sorted(planned_files(issue))
        if self.milestone == "polish" and CONFIG.get("build_contract"):
            self.refresh_polish_limits()
            return [f for f in files if limit_match(f.rstrip("/"), self.polish_never)
                    or limit_match(f.rstrip("/") + "/x", self.polish_never)]
        if not self.contract_text or not self.contract_applies():
            return []
        may = contract_section(self.contract_text, "May change")
        unlocked = self.unlocked(issue)
        return [f for f in files
                if self.forbidden(f.rstrip("/"), unlocked)
                or not (limit_match(f.rstrip("/"), may) or limit_match(f.rstrip("/") + "/x", may))]

    def page_gate(self, issue: int, number: int, at_merge: bool = False) -> bool | None:
        """The build contract's limits on a PR's files, renames by both names. True to go on."""
        self.refresh_polish_limits()
        if self.milestone == "polish" and CONFIG.get("build_contract") and (not self.polish_read or self.polish_blind):
            # Not read yet (a failed git call): never merge unchecked, never park for a hiccup.
            # Before the review it goes on; at the merge it waits, for an hour at most.
            if not at_merge:
                return True
            self.polish_wait_since = self.polish_wait_since or time.time()
            if time.time() - self.polish_wait_since < 3600:
                return None
            self.park(issue, f"PR #{number}: the build contracts could not be read for an hour"
                             + (f" ({', '.join(self.polish_blind)} is not usable)" if self.polish_blind else "")
                             + ", so polish cannot be held to their `never touches`. Fix that, then unpark.")
            return False
        if self.contract_applies() and not self.contract_text:
            # Nothing was ever confirmed for this milestone: an approved PR (a lost state file, a
            # PR opened outside the dispatcher) has no limits to be measured against.
            self.park(issue, f"PR #{number} belongs to a milestone whose build contract the owner has not confirmed. "
                             "Confirm the build contract, then unpark.")
            return False
        names = pr_files(number, renames=True)
        if TOO_MANY_FILES in names:
            self.park(issue, f"PR #{number} changes more than 3000 files. GitHub does not list them all, so the dispatcher "
                             "cannot check what it changes. Split it, then unpark.")
            return False
        outside = self.outside_build_contract(names, self.issue_of(issue))
        if not outside:
            return True
        record(self.milestone, "build_contract_files", issue, pr=number)
        if RULES_FILE in outside:
            self.park(issue, f"PR #{number} changes {RULES_FILE}, the owner's standing rules. No build PR may: "
                             "drop that file from the PR, then unpark. The owner edits the rules by hand.")
            return False
        self.park(issue, f"PR #{number} touches files the build contract does not allow: {', '.join(outside[:8])}. "
                         "Only the owner can change the build contract (edit it, confirm it again); then unpark.")
        return False

    def record_answer(self, issue: int) -> None:
        """After the task manager's ANSWER to a worker's question: the files its answer allows, from
        the first `[answer]` posted after the newest `[question]`, and only from its `Allowed files:`
        line (exact paths, comma-separated). A file merely mentioned, or an answer from before the
        question, allows nothing."""
        try:
            said = [c.get("body") or "" for c in (gh_json("issue", "view", str(issue), "--json", "comments") or {}).get("comments", [])]
        except Exception:  # noqa: BLE001 - without it a later widening parks, as before
            return
        asked = max((k for k, c in enumerate(said) if c.lstrip().startswith("[question]")), default=-1)
        if asked < 0:
            return
        answer = next((c for c in said[asked + 1:] if c.lstrip().startswith("[answer]")), "")
        allowed: list[str] = []
        for line in answer.splitlines():
            m = re.match(r"\s*\**allowed files:\**\s*(.+)$", line, re.I)
            if m:
                allowed += [f.strip().strip("`'\"").strip() for f in m.group(1).split(",")]
        allowed = [f for f in allowed if f and " " not in f]
        if allowed:
            key = str(issue)
            self.state.answers[key] = sorted(set(self.state.answers.get(key, [])) | set(allowed))
            self.state.save()

    def widen_by_answer(self, issue: int, pr: int, outside: list[str]) -> list[str]:
        """Files outside the issue's contract that the task manager allowed by exact path, in its
        answer to the worker's question, count as part of it (#212). Only where a confirmed build
        contract page applies, which page_gate has already held the PR to; a protected file never
        gets here. Returns the files still outside."""
        if not (self.contract_applies() and self.contract_text):
            return outside
        allowed = set(self.state.answers.get(str(issue)) or [])
        approved = [n for n in outside if n in allowed]
        if approved:
            key = f"widened-{issue}-{','.join(sorted(approved))}"
            if not self.state.attempts.get(key):
                self.state.attempts[key] = 1
                self.state.save()
                record(self.milestone, "contract_widened", issue, pr=pr, files=approved)
                comment(issue, f"Contract widened by the task manager's answer: {', '.join(approved)} "
                               "(inside the confirmed build contract).")
        return [n for n in outside if n not in approved]

    def contract_gate(self, issue: Issue, pr: dict) -> bool:
        """What the dispatcher can check before a reviewer costs anything. True to go on."""
        if not self.page_gate(issue.number, pr["number"]):
            return False
        if not CONFIG.get("contract") or contract_exempt(issue, self.milestone):
            return True
        c = contract_of(issue) or {}
        number = pr["number"]
        names = pr_files(number)
        own = list(c.get("files") or issue.files)
        if own:
            own += CONFIG.get("contract_generated") or []
        protected = [n for n in names if path_allowed(n, CONFIG.get("contract_protected") or [])
                     and not path_allowed(n, c.get("protected") or [])]
        outside = [n for n in names if own and not path_allowed(n, own) and n not in protected]
        if outside and not protected:
            outside = self.widen_by_answer(issue.number, number, outside)
        if protected or outside:
            what = (f"protected: {', '.join(protected[:8])}. " if protected else "") + \
                   (f"outside its Files: {', '.join(outside[:8])}." if outside else "")
            record(self.milestone, "contract_files", issue.number, pr=number)
            self.park(issue.number, f"PR #{number} touches files its contract does not allow. {what} "
                                    "Widen the contract if that was meant, then unpark.")
            return False
        view = gh_json("pr", "view", str(number), "--json", "body,labels")
        body = view.get("body") or ""
        missing = []
        if not re.search(rf"\b(close[sd]?|fix(e[sd])?|resolve[sd]?)\s+#{issue.number}\b", body, re.I):
            missing.append(f"`Closes #{issue.number}` in the PR body")
        labels = {l.get("name") for l in view.get("labels") or []}
        section = re.search(r"^#+\s*changelog(\s+line)?\s*$(.*?)(?=^#|\Z)", body, re.I | re.M | re.S)
        line = re.sub(r"<!--.*?-->", "", section.group(2), flags=re.S).strip() if section else ""
        if not line:
            # A label instead of a heading (`**Changelog:** Add X`, `Changelog: Add X`) carries the line too.
            label = CHANGELOG_LABEL.search(re.sub(r"<!--.*?-->", "", body, flags=re.S))
            line = label.group(1).strip() if label else ""
        if "no-changelog" not in labels and not line:
            missing.append("a changelog line, or the label `no-changelog`")
        if missing:
            self.send_back(issue.number, pr, "PR metadata: add " + " and ".join(missing) + ".", check="metadata")
            return False
        commands = [k for k in c.get("checks") or [] if k.get("kind") == "command"]
        if not commands:
            return True
        # On the pushed commit, in a clean checkout: the worker's folder can hold anything.
        name = f"check-{issue.number}"
        drop_worktree(name)
        sh(["git", "fetch", "origin"])
        WORKTREES.mkdir(parents=True, exist_ok=True)
        sh(["git", "worktree", "add", "--force", "--detach", str(WORKTREES / name), pr["headRefOid"]])
        try:
            for check in commands:
                try:
                    proc = run_group(check["value"], shell=True, cwd=WORKTREES / name, env=session_env(needs_of(issue)),
                                     timeout=CONFIG.get("check_timeout_min", 15) * 60, tick=self.watchdog)
                    failed, output = proc.returncode != 0, (proc.stdout + proc.stderr)[-1200:]
                except subprocess.TimeoutExpired:
                    failed, output = True, "timed out"
                if failed:
                    self.send_back(issue.number, pr, f"The agreed check for \"{check.get('box', '?')}\" failed: `{check['value']}`\n\n```\n{output}\n```",
                                   check="command")
                    return False
        finally:
            drop_worktree(name)
        return True

    def reconcile(self, issues: list[Issue]) -> None:
        """Flow labels left behind by a run that no longer exists (restart, pause, crash):
        `in-review` with a ready PR gets a reviewer; everything else goes back to `ready` and
        is dispatched like any other issue. An approval on the current head survives a restart:
        it goes on to the merge without another review."""
        running = self.held()
        for i in issues:
            if i.state == "CLOSED" and "in-review" in i.labels and i.number not in running | set(self.state.merged):
                # Merged while no dispatcher ran (a restart right after the merge): its check of
                # the integration branch never happened.
                pr = pr_for(f"issue-{i.number}")
                if pr and pr["state"].upper() == "MERGED":
                    log(f"#{i.number}: PR #{pr['number']} merged while no dispatcher was watching")
                    self.after_merge(i.number, pr["number"])
                    if self.state.stopped or self.state.paused_until:
                        return
                continue
            if i.state != "OPEN" or i.number in running:
                continue
            n = str(i.number)
            if n in self.state.parked:
                if "ready" in i.labels and "blocked" not in i.labels:
                    # The owner unparked it (removed `blocked`, added `ready`). Forget the
                    # park and give it fresh attempts; a park is a verdict on the old state.
                    log(f"#{i.number}: unparked by the owner; back in the queue")
                    record(self.milestone, "unparked", i.number)
                    del self.state.parked[n]
                    self.state.board_updated = 0.0     # the board and the status record show it at once
                    for d in (self.state.attempts, self.state.review_rounds, self.state.asked,
                              self.state.tm_actions, self.state.findings, self.state.answers):
                        d.pop(n, None)
                    self.state.attempts.pop(f"head-moved-{n}", None)
                    self.state.attempts.pop(f"council-block-{n}", None)
                    self.state.attempts.pop(f"red-ci-{n}", None)
                    self.state.attempts.pop(f"conflict-{n}", None)
                    self.state.asked.pop(f"secret-{n}", None)
                    self.state.save()
                    try:
                        self.learn_rules(i)
                    except Exception as e:  # noqa: BLE001 — a rule never keeps the issue from resuming
                        log(f"#{i.number}: could not record standing rules: {str(e)[:200]}")
                else:
                    continue
            if "in-review" in i.labels:
                pr = pr_for(f"issue-{i.number}")
                if pr and pr["state"].upper() == "MERGED" and i.number not in self.state.merged:
                    log(f"#{i.number}: PR #{pr['number']} merged while no dispatcher was watching")
                    self.after_merge(i.number, pr["number"])
                    if self.state.stopped or self.state.paused_until:
                        return
                    continue
                if pr and pr["state"].upper() == "OPEN" and not pr["isDraft"]:
                    self.start_council(i.number, pr["number"])   # a restart ended any call in flight
                    if pr.get("verdict") == "approve":
                        log(f"#{i.number}: PR #{pr['number']} is approved on its head; on to the merge")
                        self.await_merge(i.number, pr)
                        continue
                    log(f"#{i.number}: orphaned in-review; a reviewer starts once its checks finish")
                    self.await_checks(i.number, pr)
                    continue
                set_flow_label(i.number, "ready")
                i.labels = (i.labels - set(FLOW_LABELS)) | {"ready"}
            elif "in-progress" in i.labels:
                log(f"#{i.number}: orphaned in-progress; back to ready")
                set_flow_label(i.number, "ready")
                i.labels = (i.labels - set(FLOW_LABELS)) | {"ready"}

    def worker_slots(self) -> int:
        free = CONFIG["workers"] - sum(1 for r in self.runs if r.kind in ("worker", "agree"))
        cap = CONFIG.get("host_sessions", 0)
        if cap:
            # One usage budget for every build on this machine: sessions of other repositories
            # count too. Reviewers are never held back (they finish work in flight); new workers wait.
            busy = host_sessions_elsewhere() + len(self.runs) + len(self.review_queue)
            if free > 0 and busy >= cap and time.time() - self.host_note > 300:
                self.host_note = time.time()
                log(f"host busy: {busy} build sessions on this machine (cap {cap}); new workers wait")
            free = min(free, cap - busy)
        return free

    def current_issues(self) -> list[Issue]:
        """The milestone's issues, with one merged a moment ago read as closed even if GitHub has
        not closed it yet: the merge and the closing are not one step there."""
        issues = milestone_issues(self.milestone)
        now = time.time()
        for i in issues:
            if now - self.just_merged.get(i.number, 0) < 120:
                i.state = "CLOSED"
        return issues

    def milestone_needs(self) -> list[str]:
        """Every `Needs:` of the milestone: what the suite and the running app may read."""
        return sorted({n for i in milestone_issues(self.milestone) for n in needs_of(i)})

    def issue_of(self, number: int) -> Issue | None:
        return next((i for i in milestone_issues(self.milestone) if i.number == number), None)

    # ---- actions

    def worker_ceiling(self, issue: Issue) -> float:
        c = contract_of(issue) if issue.body else None
        return float((c or {}).get("budget_min") or CONFIG.get("worker_max_min") or 0)

    def spawn_worker(self, issue: Issue, extra: str = "") -> None:
        n = str(issue.number)
        attempt = self.state.attempts.get(n, 0) + 1
        self.state.attempts[n] = attempt
        self.state.save()
        try:
            cwd = worktree(f"issue-{issue.number}", f"issue-{issue.number}", create_branch=True)
            prompt = f"/issue {issue.number} --orchestrated"
            if not extra:
                pr = pr_for(f"issue-{issue.number}")
                if pr and pr["state"].upper() == "OPEN":
                    extra = (f"PR #{pr['number']} already exists for this issue"
                             + (" and it was sent back" if pr.get("verdict") == "send_back" else "")
                             + f". Read its reviews (`gh api repos/{REPO}/pulls/{pr['number']}/reviews`) and comments, "
                               "address every finding, push, and make sure the PR is marked ready. Do not open a second PR.")
            if extra:
                prompt += f"\n\n{extra}"
            rules = rules_prompt()
            if rules:
                prompt += f"\n\n{rules}"
            full = issue if issue.body else (self.issue_of(issue.number) or issue)
            route = secret_route(issue.number, [x.partition(":")[2] for x in needs_of(full) if x.startswith("secret:")])
            if route:
                prompt += f"\n\n{route}"
            set_flow_label(issue.number, "in-progress")
            record(self.milestone, "worker_start", issue.number, attempt=attempt)
            # A send-back passes a bare Issue without its body, and the body holds the Needs line.
            self.runs.append(start_run("worker", issue.number, prompt, CONFIG["worker_model"], cwd, attempt, needs=needs_of(full)))
            self.runs[-1].ceiling_min = self.worker_ceiling(full)
            # After a send-back the PR stays ready: only a PR this session made ready says it delivered.
            self.runs[-1].ready_at_start = pr_ready(issue.number)
            publish_sessions(len(self.runs))
        except Exception:
            self.state.attempts[n] = attempt - 1    # no worker ran, so no attempt was used
            self.state.save()
            if sys.exc_info()[0] is BranchBusy:
                # Another session holds the branch: back to the queue, guidance kept for later.
                set_flow_label(issue.number, "ready")
                if extra:
                    self.pending_extra[issue.number] = extra
                self.branch_in_use(issue.number, str(sys.exc_info()[1]))
                return
            raise

    def spawn_reviewer(self, issue: int, pr: int, extra: str = "") -> None:
        cap = CONFIG.get("max_reviewers", 0)
        if cap and sum(1 for r in self.runs if r.kind == "reviewer") >= cap:
            log(f"#{issue}: {cap} reviewers running; PR #{pr} waits for a slot")
            set_flow_label(issue, "in-review")
            self.review_queue[issue] = (pr, extra)
            return
        self.review_queue.pop(issue, None)
        drop_worktree(f"issue-{issue}")
        try:
            cwd = worktree(f"review-{issue}", f"issue-{issue}", create_branch=False)
        except BranchBusy as e:
            set_flow_label(issue, "in-review")
            self.review_queue[issue] = (pr, extra)      # tried again with the queue
            self.branch_in_use(issue, str(e))
            return
        self.busy_branches.pop(issue, None)
        rounds = self.state.review_rounds.get(str(issue), 0)
        set_flow_label(issue, "in-review")
        depth = self.review_depth(issue, pr)
        record(self.milestone, "review_depth", issue, pr=pr, depth=depth)
        if depth == "short":
            extra = ((extra + "\n\n") if extra else "") + (
                "Review depth: short. This is a small follow-up off every risky path: check the issue's Done-when "
                "list, " + ("that no check is red on the head (pending checks are the dispatcher's to wait for)"
                            if REVIEW_DURING_CHECKS in extra else "that the checks passed on the head")
                + ", and the diff itself. Do not re-read the PRD or explore the "
                "codebase. Send back only for a failed box, a red check or a regression the diff shows.")
        prompt = f"/review {pr}" + (f"\n\n{extra}" if extra else "")
        rules = rules_prompt()
        if rules:
            prompt += f"\n\n{rules}\n\nCheck the diff against each standing rule above; name the rule in a send-back."
        model = CONFIG["reviewer_model"]
        light = CONFIG.get("reviewer_model_p3")
        obj = self.issue_of(issue)
        if light:
            # Polish and P3 issues are small and low-risk: a cheaper reviewer saves the quota the
            # features need. Anything on a risky path still gets the council.
            if (self.milestone == "polish" or (obj and "P3" in obj.labels)) and not (obj and "risky" in obj.labels):
                model = light
        self.runs.append(start_run("reviewer", issue, prompt, model, cwd, rounds + 1, pr, needs=needs_of(obj) if obj else []))
        publish_sessions(len(self.runs))

    def park(self, issue: int, reason: str) -> None:
        try:
            evidence = park_evidence(issue)
        except Exception as e:  # noqa: BLE001 — the park itself must happen
            evidence = ""
            log(f"#{issue}: could not read the PR for the park comment: {str(e)[:120]}")
        cause_text = reason      # the retro classifies the dispatcher's own reason, not quoted logs
        if evidence and evidence not in reason:
            reason += f"\n\n{evidence}"
        self.state.parked[str(issue)] = reason
        self.state.save()
        set_flow_label(issue, "blocked")
        comment(issue, f"**Parked by the build.** {reason}\n\nTo resume: fix or answer, then remove "
                       f"the `blocked` label and add `ready`; the next pass picks it up.")
        drop_worktree(f"issue-{issue}")
        drop_worktree(f"review-{issue}")
        log(f"#{issue} parked: {reason.splitlines()[0]}")
        monitor("parked", f"#{issue} parked ({park_cause(reason)}); the reason is on the issue", milestone=self.milestone, issue=issue,
                url=f"https://github.com/{REPO}/issues/{issue}", waits_owner=True)
        record(self.milestone, "parked", issue, reason=cause_text[:400])
        self.notify(f"⏸ #{issue} parked — {reason.splitlines()[0][:140]}", "park")
        push(f"{REPO}: #{issue} parked, needs you",
             f"{reason.splitlines()[0][:300]}\nUnpark: gh issue edit {issue} -R {REPO} --remove-label blocked --add-label ready\n"
             f"https://github.com/{REPO}/issues/{issue}")

    def end_run(self, run: Run, code: int | None, why: str = "") -> None:
        """Take a session off the live list and record it for stats and the retro, however it
        ended: finished, timed out, redirected, parked, split, paused or stopped."""
        if run in self.runs:
            self.runs.remove(run)
        try:
            ingest(run)
        except Exception:  # noqa: BLE001
            pass
        record(self.milestone, "run_end", run.issue, role=run.kind, minutes=round((time.time() - run.started) / 60, 1),
               turns=run.turns, exit=code, tokens=run.tokens, cost=cost_delta(run.session_id, run.cost_total),
               **({"ended_by": why} if why else {}))

    def end_all(self, why: str) -> None:
        for r in list(self.runs):
            kill_tree(r.proc)
            self.end_run(r, None, why)

    def end_councils(self) -> None:
        """End the council calls still running, as worker sessions are: one that outlives the
        dispatcher writes a verdict nobody reads. Not on a pause: its answer is still wanted."""
        for pr, c in list(self.councils.items()):
            if c["proc"].poll() is None and getattr(c["proc"], "pid", 0) > 0:
                kill_tree(c["proc"])
                log(f"PR #{pr}: ended the council call")
                del self.councils[pr]

    def pause(self, reset_hint: str) -> None:
        minutes = CONFIG["pause_minutes"]
        until = dt.datetime.now() + dt.timedelta(minutes=minutes)
        self.state.paused_until = until.isoformat(timespec="seconds")
        self.state.save()
        self.end_all("usage limit")
        log(f"usage limit hit (resets {reset_hint}); pausing {minutes} min until {until:%H:%M}")
        monitor("paused", f"`{self.milestone}` paused: usage limit, resumes by itself at {until:%H:%M}", milestone=self.milestone)
        record(self.milestone, "paused_limit", minutes=minutes)
        if not self.state.limit_notified:      # once per episode, not every hour of a weekly limit
            self.state.limit_notified = True
            self.state.save()
            push(f"{REPO}: build paused, usage limit", f"`{self.milestone}` waits for the reset ({reset_hint}) and resumes by itself at {until:%H:%M}.")
        self.digest(f"Paused: usage limit (resets {reset_hint}). Resuming at {until:%Y-%m-%d %H:%M}.", mechanical=True)

    def pause_disk(self, where: str) -> None:
        """Out of disk: nobody's attempt is used up, the build waits and checks again. The owner
        hears it once per episode, with what to free."""
        minutes = CONFIG.get("disk_pause_minutes", 15)
        until = dt.datetime.now() + dt.timedelta(minutes=minutes)
        self.state.paused_until = until.isoformat(timespec="seconds")
        for r in self.runs:
            if r.kind == "worker":
                self.state.attempts[str(r.issue)] = max(0, self.state.attempts.get(str(r.issue), 1) - 1)
                set_flow_label(r.issue, "ready")
        self.end_all("disk full")
        log(f"disk full ({where}); pausing {minutes} min until {until:%H:%M}")
        monitor("paused", f"`{self.milestone}` paused: disk full, checks again at {until:%H:%M}", milestone=self.milestone)
        record(self.milestone, "paused_disk", minutes=minutes, where=where[:200])
        if not self.state.disk_low:
            self.state.disk_low = True
            line = (f"⏸ `{self.milestone}` paused: disk full — {where}. Free space (old venvs and scratch in "
                    f"/tmp, `~/claude-config/bin/tmp-clean.sh`); the build resumes by itself.")
            comment(self.tracking, line)
            push(f"{REPO}: build paused, disk full", line)
        self.state.save()

    def stop(self, reason: str) -> None:
        self.state.stopped = reason
        self.state.save()
        self.end_all("stopped")
        self.end_councils()
        self.digest(f"**Stopped:** {reason}")

    def failed_step(self, issue: int, what: str, exc: Exception) -> None:
        """An exception while working one issue: log it, retry that issue once on the next
        pass, park it the second time. The build goes on either way."""
        import traceback
        detail = "".join(traceback.format_exception(exc)).strip()[-1500:]
        summary = repr(exc)[:200]
        if isinstance(exc, subprocess.CalledProcessError):
            cmd = " ".join(str(a) for a in exc.cmd) if isinstance(exc.cmd, (list, tuple)) else str(exc.cmd)
            out = "\n".join((exc.stderr or exc.stdout or "").strip().splitlines()[-20:])
            detail = f"$ {cmd}\nexit {exc.returncode}\n{out}"
            summary = f"`{cmd[:120]}` exited {exc.returncode}: {out.splitlines()[-1][:160] if out else 'no output'}"
            kind = next((name for name, pat in (("disk", r"No space|quota"), ("auth", r"auth|denied|403|401"),
                                                ("worktree", r"worktree|already checked out|already exists"),
                                                ("branch", r"branch|ref")) if re.search(pat, out, re.I)), "")
            if kind:
                summary = f"({kind}) {summary}"
        log(f"#{issue}: error while {what}: {summary}")
        key = f"error-{issue}"
        n = self.state.attempts.get(key, 0) + 1
        self.state.attempts[key] = n
        self.state.save()
        if n < 2:
            set_flow_label(issue, "ready")
            drop_worktree(f"issue-{issue}")
            drop_worktree(f"review-{issue}")
        else:
            self.park(issue, f"The dispatcher hit an error twice while {what}: {summary}\n\n```\n{detail}\n```")

    def branch_in_use(self, issue: int, why: str) -> None:
        """The issue's branch is checked out in another session's worktree: keep it queued and try
        on every pass. Logged once; the owner hears it once after 30 minutes. Never a park."""
        if issue not in self.busy_branches:
            log(f"#{issue}: {why}; stays queued until that worktree lets go of it")
        seen = self.busy_branches.setdefault(issue, [time.time(), False])
        if not seen[1] and time.time() - seen[0] >= 1800:
            seen[1] = True
            line = (f"#{issue} waits: {why}. The build starts it as soon as that worktree switches away "
                    f"(`git -C <that worktree> switch --detach`), or the worktree is removed.")
            try:
                comment(issue, line)
            except Exception as e:  # noqa: BLE001 — never let a notice stop the dispatcher
                log(f"#{issue}: could not comment: {str(e)[:120]}")
            push(f"{REPO}: #{issue} waits for its branch", line)

    def tm_budget_left(self, issue: int) -> int:
        return CONFIG["task_manager_actions"] - self.state.tm_actions.get(str(issue), 0)

    def tm_spend(self, issue: int) -> None:
        self.state.tm_actions[str(issue)] = self.state.tm_actions.get(str(issue), 0) + 1
        self.state.save()

    def escalate(self, event: str, issue: int, body: str, fallback_reason: str, pr: int | None = None) -> None:
        """Hand a decision to the task manager; apply its verdict; park if there is none."""
        issue_obj = self.issue_of(issue)
        prd = (contract_of(issue_obj) or {}).get("prd") if issue_obj else None
        if prd:
            body = f"PRD of this issue: {prd}\n\n{body}"
        if not self.tm.enabled:
            self.park(issue, fallback_reason)
            return
        left = self.tm_budget_left(issue)
        body += (f"\n\nBudget: {left} RETRY/REDIRECT/SPLIT verdict(s) left for this issue"
                 + ("; with none left, choose MERGE, ANSWER or PARK." if left <= 0 else "."))
        verdict, text, _ = self.tm.ask(event, body)
        if verdict == "LIMIT":
            # Nothing was decided. Put the issue back in the queue and wait for the reset;
            # the same event will come up again after it.
            set_flow_label(issue, "ready")
            self.state.attempts[str(issue)] = max(0, self.state.attempts.get(str(issue), 1) - 1)
            self.state.asked.pop(str(issue), None)
            self.pause(text)
            return
        guidance = text.strip()
        if verdict in ("RETRY", "REDIRECT") and left > 0 and issue_obj:
            self.tm_spend(issue)
            self.spawn_worker(issue_obj, extra=f"Guidance from the task manager after {event}:\n\n{guidance}")
        elif verdict == "MERGE" and pr:
            self.tm_spend(issue)
            self.spawn_reviewer(issue, pr, extra=(
                "The task manager decided the remaining findings do not block this PR; it has filed them as "
                f"follow-up issues (see its comment on the PR). Its note:\n\n{guidance}\n\n"
                "Verify that the Done-when boxes hold and the tests pass on the current head, then approve it. "
                "Send back only for a regression or a Done-when box that fails."))
        elif verdict == "ANSWER":
            # The task manager answered on the issue and relabelled it `ready`; the queue
            # picks it up. If it forgot the label, do it here.
            self.state.asked[str(issue)] = True
            if event == "question":
                self.record_answer(issue)
            fresh = self.issue_of(issue)
            if fresh and "blocked" in fresh.labels:
                set_flow_label(issue, "ready")
            drop_worktree(f"issue-{issue}")
            log(f"#{issue}: answered by the task manager; re-queued")
        elif verdict == "SPLIT":
            self.tm_spend(issue)
            drop_worktree(f"issue-{issue}")
            fresh = self.issue_of(issue)
            if fresh and fresh.state == "OPEN":
                # It filed the parts but left the original open: close it so the queue moves.
                gh("issue", "close", str(issue), "--comment", "Split by the task manager; see the issues it filed.", check=False)
            log(f"#{issue}: split by the task manager")
        else:
            reason = fallback_reason
            if verdict in ("RETRY", "REDIRECT", "SPLIT", "MERGE") and left <= 0:
                reason += "\n\nThe task manager wanted another round but its budget for this issue is spent."
            if guidance:
                reason = f"_Task manager:_ {guidance}\n\n{reason}"
            self.park(issue, reason)

    # ---- standing rules

    def learn_rules(self, issue: Issue) -> None:
        """The owner unparked an issue after answering on it: ask the task manager whether the
        answer applies beyond that issue, and add what does to the standing rules."""
        answer = owner_answer(issue.number)
        if not answer or not self.tm.enabled:
            return
        current = standing_rules(fresh=True)
        verdict, _, full = self.tm.ask("owner_answer", (
            f"Issue #{issue.number} ({issue.title}) was parked; the owner answered on it and unparked it. Their words:\n\n"
            f"{answer}\n\nThe standing rules now ({RULES_FILE}):\n\n{current or '(none yet)'}\n\n"
            "Does part of the answer apply beyond this issue, to later issues and later builds (how something is always "
            "done here, a file never edited by hand, a check that always holds)? Write each such rule as its own line "
            "`RULE: <one imperative sentence>`, none that a standing rule already says, then VERDICT: OK. If nothing "
            "applies beyond this issue: VERDICT: OK alone."))
        if verdict != "OK":         # no result, a limit, or an answer that did not finish: no rule
            return
        rules = [re.sub(r"\s+", " ", m.group(1)).strip(" `")[:300] for m in re.finditer(r"^\s*RULE:\s*(.+)$", full, re.M)]
        rules = [r for r in dict.fromkeys(rules) if r and r not in current][:5]
        if rules:
            self.propose_rules(issue.number, rules, answer)

    def open_rules_pr(self) -> dict | None:
        """The recorded rules PR while GitHub still shows it open; forgotten once it is closed or merged."""
        pending = read_rules_pr()
        if not pending:
            return None
        pr = gh_json("api", f"repos/{REPO}/pulls/{pending['pr']}")
        if isinstance(pr, dict) and pr.get("state") == "closed":
            write_rules_pr(None)
            standing_rules(fresh=True)
            log(f"rules PR #{pending['pr']} {'merged' if pr.get('merged') else 'closed by the owner'}")
            return None
        return pending

    def propose_rules(self, issue: int, rules: list[str], answer: str) -> None:
        """One open rules PR at a time: new rules go onto it while it is open. A new one starts from
        the integration branch on a branch of its own, so a rule the owner dropped never comes back."""
        pending = self.open_rules_pr()
        if pending:
            # Stack only on the commit the dispatcher pushed: anything else on that branch is not the
            # owner's answer, and would be merged under the dispatcher's own head.
            sh(["git", "fetch", "-q", "origin", pending["branch"]], check=False)
            there = sh(["git", "rev-parse", f"origin/{pending['branch']}"], check=False).stdout.strip()
            if there != pending.get("head"):
                why = f"its branch holds {there[:10]}, not the commit the build pushed ({str(pending.get('head'))[:10]})"
                line = f"Not merged by the build: {why}. The owner merges or closes it; new rules go to a new PR."
                gh("pr", "comment", str(pending["pr"]), "--body", line, check=False)
                push(f"{REPO}: rules PR #{pending['pr']} needs you", f"{line} https://github.com/{REPO}/pull/{pending['pr']}")
                log(f"rules PR #{pending['pr']}: {why}; left to the owner")
                write_rules_pr(None)
                pending = None
        branch = pending["branch"] if pending else f"build-rules-{issue}-{int(time.time())}"
        wt = worktree("build-rules", branch, create_branch=not pending)
        try:
            path = wt / RULES_FILE
            path.parent.mkdir(parents=True, exist_ok=True)
            before = path.read_text() if path.exists() else ""
            rules = [r for r in rules if r not in before]
            if not rules:
                return
            path.write_text(rules_text_with(before, rules, issue))
            sh(["git", "add", RULES_FILE], cwd=wt)
            sh(["git", "commit", "-q", "-m", f"Standing build rules from the owner's answer on #{issue}"], cwd=wt)
            sh(["git", "push", "-q", "-u", "origin", branch], cwd=wt)
            head = sh(["git", "rev-parse", "HEAD"], cwd=wt).stdout.strip()
            if not pending:
                body = (f"Refs #{issue}\n\nThe owner answered the park of #{issue}, and the task manager found that part of "
                        f"it applies beyond that issue. This adds it to `{RULES_FILE}`, which every worker and reviewer of "
                        "a build reads.\n\n" + "\n".join(f"- {r}" for r in rules) + "\n\nThe owner's words:\n\n"
                        + "\n".join(f"> {l}" for l in answer.splitlines()[:30]) + "\n\nThe dispatcher merges this "
                        "once its checks pass and its head is the commit it pushed. To change a rule, edit the file after "
                        "the merge; to drop this, close the PR.")
                out = gh("pr", "create", "--base", INTEGRATION, "--head", branch, "--label", "chore,no-changelog",
                         "--title", f"Standing build rules from the owner's answer on #{issue}", "--body", body, cwd=wt)
                m = re.search(r"/pull/(\d+)", out)
                if not m:
                    raise RuntimeError(f"no PR number in: {out.strip()[:200]}")
                pending = {"pr": int(m.group(1)), "branch": branch, "issues": [], "told": ""}
            # What the dispatcher pushed, and when: it merges only that head, after the grace for its checks.
            pending.update(head=head, since=time.time(), told="")
            pending["issues"] = sorted(set(pending.get("issues", [])) | {issue})
            write_rules_pr(pending)
            log(f"#{issue}: standing rule(s) proposed in PR #{pending['pr']}: {'; '.join(rules)[:200]}")
            self.rules_checked = 0.0     # look at it on the next pass
        finally:
            drop_worktree("build-rules")

    def advance_rules_pr(self) -> None:
        """Merge the open rules PR once its head is the commit the dispatcher pushed, it changes
        only the rules file, and its checks passed. Anything else is the owner's: told once per
        state, on the PR and by push."""
        if not read_rules_pr() or time.time() - self.rules_checked < 60:
            return
        self.rules_checked = time.time()
        pending = self.open_rules_pr()
        if not pending:
            return
        n = pending["pr"]
        pr = gh_json("api", f"repos/{REPO}/pulls/{n}")
        if not isinstance(pr, dict):
            return

        def tell(why: str) -> None:
            if pending.get("told") != why:
                pending["told"] = why
                write_rules_pr(pending)
                line = f"Not merged by the build: {why}. The owner merges or closes it."
                gh("pr", "comment", str(n), "--body", line, check=False)
                push(f"{REPO}: rules PR #{n} needs you", f"{line} https://github.com/{REPO}/pull/{n}")
                log(f"rules PR #{n}: {why}")

        head = (pr.get("head") or {}).get("sha", "")
        if head != pending.get("head"):
            return tell(f"its head {head[:10]} is not the commit the build pushed ({str(pending.get('head'))[:10]})")
        files = pr_files(n)
        if files != [RULES_FILE]:
            return tell(f"it changes more than {RULES_FILE} ({', '.join(files[:5]) or 'nothing'})")
        status, names = head_checks(head)
        if status == "pending":
            return
        if status == "none" and time.time() - pending.get("since", 0) < CONFIG.get("checks_grace_min", 3) * 60:
            return      # CI may not have started on a head this young: no checks yet is not green
        if status not in ("green", "none"):
            return tell(f"its checks are {status} ({', '.join(names[:3])})")
        proc = sh(["gh", "api", "-X", "PUT", f"repos/{REPO}/pulls/{n}/merge", "-f", "merge_method=squash",
                   "-f", f"sha={head}"], check=False)
        if proc.returncode == 0:
            write_rules_pr(None)
            standing_rules(fresh=True)
            sh(["git", "push", "-q", "origin", "--delete", pending["branch"]], check=False)
            log(f"rules PR #{n} merged: the next sessions carry the new rules")
        else:
            tell(f"GitHub refused the merge ({(proc.stderr or proc.stdout).strip()[-160:]})")

    # ---- outcomes

    def remember_session(self, run: Run) -> None:
        if run.session_id:
            lst = self.state.sessions.setdefault(str(run.issue), [])
            if [run.kind, run.session_id] not in lst:
                lst.append([run.kind, run.session_id])
                self.state.save()

    def finish_worker(self, run: Run, code: int) -> None:
        n = str(run.issue)
        self.remember_session(run)
        issue = self.issue_of(run.issue)
        pr = pr_for(f"issue-{run.issue}")
        # A worker that set `blocked` is asking, whatever state its PR is in: a ready PR from an
        # earlier round must not send it to another reviewer while its question goes unread.
        asking = bool(issue) and "blocked" in issue.labels
        # Otherwise the PR, not the exit code, is the signal: a session that ends normally
        # exits 0 whether or not it got anywhere.
        if not asking and pr and pr["state"].upper() == "OPEN" and not pr["isDraft"]:
            log(f"#{run.issue}: ready PR #{pr['number']}")
            record(self.milestone, "ready", run.issue, pr=pr["number"])
            # The slow signal's median: only sessions that delivered (a crash in minute one, a
            # question, a full disk are not what a worker on this area takes).
            for a in (issue.areas if issue and not code_failed(run) and not run.ready_at_start else ()):
                self.state.durations.setdefault(a, []).append(round(time.time() - run.started))
                self.state.durations[a] = self.state.durations[a][-20:]
            self.set_pr_milestone(pr["number"])
            if issue and not self.contract_gate(issue, pr):
                return
            self.start_council(run.issue, pr["number"])
            self.await_checks(run.issue, pr)
            return
        if asking:
            # Only a question asked since the last answer is this round's question.
            said = issue_comments(run.issue)
            last_answer = max((k for k, c in enumerate(said) if c.lstrip().startswith("[answer]")), default=-1)
            question = next((c for c in reversed(said[last_answer + 1:]) if c.lstrip().startswith("[question]")), None)
            if self.route_secret(run, issue, question or ""):
                return
            if question and not self.state.asked.get(n):
                log(f"#{run.issue}: worker asked; task manager answers from the PRD")
                drop_worktree(f"issue-{run.issue}")
                self.escalate("question", run.issue,
                              f"Issue #{run.issue} ({issue.title}) — the worker posted this question and stopped:\n\n"
                              f"{question}\n\nAnswer ONLY from the PRD, the issue and your earlier decisions in this build. "
                              f"If the PRD settles it: `gh issue comment {run.issue} --body '[answer] ...'`, then "
                              f"`gh issue edit {run.issue} --remove-label blocked --add-label ready`, and VERDICT: ANSWER. "
                              "If it does not: VERDICT: PARK with what the owner has to decide.",
                              "The worker needs a decision the PRD does not settle. See the `[question]` comment above.")
                return
            if question:
                self.park(run.issue, "The worker asked twice; the PRD does not settle it. See the `[question]` comments.")
                return
            # `blocked` without a question: the worker stopped for something it could not do here
            # (a key, a check it cannot run). Its own last words are the only explanation.
            tail = run_tail(run, 25)
            names = mapped_secrets(tail)
            cause = (f"environment: missing secret {', '.join(names)} (a retry through "
                     f"{', '.join(CONFIG['secret_workflows'][x] for x in names)} did not finish it). ") if names else ""
            self.park(run.issue, cause + "The worker set `blocked` without posting a `[question]` comment. "
                                 f"Its last words:\n\n```\n{tail}\n```")
            return
        tail = run_tail(run)
        if self.state.attempts.get(n, 0) < 2:
            log(f"#{run.issue}: worker failed (exit {code}); retrying once with its log tail")
            self.spawn_worker(issue or Issue(run.issue, "", set(), "", "OPEN"),
                              extra=f"Previous attempt failed (exit {code}). Its last lines:\n\n```\n{tail}\n```\n"
                                    "Diagnose before repeating it.")
        else:
            self.escalate("worker_failed", run.issue,
                          f"Issue #{run.issue} ({issue.title if issue else ''}) — two worker attempts ended without a ready PR "
                          f"(last exit {code}).\n\nLast tool calls:\n{recent_calls(run)}\n\nLog tail:\n```\n{tail}\n```\n\n"
                          "Options: RETRY with specific guidance, SPLIT into smaller issues (file them with `gh issue create "
                          f"--milestone {self.milestone}`, one area label each, `Blocked by:` lines only where a part needs another's output "
                          "(`Serialise with:` where they only must not run side by side), label `ready`, then close "
                          f"#{run.issue}), or PARK with the reason.",
                          f"Two worker attempts failed (last exit {code}). Log tail:\n\n```\n{tail}\n```")

    def route_secret(self, run: Run, issue: Issue, question: str) -> bool:
        """A worker that stopped for a secret GitHub Actions holds (`build.secret_workflows`): once
        per issue, answer with the workflow that uses it on the branch and start the worker again,
        instead of a question for the owner or a park."""
        n = str(run.issue)
        # A question speaks for itself: only its words count, so an unrelated question still reaches
        # the task manager. Without one, the worker's last words are all there is.
        names = mapped_secrets(question) if question else mapped_secrets(run_tail(run, 25))
        if not names:
            return False
        if self.state.asked.get(f"secret-{n}"):
            if question:    # asked again after the route: the cause is the secret, not an owner decision
                self.park(run.issue, f"environment: missing secret {', '.join(names)} (a retry through "
                                     f"{', '.join(CONFIG['secret_workflows'][x] for x in names)} did not finish it). "
                                     "See the `[question]` comment.")
                return True
            return False
        sh(["git", "fetch", "-q", "origin", f"issue-{run.issue}"], check=False)
        route = secret_route(run.issue, names)
        if not route:
            return False
        self.state.asked[f"secret-{n}"] = True
        self.state.save()
        comment(run.issue, f"[answer] {route}")
        log(f"#{run.issue}: worker stopped for {', '.join(names)}; retrying through its workflow")
        record(self.milestone, "secret_route", run.issue, secrets=names)
        drop_worktree(f"issue-{run.issue}")
        self.spawn_worker(issue, extra=f"The secret you stopped for is reachable from a workflow:\n\n{route}")
        return True

    def finish_reviewer(self, run: Run, code: int) -> None:
        n = str(run.issue)
        pr = pr_for(f"issue-{run.issue}")
        merged = pr and pr["state"].upper() == "MERGED"
        sent_back = bool(pr) and ((pr.get("reviewDecision") or "").upper() == "CHANGES_REQUESTED"
                                  or pr.get("verdict") == "send_back")
        drop_worktree(f"review-{run.issue}")
        if merged:
            # Merging is the dispatcher's job; a session that did it went around the check.
            log(f"#{run.issue}: PR #{pr['number']} was merged by its reviewer session")
            record(self.milestone, "merged_by_session", run.issue, pr=pr["number"])
            comment(self.tracking, f"⚠ PR #{pr['number']} (issue #{run.issue}) was merged by the reviewer session, "
                                   "not the dispatcher: nothing tied it to a reviewed commit. Worth a look before `/ship`.")
            self.after_merge(run.issue, pr["number"])
            return
        if pr and pr["state"].upper() == "OPEN" and pr.get("verdict") == "approve":
            log(f"#{run.issue}: PR #{pr['number']} approved on {pr['headRefOid'][:7]}; waiting for its checks")
            record(self.milestone, "approved", run.issue, pr=pr["number"])
            self.await_merge(run.issue, pr)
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
                                     f"Log tail:\n\n```\n{run_tail(run)}\n```")
            return
        self.after_send_back(run.issue, pr)

    def council_outcome(self, issue: int, pr: int) -> None:
        """A merged PR the council said BLOCK about: overruled, or upheld when a send-back came after
        the BLOCK (the reviewer agreed and the worker fixed it). For the retro's overrule rate."""
        try:
            # From the PR itself: the verdict's event can be written after the merge.
            def when(c: dict) -> float:
                try:
                    return dt.datetime.fromisoformat(str(c.get("created_at")).replace("Z", "+00:00")).timestamp()
                except ValueError:
                    return 0.0
            blocks = [when(c) for c in gh_json("api", f"repos/{REPO}/issues/{pr}/comments?per_page=100")
                      if (c.get("body") or "").startswith("**Council: BLOCK")]
            if not blocks:
                return
            ev = read_events(self.milestone)
            fixed = any(e["kind"] == "sent_back" and not reviewed_out(e) and e.get("issue") == issue and e["t"] > min(blocks)
                        for e in ev)
            body = ""
            for r in gh_json("api", f"repos/{REPO}/pulls/{pr}/reviews"):
                b = r.get("body") or ""
                if re.search(r"council:\W*BLOCK", b, re.I):
                    body = next((l for l in b.splitlines() if re.search(r"council:\W*BLOCK", l, re.I)), "")
            record(self.milestone, "council_upheld" if fixed else "council_overruled", issue, pr=pr, reason=body.strip()[:300])
        except Exception:  # noqa: BLE001 — a number for the retro, never a reason not to go on
            pass

    def after_merge(self, issue: int, pr: int, sha: str = "") -> None:
        """The bookkeeping of a merged PR, then the check of the integration branch. The check is
        written down as owed first: a crash, a restart or a full disk cannot lose it. A PR of a
        batch (`batch_ok`) only adds itself to what is owed: the pass checks the branch once, after
        the last of them. A pass with a batch merges nothing else, and an owed check runs before
        any new merge, so a merge outside a batch never lands on top of an unchecked one; should it
        happen anyway (a PR merged by hand), it joins what is owed."""
        self.state.merged.append(issue)
        deferred = issue in self.batch_ok
        batch = list((self.state.verify_owed or {}).get("batch") or [])
        if batch or deferred:
            batch.append({"issue": issue, "pr": pr, "sha": sha})
        self.state.verify_owed = {"issue": issue, "pr": pr, **({"batch": batch} if batch else {})}
        self.state.save()
        self.council_outcome(issue, pr)
        self.just_merged[issue] = time.time()
        set_flow_label(issue, None)
        log(f"#{issue}: merged PR #{pr}")
        monitor("merged", f"#{issue} merged (PR #{pr})", milestone=self.milestone, issue=issue, pr=pr,
                url=f"https://github.com/{REPO}/pull/{pr}")
        record(self.milestone, "merged", issue, pr=pr)
        self.council_check(issue, pr)
        self.notify(f"✓ #{issue} merged (PR #{pr}) — {len(self.state.merged)} of "
                    f"{len([i for i in milestone_issues(self.milestone)])} done", "merge")
        if not deferred:
            self.run_owed_verify()

    def run_owed_verify(self) -> None:
        owed = self.state.verify_owed
        if not owed:
            return
        issue, pr = owed["issue"], owed["pr"]
        batch = owed.get("batch") or []
        publish_sessions(len(self.runs) + 1)    # the suite takes a slot like any session
        started = time.time()
        status, output, sha = verify_main(self.milestone_needs(), self.watchdog)
        minutes = round((time.time() - started) / 60, 1)
        publish_sessions(len(self.runs))
        if status == "green":
            self.state.verify_owed, self.state.verify_failing_since = None, 0.0
            self.state.save()
            if len(batch) >= 2:
                # One run stood for all of them: the minutes are written once, here, never per PR.
                log(f"{INTEGRATION} verified once for {len(batch)} merges: {', '.join('#%d' % b['issue'] for b in batch)}")
                record(self.milestone, "batch_verified", batch[-1]["issue"], issues=[b["issue"] for b in batch],
                       prs=[b["pr"] for b in batch], minutes=minutes)
            return
        if status == "environment":
            # The machine, not the code: it stays owed and runs when the pause is over.
            log(f"{INTEGRATION} could not be verified after #{issue}: the disk is full")
            self.pause_disk(output.strip().splitlines()[-1][:200] if output.strip() else "disk full during verify_main")
            return
        if len(batch) >= 2:
            # Red for the batch as a whole: find the first merge that turned it red, and treat only that one.
            guilty = batch[-1]
            for b in batch[:-1]:        # the last is the head just found red
                if not b.get("sha"):
                    break               # a merge commit we never saw: the combined result is all there is
                t0 = time.time()
                publish_sessions(len(self.runs) + 1)
                try:
                    st, out, s_ = verify_main(self.milestone_needs(), self.watchdog, ref=b["sha"])
                except (subprocess.CalledProcessError, OSError) as e:
                    # Not checkable (gone, or git failed): the combined result is all there is. Never
                    # an exception here: it would leave the batch owed and run it all again.
                    log(f"{INTEGRATION} could not be bisected at #{b['issue']} ({b['sha'][:7]}): {e!r}")
                    break
                finally:
                    publish_sessions(len(self.runs))
                minutes += round((time.time() - t0) / 60, 1)
                if st == "environment":
                    log(f"{INTEGRATION} could not be bisected after #{b['issue']}: the disk is full")
                    self.pause_disk(out.strip().splitlines()[-1][:200] if out.strip() else "disk full during verify_main")
                    return
                if st == "red":
                    guilty, output, sha = b, out, s_
                    break
            record(self.milestone, "batch_bisected", guilty["issue"], issues=[b["issue"] for b in batch],
                   prs=[b["pr"] for b in batch], pr=guilty["pr"], minutes=minutes)
            log(f"{INTEGRATION} red after {len(batch)} merges: the first red one is #{guilty['issue']} (PR #{guilty['pr']})")
            issue, pr = guilty["issue"], guilty["pr"]
        self.main_red(issue, pr, output, sha)

    def main_red(self, issue: int, pr: int, output: str, sha: str) -> None:
        """`build.verify_main` failed on the integration branch right after this merge."""
        # The branch is red now: the rest of this pass merges one by one, as batchable() would have
        # decided with the P0 already open. A batch on top would bisect to its own first PR.
        self.batch_ok = set()
        merged_issue = self.issue_of(issue)
        was_p0_fix = bool(merged_issue) and merged_issue.title.startswith(P0_PREFIX)
        open_p0 = [i for i in milestone_issues(self.milestone) if i.state == "OPEN" and i.title.startswith(P0_PREFIX)]
        if was_p0_fix:
            self.state.verify_owed, self.state.verify_failing_since = None, 0.0
            self.stop(f"`{INTEGRATION}` is still red after merging the fix for it (PR #{pr}). "
                      f"Output:\n\n```\n{output[-1500:]}\n```")
            return
        if open_p0:
            # One red-main P0 at a time: the fix is already in the queue, and filing a
            # second one per merge would fill the milestone with copies.
            log(f"{INTEGRATION} still red after #{issue}; P0 #{open_p0[0].number} is already open")
            self.state.verify_owed, self.state.verify_failing_since = None, 0.0
            self.state.save()
            return
        p0 = gh("issue", "create", "--title", f"{P0_PREFIX} after merging #{pr}",
                "--label", "bug,P0,ready", "--milestone", self.milestone,
                "--body", redact(f"`build.verify_main` failed on `{INTEGRATION}` at `{sha[:7]}`, right after PR #{pr} "
                                 f"(issue #{issue}) merged.\n\n```\n{output}\n```")).strip()
        self.state.verify_owed, self.state.verify_failing_since = None, 0.0   # only now: the red result is on record
        self.state.save()
        verdict, text, _ = self.tm.ask("red_main",
            f"`{INTEGRATION}` is red after merging PR #{pr} (issue #{issue}). Filed {p0} as P0, "
            f"labelled `ready`, so a worker can take it.\n\nFailure output:\n```\n{output[-2000:]}\n```\n\n"
            "VERDICT: CONTINUE if the other issues can safely proceed while a worker fixes the P0 (its branch "
            "will start from the red main, which is fine when the failure is local to one module); "
            "VERDICT: STOP if everything downstream would build on sand.") if self.tm.enabled else ("STOP", "", "")
        if verdict == "LIMIT":
            self.pause(text)
            return
        if verdict == "CONTINUE":
            log(f"red {INTEGRATION}: task manager says continue; P0 {p0} is in the queue")
        else:
            self.stop(f"`{INTEGRATION}` is red after merging PR #{pr}; filed {p0}"
                      + (f". Task manager: {text.splitlines()[0]}" if text else ""))

    def start_queued_reviewers(self) -> None:
        cap = CONFIG.get("max_reviewers", 0)
        for issue, (pr, extra) in list(self.review_queue.items()):
            if cap and sum(1 for r in self.runs if r.kind == "reviewer") >= cap:
                return
            try:
                self.spawn_reviewer(issue, pr, extra)
            except Exception as e:  # noqa: BLE001
                self.review_queue.pop(issue, None)
                self.failed_step(issue, "starting its reviewer", e)

    def delivered(self, run: Run) -> bool:
        """Whether a worker got through to a ready PR, whatever it met on the way."""
        if run.kind != "worker" or code_failed(run):
            return False
        pr = pr_for(f"issue-{run.issue}")
        return bool(pr) and pr["state"].upper() == "OPEN" and not pr["isDraft"]

    def watchdog(self) -> None:
        """The part of the loop that must not wait for a long call: read the sessions and end those
        past their limit. Their results are handled on the next pass."""
        self.beat()
        for run in self.runs:
            ingest(run)
            if run.proc.poll() is None and run.timed_out():
                run.expired = True
                kill_tree(run.proc)
                log(f"{run.kind} for #{run.issue} timed out")

    # ---- the merge

    def batchable(self) -> set[int]:
        """The approved issues that may merge as one batch with one check of the branch after the
        last: at least two whose files (the contract's `files`, else `Files:`, else the PR's changed
        files) are pairwise disjoint and that do not wait for one another. Empty otherwise, and
        when `build.batch_verify` is off. Which of them merge is still try_merge's call."""
        if not CONFIG.get("batch_verify", True) or self.state.verify_owed or len(self.approved) < 2:
            return set()
        try:
            issues = {i.number: i for i in milestone_issues(self.milestone)}
        except Exception:  # noqa: BLE001 — a batch is an optimisation: anything odd and each PR merges alone
            return set()
        # While a red-main P0 is open, the branch is already red: a bisect would blame the first PR
        # of the batch, and the fix's own check ("still red after the fix") must stay its own.
        if any(i.state == "OPEN" and i.title.startswith(P0_PREFIX) for i in issues.values()):
            return set()
        picked: list[tuple[int, Issue, set[str]]] = []
        for n, a in self.approved.items():
            try:
                obj = issues.get(n)
                if not obj or obj.title.startswith(P0_PREFIX) or "P0" in obj.labels:
                    continue
                files = {str(f).rstrip("/") for f in ((contract_of(obj) or {}).get("files") or []) if str(f).strip("/ ")} \
                    if CONFIG.get("contract") else set()
                files = files or planned_files(obj) or {f.rstrip("/") for f in pr_files(a["pr"], renames=True) if f}
                if not files or TOO_MANY_FILES in files:
                    continue
                if any(n in o.blockers | o.serialise_with or o.number in obj.blockers | obj.serialise_with
                       for _, o, _ in picked):
                    continue
                if any(paths_overlap(files, f) for _, _, f in picked):
                    continue
                picked.append((n, obj, files))
            except Exception:  # noqa: BLE001 — a hiccup or an odd issue: this one merges alone
                continue
        return {n for n, _, _ in picked} if len(picked) >= 2 else set()

    def await_merge(self, issue: int, pr: dict) -> None:
        self.approved[issue] = {"pr": pr["number"], "head": pr["headRefOid"], "since": time.time(), "tries": 0}

    def process_approved(self) -> None:
        self.batch_ok = self.batchable()
        in_batch = bool(self.batch_ok)
        try:
            self.merge_approved()
        finally:
            self.batch_ok = set()
        if in_batch and self.state.verify_owed and not self.state.stopped and not self.state.paused_until:
            try:
                self.run_owed_verify()      # the one check of a batch; a single merge has already run its own
            except Exception as e:  # noqa: BLE001 — it stays owed: the next pass runs it before any merge
                log(f"the check of {INTEGRATION} after the batch failed; trying again: {e!r}")

    def merge_approved(self) -> None:
        for issue in list(self.approved):
            owed = self.state.verify_owed
            # Nothing lands on top of a merge whose check is still owed, except the next member of
            # the batch that owes it. Until a member has merged, the others go on as usual: a batch
            # whose checks still run must not hold back the rest (review runs during the checks).
            if owed and not (issue in self.batch_ok and owed.get("batch")):
                if self.batch_ok:
                    continue        # merges in a later pass, after the batch's one check
                return              # the pass start runs the owed check again first
            try:
                self.try_merge(issue, self.approved[issue])
            except subprocess.CalledProcessError as e:
                a = self.approved.get(issue)
                if a is None and self.state.verify_owed:    # merged; the verify is retried on the next pass
                    log(f"#{issue}: merged, but the check after it failed; trying again: {e!r}")
                elif a is None:     # it failed after the merge decision, in the bookkeeping
                    self.failed_step(issue, "merging its approved PR", e)
                elif (time.time() - a["since"]) / 60 > CONFIG.get("merge_wait_min", 45):
                    self.approved.pop(issue)
                    self.park(issue, f"PR #{a['pr']} is approved, but GitHub kept failing while waiting for its checks: {e!r}")
                else:               # a GitHub hiccup while polling costs nothing: next pass
                    log(f"#{issue}: GitHub call failed while waiting to merge; trying again: {e!r}")
            except Exception as e:  # noqa: BLE001 — one issue's trouble must not end the build
                self.approved.pop(issue, None)
                self.failed_step(issue, "merging its approved PR", e)
            if self.state.stopped or self.state.paused_until:
                return

    def try_merge(self, issue: int, a: dict) -> None:
        """Merge the approved commit once its checks are green. Only this commit: the merge names
        it, so GitHub refuses if the branch moved in between."""
        pr = pr_for(f"issue-{issue}")
        number = a["pr"]
        if not pr or pr["state"].upper() != "OPEN":
            self.approved.pop(issue)
            if pr and pr["state"].upper() == "MERGED":
                try:
                    sha = gh("pr", "view", str(number), "--json", "mergeCommit", "-q", ".mergeCommit.oid").strip()
                except subprocess.CalledProcessError:
                    sha = ""        # the bisect then stops at it and names the combined result
                self.after_merge(issue, number, sha)
            else:
                self.park(issue, f"PR #{number} was closed after its approval.")
            return
        if pr.get("headRefOid") != a["head"] or pr.get("verdict") != "approve":
            self.approved.pop(issue)
            key = f"head-moved-{issue}"
            self.state.attempts[key] = self.state.attempts.get(key, 0) + 1
            self.state.save()
            if self.state.attempts[key] > 3:
                self.park(issue, f"The head of PR #{number} kept moving after its approval, {self.state.attempts[key]} times.")
                return
            log(f"#{issue}: the head of PR #{number} moved after the approval; another review")
            moved = self.issue_of(issue)
            if moved and not self.contract_gate(moved, pr):
                return
            self.await_checks(issue, pr)
            return
        if council_blocked_after_approval(number, a["head"]):
            self.approved.pop(issue)
            key = f"council-block-{issue}"
            self.state.attempts[key] = self.state.attempts.get(key, 0) + 1
            self.state.save()
            if self.state.attempts[key] > 2:
                self.park(issue, f"The council said BLOCK on PR #{number} after its approval, and no reviewer has approved since.")
                return
            log(f"#{issue}: council BLOCK newer than the approval; another review")
            self.spawn_reviewer(issue, number, extra="The council answered BLOCK after your approval; its comment is on the PR. "
                                                     "Verify each point against the code, then approve or send back.")
            return
        if not a.get("page_ok"):
            # The approved head may hold commits the worker's gate never saw (a reviewer's push, a
            # PR picked up after a restart): the page's limits are checked on what merges.
            gate = self.page_gate(issue, number, at_merge=True)
            if gate is None:
                return              # the pages could not be read yet: try on the next pass
            if not gate:
                self.approved.pop(issue)
                return
            a["page_ok"] = True
        obj = self.issue_of(issue)
        contract = (contract_of(obj) or {}) if obj and CONFIG.get("contract") and not contract_exempt(obj, self.milestone) else {}
        approval = approval_body(number, a["head"]) if contract.get("required") else ""
        lines = {r: re.search(rf"^\W*{re.escape(r)}:\s*(.+)$", approval, re.I | re.M) for r in contract.get("required") or []}
        unchecked = [r for r, m_ in lines.items() if not m_ or m_.group(1).lower().lstrip("* `").startswith("not checked")]
        if unchecked:
            self.approved.pop(issue)
            record(self.milestone, "not_checked", issue, pr=number, checks=unchecked)
            self.park(issue, f"PR #{number} is approved, but its contract requires {', '.join(unchecked)} and the review says "
                             "`not checked` or has no line for it. Run it, or drop it from the contract, then unpark.")
            return
        status, names = head_checks(a["head"], [contract["test_job"]] if contract.get("test_job") else None)
        waited = (time.time() - a["since"]) / 60
        if status == "refused":
            self.approved.pop(issue)
            self.park(issue, f"GitHub refused to run the check(s) {', '.join(names)} on PR #{number} for billing reasons. "
                             "No commit can fix that: sort out the Actions billing, re-run them, then unpark.")
            return
        if status == "red":
            self.approved.pop(issue)
            key = f"checks-red-{issue}-{a['head'][:12]}"
            self.state.attempts[key] = self.state.attempts.get(key, 0) + 1
            self.state.save()
            if self.state.attempts[key] >= 2:
                self.park(issue, f"The check(s) {', '.join(names)} stayed red on {a['head'][:7]} after a send-back and approval on the same head. Fix CI or the check, then unpark.")
                return
            record(self.milestone, "checks_waited_merge", issue, pr=number, minutes=round(waited, 1), status="red")
            where, line = first_failing_line(a["head"])
            self.send_back(issue, pr, f"The check(s) {', '.join(names)} failed on {a['head'][:7]}"
                           + (f"; the first failing line of `{where}`: `{line}`" if line else "") + ". Fix the cause and push.",
                           check="checks_after_approval", before_review=False)
            return
        if status == "pending" or (status == "none" and waited < CONFIG.get("checks_grace_min", 3)):
            if waited > CONFIG.get("merge_wait_min", 45):
                self.approved.pop(issue)
                record(self.milestone, "checks_waited_merge", issue, pr=number, minutes=round(waited, 1), status="parked")
                self.park(issue, f"PR #{number} is approved, but its checks did not finish within "
                                 f"{CONFIG.get('merge_wait_min', 45)} minutes: {', '.join(names) or 'none started'}.")
            return
        # Once more on the way in, from a fresh read: the owner may have confirmed a narrower page
        # while CI ran or the build was paused. Once per approval: a merge gate that keeps
        # waiting (polish) must not refetch on every pass.
        if not a.get("reread"):
            self.contract_checked = 0.0
            a["reread"] = True
        self.build_contract_ok()
        if self.contract_applies() and self.contract_fetch_failed:
            # The last fetched copy may miss a page narrowed while CI ran: never merge on it.
            a["reread"] = False
            log(f"#{issue}: could not fetch {INTEGRATION} to reread the build contract before the merge; trying again")
            return
        gate = self.page_gate(issue, number, at_merge=True)
        if gate is None:
            return
        if not gate:
            self.approved.pop(issue)
            return
        proc = sh(["gh", "api", "-X", "PUT", f"repos/{REPO}/pulls/{number}/merge",
                   "-f", "merge_method=squash", "-f", f"sha={a['head']}"], check=False)
        if proc.returncode == 0:
            self.approved.pop(issue)
            try:
                merged_sha = str((json.loads(proc.stdout or "{}") or {}).get("sha") or "")
            except (ValueError, AttributeError):
                merged_sha = ""
            record(self.milestone, "checks_waited_merge", issue, pr=number, minutes=round(waited, 1), status="merged")
            self.after_merge(issue, number, merged_sha)
            return
        a["tries"] += 1
        reason = (proc.stderr or proc.stdout).strip()[-300:]
        log(f"#{issue}: GitHub refused the merge of PR #{number} (try {a['tries']}): {reason}")
        if a["tries"] >= 3:
            self.approved.pop(issue)
            self.send_back(issue, pr, f"GitHub refused the merge: {reason}\n\nIf the branch conflicts, merge "
                                      f"`origin/{INTEGRATION}` into it, resolve and push.",
                           check="merge_refused", before_review=False)

    def send_back(self, issue: int, pr: dict, finding: str, check: str = "", before_review: bool = True) -> None:
        """A send-back from the dispatcher's own check before any reviewer, in the reviewer's format
        (the worker reads it the same way), but said and recorded as the dispatcher's."""
        ensure_build_dir()
        path = BUILD_DIR / f"review-{pr['number']}.md"
        path.write_text(redact(f"**Changes requested.**\nFindings: 1 new, 0 carried over\n\n1. {finding}\n\n"
                               + ("_From the dispatcher's own check, before a reviewer started: no reviewer session "
                                  "was spent on it._\n" if before_review else "_From the dispatcher, after the approval._\n")))
        gh("pr", "review", str(pr["number"]), "--comment", "--body-file", str(path))
        path.unlink(missing_ok=True)
        self.after_send_back(issue, pr, by=f"dispatcher:{check}" if check else "dispatcher")

    def after_send_back(self, issue: int, pr: dict, by: str = "reviewer") -> None:
        n = str(issue)
        rounds = self.state.review_rounds.get(n, 0) + 1
        self.state.review_rounds[n] = rounds
        new, carried = review_progress(pr["number"], pr.get("headRefOid") or "")
        prev = self.state.findings.get(n)
        converging = new is not None and carried == 0 and (prev is None or new < prev)
        if new is not None:
            self.state.findings[n] = new
        self.state.save()
        findings_note = f" ({new} new, {carried} carried over)" if new is not None else ""
        record(self.milestone, "sent_back", issue, round=rounds, new=new, carried=carried,
               finding=first_finding(pr["number"]), **({"by": by} if by != "reviewer" else {}))
        within_cap = rounds <= CONFIG["review_rounds"]
        within_max = rounds <= CONFIG["review_rounds_max"]
        if within_cap or (converging and within_max):
            why = "" if within_cap else "; converging, so beyond the usual cap"
            who = "the reviewer" if by == "reviewer" else "the dispatcher's own check"
            log(f"#{issue}: sent back by {who} (round {rounds}{findings_note}{why})")
            self.spawn_worker(Issue(issue, "", set(), "", "OPEN"),
                              extra=f"{who[0].upper() + who[1:]} sent PR #{pr['number']} back (round {rounds}). Read its review "
                                    f"comments (`gh pr view {pr['number']} --comments` and `gh api repos/{REPO}/pulls/{pr['number']}/reviews`), "
                                    "address every finding, push, and mark the PR ready again.")
            return
        reviews = gh_json("api", f"repos/{REPO}/pulls/{pr['number']}/reviews")
        history = "\n\n".join(f"--- review {i + 1} ({r.get('commit_id', '')[:7]}) ---\n{(r.get('body') or '')[:1500]}"
                              for i, r in enumerate(reviews[-4:]))
        self.escalate("review_exhausted", issue,
                      f"PR #{pr['number']} for issue #{issue} was sent back {rounds} times{findings_note}; the rounds "
                      f"are no longer converging within the budget.\n\n{history}\n\n"
                      "Judge the remaining findings against the PRD and the issue's Done-when list. Options: MERGE — the "
                      "remaining findings do not break a Done-when box: file them all as ONE `ready` follow-up issue in this "
                      f"milestone, body starting `From the review of PR #{pr['number']}`, with a `Files:` line, or add them to "
                      f"this PR's open follow-up that is still `ready` (`gh issue list --state open --search "
                      f"\"\\\"From the review of PR #{pr['number']}\\\" in:body\"`; `gh issue create --milestone "
                      f"{self.milestone} --label '<type>,P3,<area>,ready'`), post one PR "
                      f"comment naming it (`gh pr comment {pr['number']}`), VERDICT: MERGE; RETRY — one more round with "
                      "guidance that names exactly what to change; SPLIT; or PARK.",
                      f"PR #{pr['number']} was sent back {rounds} times (the reviewer's and the dispatcher's own checks "
                      "together); the findings are on the PR.", pr=pr["number"])

    # ---- live watch

    def watch(self, issues: list[Issue]) -> None:
        if not self.tm.enabled:
            return
        by_number = {i.number: i for i in issues}
        for run in list(self.runs):
            if run.kind != "worker":
                continue
            for name, text in signals(run, self.runs, self.state, by_number.get(run.issue)):
                run.signaled.add(name)
                if name in ("silent", "slow") and not run.ready_at_start and pr_ready(run.issue):
                    # This session made its PR ready: it delivered and is only winding down.
                    log(f"#{run.issue}: signal {name} ignored, its PR is ready")
                    continue
                log(f"#{run.issue}: signal {name} — {text}")
                left = self.tm_budget_left(run.issue)
                verdict, guidance, _ = self.tm.ask_watch("signal",
                    f"Worker on issue #{run.issue} ({by_number[run.issue].title if run.issue in by_number else ''}), "
                    f"attempt {self.state.attempts.get(str(run.issue), 1)}, running {int((time.time() - run.started) / 60)} min, "
                    f"{run.turns} turns, {len(run.edited)} files edited, last commit "
                    f"{int((time.time() - run.last_commit) / 60) if run.last_commit else 'never'} min ago.\n\n"
                    f"Signal: **{name}** — {text}\n\nLast tool calls:\n{recent_calls(run)}\n\n"
                    f"Budget: {left} REDIRECT/SPLIT verdict(s) left for this issue.\n"
                    "Options: WAIT (looks fine or too early to tell; the session keeps its budget once more), "
                    "REDIRECT <guidance> (stop it and restart it on the same branch with your guidance; pushed "
                    "commits survive), SPLIT, or PARK <reason>.", timeout_min=CONFIG["task_manager_timeout_min"])
                self.apply_watch_verdict(run, verdict, guidance, by_number.get(run.issue))
                break  # one signal per run per tick is enough

        hb = CONFIG["watch"]["heartbeat_min"]
        workers = [r for r in self.runs if r.kind == "worker"]
        if hb and workers and time.time() - self.state.last_heartbeat > hb * 60:
            self.state.last_heartbeat = time.time()
            self.state.save()
            # Only a worker that newly stopped doing anything is worth waking a model for. The first
            # look only sets the baseline, and one that stays still is reported once.
            stalled = [r for r in workers if r.heartbeat_calls == len(r.tool_calls) and r.heartbeat_seen and not r.heartbeat_told]
            for r in workers:
                r.heartbeat_told = r in stalled or (r.heartbeat_told and r.heartbeat_calls == len(r.tool_calls))
                r.heartbeat_calls = len(r.tool_calls)
                r.heartbeat_seen = True
            workers = stalled
            if not workers:
                return
            status = "\n".join(
                f"- #{r.issue} ({by_number[r.issue].title if r.issue in by_number else ''}): attempt "
                f"{self.state.attempts.get(str(r.issue), 1)}, {int((time.time() - r.started) / 60)} min, {r.turns} turns, "
                f"{len(r.edited)} files, last commit {int((time.time() - r.last_commit) / 60) if r.last_commit else 'never'} "
                f"min ago, last call: {r.tool_calls[-1][1] + ' ' + r.tool_calls[-1][2][:80] if r.tool_calls else '-'}"
                for r in workers)
            verdict, text, raw = self.tm.ask_watch("heartbeat",
                f"Status of the live workers:\n{status}\n\nMerged so far: {len(self.state.merged)}; parked: "
                f"{len(self.state.parked)}.\n\nAnswer with one line per worker: `#N: WAIT`, `#N: REDIRECT <guidance>` or "
                "`#N: PARK <reason>`, then VERDICT: OK.")
            for m in TM_LINE.finditer(raw or ""):      # the lines come before the VERDICT line
                run = next((r for r in workers if r.issue == int(m.group(1))), None)
                if run and m.group(2) != "WAIT":
                    self.apply_watch_verdict(run, m.group(2), m.group(3), by_number.get(run.issue))

    def apply_watch_verdict(self, run: Run, verdict: str, guidance: str, issue: Issue | None) -> None:
        if verdict == "REDIRECT" and self.tm_budget_left(run.issue) > 0 and issue:
            kill_tree(run.proc)
            run.proc.wait()
            self.end_run(run, None, "redirect")
            self.tm_spend(run.issue)
            self.state.attempts[str(run.issue)] = max(0, self.state.attempts.get(str(run.issue), 1) - 1)
            log(f"#{run.issue}: redirected by the task manager")
            self.notify(f"↪ #{run.issue} redirected by the task manager — {guidance.strip().splitlines()[0][:120]}", "redirect")
            self.spawn_worker(issue, extra=f"The task manager stopped the previous session on this branch and restarted "
                                           f"it with this guidance:\n\n{guidance.strip()}\n\nCommits already pushed are on the branch.")
        elif verdict == "PARK":
            kill_tree(run.proc)
            run.proc.wait()
            self.end_run(run, None, "park")
            self.park(run.issue, guidance.strip() or "Parked by the task manager on a signal.")
        elif verdict == "SPLIT" and self.tm_budget_left(run.issue) > 0:
            kill_tree(run.proc)
            run.proc.wait()
            self.end_run(run, None, "split")
            self.tm_spend(run.issue)
            fresh = self.issue_of(run.issue)
            if fresh and fresh.state == "OPEN":
                gh("issue", "close", str(run.issue), "--comment", "Split by the task manager; see the issues it filed.", check=False)
            drop_worktree(f"issue-{run.issue}")
            log(f"#{run.issue}: split by the task manager")
        else:
            run.extensions += 1  # WAIT, or no verdict: one more timeout budget

    # ---- progress

    def notify(self, line: str, kind: str) -> None:
        """A short comment that does notify the owner. `kind` is merge | park | redirect."""
        mode = CONFIG.get("progress_notify", "merges")
        if mode == "none" or (mode == "parks" and kind != "park") or (mode == "merges" and kind == "redirect"):
            return
        comment(self.tracking, line)

    # ---- checks before review

    def await_checks(self, issue: int, pr: dict) -> None:
        """A ready PR waits for its checks before a reviewer starts: CI time is not review time,
        and a red check goes back to the worker without spending a review round."""
        set_flow_label(issue, "in-review")
        self.checks_wait[issue] = {"pr": pr["number"], "head": pr.get("headRefOid") or "", "since": time.time()}

    def advance_check_waits(self) -> bool:
        """True when a PR's step failed this pass: the issue list this pass read is out of date then,
        and the build must not take the pass for its end."""
        troubled = False
        for issue, w in list(self.checks_wait.items()):
            try:
                self.advance_check_wait(issue, w)
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired, ValueError) as e:
                if w.get("starting"):
                    self.checks_wait.pop(issue, None)
                    self.failed_step(issue, "starting the next session after its checks", e)
                    troubled = True
                else:   # a GitHub read before anything started: keep waiting, read again next pass
                    self.checks_wait.setdefault(issue, w)
                    log(f"#{issue}: GitHub could not be read while waiting for checks, trying again: {str(e)[:120]}")
            except Exception as e:  # noqa: BLE001 — one PR's trouble must not stop the others
                self.checks_wait.pop(issue, None)
                self.failed_step(issue, "waiting for its checks", e)
                troubled = True
        return troubled

    def advance_check_wait(self, issue: int, w: dict) -> None:
        # Reading GitHub can fail for a moment (a 502): keep waiting and read again next pass. Only
        # what this method then does (start a reviewer or a worker) may count as the issue's error.
        try:
            pr = pr_for(f"issue-{issue}")
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, ValueError) as e:
            log(f"#{issue}: could not read its PR while waiting for checks, trying again: {str(e)[:120]}")
            return
        if pr and pr["state"].upper() == "MERGED":
            self.checks_wait.pop(issue)
            w["starting"] = True        # bookkept once: an error from here on is not a read to retry
            log(f"#{issue}: PR #{pr['number']} merged by hand while its checks ran")
            self.after_merge(issue, pr["number"])
            return
        if not pr or pr["state"].upper() != "OPEN" or pr["isDraft"]:
            self.checks_wait.pop(issue)
            log(f"#{issue}: PR no longer open and ready while its checks ran; back to the queue")
            set_flow_label(issue, "ready")
            return
        head = pr.get("headRefOid") or ""
        obj = self.issue_of(issue)
        if head != w["head"]:
            # A later push: its own checks, its own grace, and the contract's limits on what it changed.
            gate = self.page_gate(issue, pr["number"])
            if gate is None:
                return              # the pages cannot be read yet: keep the old head and look again
            if not gate or (obj and not self.contract_gate(obj, pr)):
                self.checks_wait.pop(issue, None)
                return
            w.update(head=head, since=time.time())
        if pr.get("mergeable") == "CONFLICTING":
            # GitHub runs no pull_request checks on a conflicting PR: waiting for them only runs
            # out merge_wait_min. A conflict is the worker's to resolve.
            self.checks_wait.pop(issue)
            w["starting"] = True
            key = f"conflict-{issue}"
            self.state.attempts[key] = self.state.attempts.get(key, 0) + 1
            rounds = self.state.attempts[key]
            self.state.save()
            files = conflicting_files(issue)
            record(self.milestone, "conflict", issue, pr=pr["number"], head=head[:12], round=rounds, files=files[:10])
            named = f": {', '.join(f'`{f}`' for f in files[:10])}" if files else ""
            if rounds > 3:
                self.park(issue, f"merge conflict with `{INTEGRATION}`{named}: PR #{pr['number']} still conflicts after three "
                                 "rounds of the worker merging it. Resolve it by hand, push, then unpark.")
                return
            log(f"#{issue}: PR #{pr['number']} conflicts with {INTEGRATION} (round {rounds}); back to its worker, no review round spent")
            gh("pr", "comment", str(pr["number"]), "--body", redact(
                f"PR #{pr['number']} conflicts with `{INTEGRATION}`{named}, so GitHub runs no checks on it. "
                f"Back to the worker to merge `origin/{INTEGRATION}` and resolve it (round {rounds} of 3).\n\n"
                "_From the dispatcher's own check, before a reviewer started: no reviewer session was spent on it._"))
            # Recorded as the dispatcher's own send-back for the retro, but no review round is spent.
            record(self.milestone, "sent_back", issue, round=rounds, new=None, carried=0, by="dispatcher:conflict",
                   finding=f"PR conflicts with {INTEGRATION}{named}")
            # Not a failed attempt: the worker delivered a PR and it conflicts.
            self.state.attempts[str(issue)] = max(0, self.state.attempts.get(str(issue), 1) - 1)
            self.spawn_worker(obj or Issue(issue, "", set(), "", "OPEN"), extra=(
                f"PR #{pr['number']} conflicts with `{INTEGRATION}`{named}, so GitHub runs no checks on it. "
                f"Merge `origin/{INTEGRATION}` into the branch, resolve the conflict (for a generated file, run the "
                "generated check again on the merged tree), run the tests, push, and mark the PR ready again. "
                "No review round was spent."))
            return
        if CONFIG.get("review_during_checks", True):
            if pr.get("mergeable") != "MERGEABLE" and time.time() - w["since"] < CONFIG.get("checks_grace_min", 3) * 60:
                # UNKNOWN (GitHub has not computed it yet) or missing: a conflict may still show, and a
                # conflicting PR must go back before a reviewer starts. Read again next pass.
                return
            # A review reads the diff, not the checks' result; only the merge needs green (#158).
            # A check that turns red meanwhile goes back to the worker after the approval.
            self.checks_wait.pop(issue)
            w["starting"] = True
            record(self.milestone, "checks_waited", issue, pr=w["pr"], minutes=round((time.time() - w["since"]) / 60, 1),
                   status="review during checks")
            self.spawn_reviewer(issue, w["pr"], extra=REVIEW_DURING_CHECKS)
            return
        job = (contract_of(obj) or {}).get("test_job") if obj else None
        try:
            status, names = head_checks(head, [job] if job else None)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, ValueError) as e:
            log(f"#{issue}: could not read the checks of PR #{w['pr']}, trying again: {str(e)[:120]}")
            return
        waited = round((time.time() - w["since"]) / 60, 1)
        if status == "none" and time.time() - w["since"] < CONFIG.get("checks_grace_min", 3) * 60:
            return
        if status == "pending" and waited < CONFIG.get("merge_wait_min", 45):
            return
        self.checks_wait.pop(issue)
        w["starting"] = True        # from here on, an error belongs to the session being started
        if status == "red" and self.state.attempts.get(f"red-ci-{issue}", 0) < 3:
            self.state.attempts[f"red-ci-{issue}"] = self.state.attempts.get(f"red-ci-{issue}", 0) + 1
            where, line = first_failing_line(head)
            record(self.milestone, "checks_red", issue, pr=w["pr"], minutes=waited, check=where)
            log(f"#{issue}: checks red on PR #{w['pr']} ({', '.join(names[:3])}); back to the worker, no review round spent")
            obj = obj or Issue(issue, "", set(), "", "OPEN")
            # Not a failed attempt: the worker delivered a PR and CI found something.
            self.state.attempts[str(issue)] = max(0, self.state.attempts.get(str(issue), 1) - 1)
            self.spawn_worker(obj, extra=(
                f"CI is red on your PR #{w['pr']} ({', '.join(names[:3]) or 'a check'})"
                + (f"; the first failing line of `{where}`:\n\n```\n{line}\n```\n\n" if line else ". ")
                + "Read the job log (`gh pr checks` links it), fix the cause, push, and mark the PR ready again. "
                  "No review round was spent."))
            return
        # Green, none after the grace, a refused (billing) check the reviewer runs itself, red three
        # times, or still pending after merge_wait_min: the reviewer takes it from here, as before.
        record(self.milestone, "checks_waited", issue, pr=w["pr"], minutes=waited, status=status)
        self.spawn_reviewer(issue, w["pr"])

    def review_depth(self, issue: int, pr: int) -> str:
        """`short` for a small follow-up off every risky path, else `full`."""
        obj = self.issue_of(issue)
        if not obj:
            return "full"
        follow_up = bool(obj.labels & {"follow-up", "polish"}) or self.milestone == "polish" \
            or bool(re.search(r"From the review of PR #\d+|Follow-up of #\d+", obj.body or "", re.I))
        if not follow_up or "risky" in obj.labels:
            return "full"
        try:
            if self.risky_files(issue, pr) is not None:
                return "full"
            rows = gh_json("api", f"repos/{REPO}/pulls/{pr}/files?per_page=100")
        except Exception:  # noqa: BLE001
            return "full"
        gen = CONFIG.get("contract_generated") or []
        changed = sum((r.get("additions") or 0) + (r.get("deletions") or 0) for r in rows if isinstance(r, dict)
                      and not path_allowed(r.get("filename", ""), gen))
        return "short" if len(rows) < 100 and changed < SHORT_REVIEW_LINES else "full"

    def risky_files(self, issue: int, pr: int) -> list[str] | None:
        """The PR's files on a risky path; [] for a PR labelled `risky` with none; None if not risky."""
        import fnmatch
        cfg = CONFIG.get("council") or {}
        names = pr_files(pr)
        obj = self.issue_of(issue)
        # fnmatch's * crosses "/"; a pattern starting with **/ also matches at the top level.
        pats = [p for pat in cfg.get("risky_paths") or [] for p in ([pat, pat[3:]] if pat.startswith("**/") else [pat])]
        risky = [n for n in names if any(fnmatch.fnmatch(n, pat) for pat in pats)]
        by_contract = bool(obj) and (contract_of(obj) or {}).get("risk") == "council"
        return risky if risky or by_contract or (obj and "risky" in obj.labels) else None

    def start_council(self, issue: int, pr: int) -> None:
        """Ask the council about a risky PR, once, in the background. It takes 15 minutes or more
        on a real diff, so nobody waits for it: the reviewer reads the verdict if it is there."""
        if not (CONFIG.get("council") or {}).get("risky_merge") or pr in self.councils:
            return
        try:
            risky = self.risky_files(issue, pr)
            if risky is None:
                return
            bodies = [c.get("body") or "" for c in gh_json("api", f"repos/{REPO}/issues/{pr}/comments?per_page=100")]
            if any(b.startswith("**Council:") for b in bodies):
                return
            ensure_build_dir()
            issue_file, diff_file = BUILD_DIR / f"council-issue-{pr}.md", BUILD_DIR / f"council-pr-{pr}.diff"
            out = BUILD_DIR / f"council-pr-{pr}.md"
            out.unlink(missing_ok=True)
            posted_file(out).unlink(missing_ok=True)
            for stale in BUILD_DIR.glob(f".council-pr-{pr}.md.*.tmp"):   # left by a council.py that was killed
                stale.unlink(missing_ok=True)
            obj = self.issue_of(issue)
            issue_file.write_text(obj.body if obj else "")
            try:
                diff = gh("pr", "diff", str(pr))
            except subprocess.CalledProcessError:   # GitHub refuses very large diffs
                sh(["git", "fetch", "origin"])
                diff = sh(["git", "diff", f"origin/{INTEGRATION}...origin/issue-{issue}", "--", *risky]).stdout
            context_file = BUILD_DIR / f"council-context-{pr}.md"
            context_file.write_text(self.council_context(issue, pr, risky, obj))
            # The council reads at most 150 000 characters of all files together: the diff gets what is left.
            room = 150_000 - len(context_file.read_text()) - len(issue_file.read_text()) - 2_000
            diff_file.write_text(risky_diff(diff, risky, limit=max(20_000, room)))
            proc = subprocess.Popen([sys.executable, "scripts/council.py", "--purpose", "merge", "--out", str(out),
                                     "--file", str(context_file), "--file", str(issue_file), "--file", str(diff_file)],
                                    cwd=ROOT, env=session_env(),
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    start_new_session=True)     # its own group: kill_tree ends it like a worker
        except Exception as e:  # noqa: BLE001 — advisory: the build goes on without it
            log(f"PR #{pr}: could not ask the council: {e}")
            return
        log(f"PR #{pr}: asked the council (pid {proc.pid})")
        self.councils[pr] = {"proc": proc, "issue": issue, "out": out}

    def council_context(self, issue: int, pr: int, risky: list[str], obj: Issue | None) -> str:
        """What the council cannot see in a diff: where the PR lands, what it depends on and whether
        that is merged already, what else it changes, and which tests it touches."""
        names = pr_files(pr)
        head = sh(["git", "rev-parse", "--short", f"origin/{INTEGRATION}"], check=False).stdout.strip()
        deps = []
        for b in sorted(obj.blockers if obj else ()):
            try:
                row = gh_json("issue", "view", str(b), "--json", "state,title")
                pr_b = pr_for(f"issue-{b}") if row.get("state", "").upper() == "CLOSED" else None
                state = ("merged, already on " + INTEGRATION if pr_b and pr_b["state"].upper() == "MERGED"
                         else "closed without a merged PR (split, or closed by hand)" if row.get("state", "").upper() == "CLOSED"
                         else "NOT merged yet")
                deps.append(f"- #{b} {row.get('title', '')}: {state}")
            except Exception:  # noqa: BLE001
                deps.append(f"- #{b}: state unknown")
        tests = [n for n in names if re.search(r"(^|/)(tests?|spec|__tests__)/|(^|/)test_|_test\.|\.test\.|\.spec\.", n)]
        other = [n for n in names if n not in risky]
        boxes = done_boxes(obj.body or "") if obj else []
        prd = prd_of(self.milestone)
        prd_text = ""
        if prd:
            try:
                prd_text = prd_excerpt(prd.read_text(errors="replace"), issue)
            except OSError:
                prd_text = ""
        base = []       # what the risky files say on the base branch: is a finding new, or older than the PR?
        room = 30_000
        for k_, n in enumerate(risky[:10]):
            base += [f"### {n}"]
            if sh(["git", "cat-file", "-e", f"origin/{INTEGRATION}:{n}"], check=False).returncode != 0:
                base += ["(new in this PR: not on the base branch)", ""]
                continue
            shown = subprocess.run(["git", "show", f"origin/{INTEGRATION}:{n}"], cwd=ROOT, capture_output=True, check=False)
            if shown.returncode != 0:
                base += ["(on the base branch, but unreadable here)", ""]
                continue
            if b"\0" in shown.stdout:
                base += ["(binary file on the base branch: not shown)", ""]
                continue
            text_ = shown.stdout.decode("utf-8", errors="replace")
            if not text_.strip():
                base += ["(empty file on the base branch)", ""]
                continue
            numbered = "\n".join(f"{i}: {line}" for i, line in enumerate(text_.splitlines(), 1))
            fit = numbered[:max(0, room)]
            room -= len(fit)
            base += ["```", fit, "```", ""]
            if len(fit) < len(numbered):
                base += [f"[… cut: {len(numbered) - len(fit)} more characters of this file]", ""]
            if room <= 0:
                if k_ + 1 < min(len(risky), 10):
                    base += [f"[… not shown, no room left: {', '.join(risky[k_ + 1:10])}]", ""]
                break
        if len(risky) > 10:
            base += [f"[… {len(risky) - 10} more risky files not shown: {', '.join(risky[10:])}]", ""]
        return "\n".join([
            f"# Context of PR #{pr} (issue #{issue})", "",
            f"It merges into `{INTEGRATION}` at {head or 'its current head'}. Everything this context lists as merged "
            "is on that branch already: do not report it as missing.", "",
            "## Done when (the issue's acceptance boxes, verbatim)", *([f"- {b_}" for b_ in boxes] or ["- (none in the issue)"]), "",
            "A fix that contradicts one of these boxes conflicts with the issue: say so for the reviewer, never BLOCK on it.", "",
            "## Depends on (`Blocked by:`)", *(deps or ["- nothing"]), "",
            f"## Files changed outside the risky paths ({len(other)})", *([f"- {n}" for n in other[:100]] or ["- none"]), "",
            f"## Test files touched ({len(tests)})", *([f"- {n}" for n in tests[:100]] or ["- none"]), "",
            f"## The risky files on `{INTEGRATION}` before this PR (numbered)",
            "A finding about behaviour these already show predates the PR: non-blocking by default; cite the base line.", "",
            *(base or ["(none)"]), "",
            f"## PRD ({prd.relative_to(ROOT) if prd else 'none found'})", prd_text or "(none)", ""])

    def process_councils(self) -> None:
        for pr, c in list(self.councils.items()):
            code = c["proc"].poll()
            if code is None:
                continue
            try:
                self.finish_council(pr, c, code)
                del self.councils[pr]
            except Exception as e:  # noqa: BLE001 — advisory, but the answer took 15 minutes: try again
                c["tries"] = c.get("tries", 0) + 1
                log(f"PR #{pr}: could not post the council's verdict (try {c['tries']}): {e}")
                if c["tries"] >= 5:
                    del self.councils[pr]

    def finish_council(self, pr: int, c: dict, code: int) -> None:
        issue, out = c["issue"], c["out"]
        text = out.read_text() if out.exists() else ""
        m = re.match(r"\*\*Council: (APPROVE|BLOCK)\b", text)
        if code != 0 or not m:
            # A check held back at the merge (council_pending) runs once this call is gone.
            log(f"PR #{pr}: the council gave no verdict (exit {code})")
            return
        verdict = m.group(1)
        # First the owner, so a GitHub failure below cannot swallow a late BLOCK.
        if issue in self.state.merged and not c.get("settled"):
            record(self.milestone, "council_merge", issue, pr=pr, verdict=verdict, late=True)
            if verdict == "BLOCK":
                push(f"{REPO}: council BLOCK after merge", f"PR #{pr} merged without the verdict and the council says BLOCK.")
            c["settled"] = True
            self.state.council_pending = [p for p in self.state.council_pending if p[1] != pr]
            self.state.save()
        if not c.get("posted"):
            out.write_text(redact(text))
            gh("pr", "comment", str(pr), "--body-file", str(out))
            c["posted"] = True
            log(f"PR #{pr}: council says {verdict}")
        # A BLOCK on an approved, unmerged PR is handled by try_merge, from what is on GitHub.
        if issue in self.state.merged and verdict == "BLOCK" and not c.get("filed"):
            gh("issue", "create", "--title", f"Council BLOCK on merged PR #{pr}", "--label", "bug,P1",
               "--body", redact(f"The council answered after PR #{pr} (issue #{issue}) merged. Read it before `/ship`.\n\n{text}"))
            c["filed"] = True
        # Handled for good: a later held-back check must not restore it and post it again.
        try:
            os.replace(out, posted_file(out))
        except OSError as e:
            log(f"PR #{pr}: could not set the council's verdict file aside: {e}")

    def council_check(self, issue: int, pr: int, strict: bool = False) -> None:
        """A merged PR on a risky path should carry a council verdict. It does not hold the merge
        (the reviewer decides); it makes a merge without one visible. `strict`: a failed read
        raises, so a held-back check is retried instead of dropped."""
        cfg = CONFIG.get("council") or {}
        if not cfg.get("risky_merge"):
            return
        if pr in self.councils:
            # Still answering, or answered and not yet handled: its verdict decides. Saved, so
            # that without one this runs once the call is gone, even after a restart.
            if [issue, pr] not in self.state.council_pending:
                self.state.council_pending.append([issue, pr])
                self.state.save()
            log(f"PR #{pr}: merged while the council is still answering")
            return
        try:
            risky = self.risky_files(issue, pr)
            if risky is None:
                return
            bodies = [c.get("body") or "" for c in gh_json("api", f"repos/{REPO}/issues/{pr}/comments?per_page=100")]
        except Exception as e:  # noqa: BLE001 — a check, never a reason to stop
            if strict:
                raise
            # Held back, not dropped: the pending retry covers a failed read.
            if [issue, pr] not in self.state.council_pending:
                self.state.council_pending.append([issue, pr])
                self.state.save()
            log(f"PR #{pr}: council check could not read GitHub, held back for a retry: {e}")
            return
        verdict = next((m_.group(1) for m_ in (re.match(r"\*\*Council: (APPROVE|BLOCK)\b", b) for b in bodies) if m_), None)
        if verdict:
            record(self.milestone, "council_merge", issue, pr=pr, verdict=verdict)
            return
        log(f"#{issue}: PR #{pr} touched risky paths and merged without a council verdict")
        comment(self.tracking, f"⚠ PR #{pr} (issue #{issue}) touched risky paths ({', '.join(risky[:5]) or 'label `risky`'}) "
                               "and was merged without a council verdict. Worth a look before `/ship`.")
        record(self.milestone, "council_missed", issue, pr=pr, files=risky[:5])    # after the comment: a retry records once
        push(f"{REPO}: merged without a council verdict", f"PR #{pr} (issue #{issue}) touched risky paths: {', '.join(risky[:5]) or 'label risky'}")

    def settle_pending_councils(self) -> None:
        """Run the council checks held back at a merge whose council call is gone: answered
        without a verdict, given up, or lost to a restart. One with a verdict was dropped when
        the verdict came."""
        for issue, pr in list(self.state.council_pending):
            if pr in self.councils:
                continue
            out = BUILD_DIR / f"council-pr-{pr}.md"
            try:
                answer = ""
                try:        # its own try: an unreadable file is not a GitHub failure; the check below decides
                    answer = out.read_text() if out.exists() else ""
                except (OSError, UnicodeDecodeError) as e:
                    log(f"PR #{pr}: the council's verdict file is unreadable ({e}); checking the merge instead")
                if re.match(r"\*\*Council: (APPROVE|BLOCK)\b", answer):
                    # Answered, but the dispatcher stopped before it handled the answer: handle it
                    # as a call that just ended, with the same retries.
                    self.councils[pr] = {"proc": _Answered(), "issue": issue, "out": out}
                    continue
                self.council_check(issue, pr, strict=True)
            except Exception as e:  # noqa: BLE001 — the flag is retried on the next passes
                self.flag_tries[pr] = self.flag_tries.get(pr, 0) + 1
                log(f"PR #{pr}: could not check the merge for a council verdict (try {self.flag_tries[pr]}): {e}")
                if self.flag_tries[pr] < 5:
                    continue
                push(f"{REPO}: council check gave up", f"PR #{pr} (issue #{issue}) merged while the council answered, "
                                                       f"and checking it for a verdict failed 5 times: {e}")
            self.state.council_pending = [p for p in self.state.council_pending if p != [issue, pr]]
            self.state.save()

    def set_pr_milestone(self, pr: int) -> None:
        """The reviewer requires the issue to be in the PR's milestone. Workers rarely set it, and
        `gh pr edit --milestone` fails in these sessions, so nearly every PR came back once for
        that alone (sekond/todo v2: 16 of 18 first rounds). Pull requests are issues in the REST
        API; set it here, before the reviewer looks."""
        try:
            rows = gh_json("api", f"repos/{REPO}/milestones?state=all&per_page=100")
            number = next((m["number"] for m in rows if m.get("title") == self.milestone), None)
            if number:
                sh(["gh", "api", "-X", "PATCH", f"repos/{REPO}/issues/{pr}", "-F", f"milestone={number}"], check=False)
        except Exception as e:  # noqa: BLE001 — metadata; the reviewer can still set it
            log(f"PR #{pr}: could not set the milestone: {e}")

    def demo(self) -> str | None:
        """When a milestone completes: a short session starts the app, screenshots each Done-when
        outcome and writes a comment; posted on the tracking issue. Returns its URL anchor."""
        if not CONFIG.get("demo", True) or not CONFIG.get("try_it") or self.once:
            return None
        try:
            cwd = worktree("demo", f"demo-{int(time.time())}", create_branch=True)
        except Exception as e:  # noqa: BLE001
            log(f"demo skipped: {e}")
            return None
        out = cwd / "demo-comment.md"
        branch = sh(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=cwd, check=False).stdout.strip()
        cmd = claude_cmd(f"/demo {self.milestone}", CONFIG["worker_model"], stream=False)
        try:
            proc = run_group(cmd, cwd=cwd, env=session_env(self.milestone_needs()), timeout=CONFIG.get("demo_timeout_min", 20) * 60, tick=self.watchdog)
            text = out.read_text() if out.exists() else ""
            if not text.strip():
                log(f"demo produced no comment: {(proc.stdout or '').strip().splitlines()[-1:] or ['no output']}")
                return None
            cid = comment(self.tracking, text)
            record(self.milestone, "demo", None, ok=True)
            log("demo posted")
            return f"https://github.com/{REPO}/issues/{self.tracking}#issuecomment-{cid}" if cid else None
        except subprocess.TimeoutExpired:
            log("demo timed out")
            return None
        finally:
            drop_worktree("demo")
            if branch.startswith("demo-"):
                sh(["git", "branch", "-D", branch], check=False)

    def end_notice(self, issues: list, demo_url: str | None = None) -> None:
        """One notifying comment when a milestone ends, and a push when `notify_url` is set. The
        merge and park one-liners say nothing about the end; without this the owner learns it
        only by looking. `progress_notify: none` silences both."""
        if CONFIG.get("progress_notify", "merges") == "none":
            return
        merged, parked = len(self.state.merged), len(self.state.parked)
        waiting = [i for i in issues if i.state == "OPEN" and str(i.number) not in self.state.parked]
        later = self.roadmap[self.roadmap.index(self.milestone) + 1:] if self.milestone in self.roadmap else []
        # The milestones after this one whose open issues all wait on another milestone (this
        # one's parks, usually): said here, once, instead of an empty start and digest each.
        held_later: list[tuple[str, str]] = []
        start_next = None
        for x in later:
            st = State.load(x)
            if st.finished or st.stopped:
                continue
            if under_way(st):
                start_next = x
                break
            try:
                wait = milestone_wait(x)
            except Exception as e:  # noqa: BLE001
                log(f"could not check what `{x}` waits on: {str(e)[:120]}")
                wait = {}
            if not wait:
                start_next = x
                break
            held_later.append((x, wait_text(wait)))
        nxt = (f"Next: `{start_next}` starts." if start_next
               else "" if held_later else "Next: plan the next milestone with /build.")
        if parked or waiting:
            problems = ([f"{parked} parked"] if parked else []) + ([f"{len(waiting)} waiting"] if waiting else [])
            line = f"⏸ `{self.milestone}` ended: {merged} merged, {', '.join(problems)}. Unpark with the `ready` label to resume."
            title = f"{REPO}: {self.milestone} needs you"
        else:
            line = f"🏁 `{self.milestone}` complete: {merged} merged, 0 parked." + (f" {nxt}" if nxt else "")
            title = f"{REPO}: {self.milestone} complete"
        if merged and CONFIG.get("try_it"):
            line += f" Try it: `{CONFIG['try_it']}`."
        if demo_url:
            line += f" Screenshots: {demo_url}"
        if not (parked or waiting):
            line += " Release it: `/ship`."
        if held_later:
            line += " Not started, every open issue waits: " + "; ".join(f"`{x}` on {t}" for x, t in held_later) + "."
        comment(self.tracking, line)
        push(title, line)
        for x, t in held_later:
            st = State.load(x)
            st.waiting_on = st.wait_told = t
            st.save()

    def beat(self, passed: bool = False) -> None:
        """.build/heartbeat.json for `build.py health`: when this process last showed life (every
        pass, and from the watchdog during long calls) and when it last completed a pass."""
        if self.retro_only:
            return
        now = time.time()
        if passed:
            self.last_pass = now
        elif now - self.beat_written < 10:
            return
        self.beat_written = now
        write_json(HEARTBEAT_FILE, {"t": now, "pass": self.last_pass, "pid": os.getpid(), "milestone": self.milestone})

    def board(self, force: bool = False) -> None:
        """One comment on the tracking issue, edited in place: the state of every issue, the
        live workers, the task manager's decisions. Edits do not notify, so it can be kept
        current all the time."""
        now = time.time()
        if not force and now - self.state.board_updated < CONFIG.get("board_seconds", 60):
            return
        self.state.board_updated = now
        try:
            issues = sorted(milestone_issues(self.milestone), key=lambda i: i.number)
        except subprocess.CalledProcessError:
            return
        live = {r.issue: r for r in self.runs}
        closed = {i.number for i in issues if i.state == "CLOSED"}
        by_number = {i.number: i for i in issues}
        rows, snap = [], []
        for i in issues:
            n = str(i.number)
            since = None
            if i.state == "CLOSED":
                state = "merged ✓" if i.number in self.state.merged else "closed"
            elif n in self.state.parked:
                state = "parked ⏸ — " + self.state.parked[n].splitlines()[0][:80].replace("|", "/")
            elif i.number in self.approved:
                state = "approved, waiting for its checks"
                since = self.approved[i.number].get("since")
            elif i.number in self.review_queue:
                state = "ready, waiting for a reviewer slot"
            elif i.number in live:
                r = live[i.number]
                mins = int((now - r.started) / 60)
                since = r.started
                if r.kind == "worker":
                    last = f", last: {r.tool_calls[-1][1]} {r.tool_calls[-1][2][:40]}" if r.tool_calls else ""
                    state = f"worker · {mins} min · attempt {self.state.attempts.get(n, 1)}{last}"
                else:
                    state = f"reviewer · {mins} min · round {self.state.review_rounds.get(n, 0) + 1}"
            elif i.number in self.checks_wait:
                state = "ready, waiting for its checks"
                since = self.checks_wait[i.number].get("since")
            elif "in-review" in i.labels:
                state = "in review"
            elif "blocked" in i.labels:
                state = "asking"
            else:
                waiting = sorted(i.blockers - closed)
                beside = sorted(n for n in self.held() if n in i.serialise_with
                                or i.number in getattr(by_number.get(n), "serialise_with", ()))
                state = (f"queued, blocked by {', '.join(f'#{b}' for b in waiting)}" if waiting
                         else f"queued, serialised with {', '.join(f'#{b}' for b in beside)}" if beside else "queued")
            rows.append(f"| #{i.number} | {i.title.replace('|', '/')[:60]} | {', '.join(sorted(i.areas)) or '-'} | {state} |")
            # The status record carries the dispatcher's own words only: no tool call of a session.
            own = (f"parked ({park_cause(self.state.parked[n])})" if n in self.state.parked and i.state != "CLOSED"
                   else re.sub(r", last: .*$", "", state))
            snap.append({"issue": i.number, "title": i.title[:80], "state": own[:120],
                         "since": round(since) if since else None})
        roadmap = roadmap_line(self.roadmap, self.milestone)
        lines = [f"### Progress — {dt.datetime.now():%Y-%m-%d %H:%M}",
                 *( ["", f"**Roadmap** {roadmap}"] if len(self.roadmap) > 1 else [] ),
                 "", f"**{len(self.state.merged)} merged · {len(live)} running · {len(self.state.parked)} parked · "
                     f"{sum(1 for i in issues if i.state == 'OPEN') - len(live) - len(self.state.parked)} waiting** · "
                     f"{len(self.runs)} of {CONFIG.get('host_sessions') or 'unlimited'} session slots · started {self.state.started[11:16]}"
                     + (f" · paused until {self.state.paused_until[11:16]}" if self.state.paused_until else ""),
                 "", "| # | Issue | Area | State |", "|---|---|---|---|", *rows]
        if self.state.events:
            lines += ["", "**Task manager**"] + [f"- {e}" for e in self.state.events[-8:]]
        resumes = []
        if self.state.tm_session:
            resumes.append(f"- task manager: `claude --resume {self.state.tm_session}` (ask it why it decided something)")
        for r in self.runs:
            if r.session_id:
                resumes.append(f"- #{r.issue} {r.kind}, live: `claude --resume {r.session_id}`")
        for n, lst in sorted(self.state.sessions.items(), key=lambda kv: int(kv[0])):
            kind, sid = lst[-1]
            if not any(r.issue == int(n) and r.session_id == sid for r in self.runs):
                resumes.append(f"- #{n} last {kind}: `claude --resume {sid}`")
        if resumes:
            lines += ["", f"**Sessions** (run in `~/repos/{ROOT.name}` on the homeserver)"] + resumes[:12]
        alerts = (read_json(ALERTS_FILE, {}).get("open") or {}).values()
        if alerts:
            lines += ["", "**Health** (`scripts/build.py health`)"] + [
                f"- {'⚠' if a.get('severity') == 'critical' else '·'} {a.get('text', '')}"
                f" (since {dt.datetime.fromtimestamp(a.get('since', now)):%H:%M})" for a in alerts]
        lines += ["", "_Edited in place by the dispatcher; the digest follows when the build ends._"]
        waits = [{"issue": n, "pr": w.get("pr"), "head": w.get("head"), "since": w.get("since"), "stage": stage}
                 for stage, src in (("ready", self.checks_wait), ("approved", self.approved)) for n, w in src.items()
                 if w.get("head")]
        write_json(STATUS_FILE, {
            "t": now, "pid": os.getpid(), "milestone": self.milestone, "merged": len(self.state.merged),
            "parked": len(self.state.parked), "paused_until": self.state.paused_until, "issues": snap, "waits": waits,
            "sessions": [{"role": r.kind, "issue": r.issue, "minutes": int((now - r.started) / 60),
                          "cost": round(r.cost_total, 2)} for r in self.runs]})
        body = "\n".join(lines)
        if self.state.board_comment and edit_comment(self.state.board_comment, body):
            pass
        else:
            self.state.board_comment = comment(self.tracking, body)
        self.state.save()

    # ---- digest

    def blocked_by_parked(self, open_left: list[Issue], issues: dict[int, Issue]) -> list[str]:
        """Open issues whose `Blocked by` names a parked issue or one closed as not planned: they
        wait for a blocker that will not finish by itself (sekond/ship-kit#72)."""
        out = []
        for i in sorted(open_left, key=lambda x: x.number):
            bad = []
            for b in sorted(i.blockers):
                blocker = issues.get(b)
                if blocker is None:
                    try:
                        row = gh_json("issue", "view", str(b), "--json", "state,labels,stateReason")
                        blocker = Issue(b, "", {l["name"] for l in row.get("labels") or []}, "",
                                        row["state"].upper(), (row.get("stateReason") or "").upper())
                    except Exception:  # noqa: BLE001 — an unreadable blocker is not a finding
                        continue
                if blocker.state == "OPEN" and (str(b) in self.state.parked or "blocked" in blocker.labels):
                    bad.append(f"#{b} (parked)")
                elif blocker.state == "CLOSED" and blocker.reason == "NOT_PLANNED":
                    bad.append(f"#{b} (closed as not planned)")
            if bad:
                out.append(f"- #{i.number} waits on " + ", ".join(bad))
        return out

    def digest(self, headline: str, mechanical: bool = False) -> None:
        issues = {i.number: i for i in self.current_issues()}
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
        # An issue in no bucket (closed behind the dispatcher's back, a merge it has not counted)
        # is named, so it cannot vanish from the digest.
        unaccounted = [i for i in issues.values() if i.number not in self.state.merged
                       and str(i.number) not in self.state.parked and i not in open_left]
        if unaccounted:
            lines += ["", f"**Unaccounted ({len(unaccounted)})**"] + [
                f"- #{i.number} {i.title} — {i.state.lower()}"
                + (f", {i.reason.lower().replace('_', ' ')}" if i.reason else "")
                + (f", still labelled {'/'.join(sorted(i.labels & set(FLOW_LABELS)))}" if i.labels & set(FLOW_LABELS) else "")
                for i in sorted(unaccounted, key=lambda x: x.number)]
        stuck = self.blocked_by_parked(open_left, issues)
        if stuck:
            lines += ["", "**Blocked by a parked or closed issue**"] + stuck
        plan = council_plan_line(self.milestone)
        if plan:
            lines += ["", plan]
        if self.state.events:
            lines += ["", "**Task manager decisions**"] + [f"- {e}" for e in self.state.events[-15:]]
        lines += ["", f"Worker attempts: {sum(v for k, v in self.state.attempts.items() if k.isdigit())} · "
                      f"send-backs (reviewer and dispatcher checks): {sum(self.state.review_rounds.values())} · started {self.state.started}"]
        text = "\n".join(lines)
        same = [headline, sorted(self.state.merged), sorted(self.state.parked), sorted(i.number for i in open_left),
                sorted(i.number for i in unaccounted), stuck]
        if same == self.state.last_digest:
            log("digest unchanged since the last one; not posted")
            return
        if self.tm.enabled and not mechanical and not self.once:
            verdict, prose, _ = self.tm.ask("finished",
                "The build has ended; this is the mechanical digest. Rewrite it for the owner: keep every number and "
                "issue reference, add in two or three sentences what went well, what needed judgement and why, and "
                "what the owner should look at first. Output the digest text only, after VERDICT: DIGEST.\n\n" + text)
            if verdict == "DIGEST" and prose.strip():
                text = prose.strip()
        comment(self.tracking, text)
        self.state.last_digest = same       # only now: a failed post is tried again
        self.state.save()
        log("digest posted")

    def retro(self, ending: str = "") -> None:
        """Lessons learned, once per finished milestone: the mechanical numbers beside the
        previous milestone's, and from the task manager (who saw every event of the build) what
        cost the most and what to change. Proposals become issues labelled `retro`, never
        `ready`: the owner decides."""
        cfg = CONFIG.get("retro") or {}
        if not cfg.get("enabled", True) or self.once:
            return
        if (self.state.retro_at == len(self.state.merged) and not ending) or not read_events(self.milestone):
            return
        numbers = retro_report(self.milestone) + "\n\n" + retro_comparison(self.milestone) + "\n\n" \
            + github_counts(self.milestone) + "\n\n**Stats** (`scripts/build.py stats`)\n\n" + stats_text(stats(self.milestone))
        text = numbers
        kit = cfg.get("kit_repo") or ""
        # A session token reaches one repository, so proposals for the kit go through this process.
        relay = BUILD_DIR / "retro-kit.json"
        relay.unlink(missing_ok=True)
        kit_via_file = bool(kit and session_token())
        if self.tm.enabled:
            verdict, prose, _ = self.tm.ask("retro", timeout_min=(cfg.get("ended_timeout_min", 10) if ending else None), body=
                "The milestone has ended. Below are its numbers. Write the lessons learned for the owner: at most five, "
                "most costly first. Each one: what happened (with issue numbers and the number of minutes or rounds it "
                "cost), why (the cause, not the symptom), and one concrete proposal that would have prevented it. Say for "
                "each proposal where it belongs: **this repository** (CLAUDE.md, tests, areas, the PRD habit) or **the "
                "build system** (dispatcher, a skill, a default). Then say in one sentence what went well and should stay. "
                "For every critical health alert in the numbers, make one proposal that would have prevented it, or say "
                "in one sentence why none is needed. Compare with the previous milestone where the table shows one.\n\n"
                + (f"The build did not finish: {ending}. Say first why it ended that way.\n\n" if ending else "")

                + (f"File each proposal for this repository as an issue labelled `retro`, without `ready`, with "
                   f"`gh issue create --label retro`. You cannot reach `{kit}`: write the proposals for the build system "
                   f"to `{relay}` as a JSON list of {{\"title\": ..., \"body\": ...}}; the dispatcher files them. Name what "
                   "you filed in your text.\n\n" if kit_via_file and cfg.get("file_issues", True) else
                   f"File each proposal as an issue labelled `retro`, without `ready`: for this repository with "
                   f"`gh issue create --label retro`; for the build system in `{kit}` with `gh issue create -R {kit} --label retro`, "
                   f"after `gh issue list -R {kit} --label retro --state open` — if one already covers it, add a comment "
                   f"there (`seen again in {REPO}, {self.milestone}: <numbers>`) instead of a new issue. Name the issue "
                   "numbers in your text.\n\n" if cfg.get("file_issues", True) else "Do not file issues; list the proposals only.\n\n")
                + "Quote numbers only from the tables below, as they stand: they are computed by the dispatcher "
                  "(costs are per-call deltas of the sessions' running totals). Never add up costs or minutes from logs "
                  "yourself.\n\nAnswer with VERDICT: RETRO on its own line, then the lessons.\n\n" + numbers)
            if verdict == "RETRO" and prose.strip():
                text = numbers + "\n**Lessons learned**\n\n" + prose.strip()
        if kit_via_file and relay.exists():
            self.file_kit_proposals(kit, relay)
        comment(self.tracking, f"### Retro — {self.milestone}" + (f" (ended: {ending})" if ending else "") + f"\n\n{text}")
        (BUILD_DIR / f"retro-{re.sub(r'[^A-Za-z0-9._-]+', '_', self.milestone)}.md").write_text(text + "\n")
        fresh = State.load(self.milestone)    # what changed on disk meanwhile stays
        if not ending:      # `retro_end` marks an ending: a later finish with no new merge still gets its retro
            fresh.retro_at = len(fresh.merged)
        fresh.save()
        self.state = self.tm.state = fresh
        log("retro posted")
        filed = sorted(set(re.findall(r"(?:\b[\w.-]+/[\w.-]+)?#\d+", text.split("**Lessons learned**", 1)[-1])))[:20] \
            if "**Lessons learned**" in text else []
        monitor("retro", f"retro of `{self.milestone}` posted" + (f" (ended: {ending})" if ending else ""),
                milestone=self.milestone, url=f"https://github.com/{REPO}/issues/{self.tracking}", refs=filed or None)

    def file_kit_proposals(self, kit: str, relay: Path) -> None:
        try:
            proposals = json.loads(relay.read_text())
            known = {i["title"] for i in gh_json("issue", "list", "-R", kit, "--label", "retro", "--state", "open",
                                                 "--limit", "200", "--json", "title")}
            for p in proposals:
                if p.get("title") and p["title"] not in known:
                    gh("issue", "create", "-R", kit, "--label", "retro", "--title", redact(p["title"]),
                       "--body", redact(p.get("body") or "") + f"\n\nFrom the retro of `{self.milestone}` in {REPO}.")
        except Exception as e:  # noqa: BLE001 — a retro must never keep a milestone open
            log(f"could not file the retro's proposals in {kit}: {e}")

    # ---- main loop

    def tick(self) -> bool:
        """One pass. Returns False when the build is finished or stopped."""
        if self.state.stopped:
            return False
        if self.state.paused_until:
            if dt.datetime.now() < dt.datetime.fromisoformat(self.state.paused_until):
                self.board()        # throttled; keeps the status record (and its pause) current
                return True
            self.state.paused_until = None
            self.state.save()
            log("pause over; resuming")

        publish_sessions(len(self.runs))
        for run in list(self.runs):
            ingest(run)
            code = run.proc.poll()
            if code is None and run.timed_out():
                kill_tree(run.proc)
                run.proc.wait()
                run.expired = True
                log(f"{run.kind} for #{run.issue} timed out")
                code = 124
            if run.expired and code is not None:
                code = 124
            if code is None:
                continue
            ingest(run)
            self.end_run(run, code)
            end_orphans(run.proc)    # a dev server or browser the session left behind
            reset = hit_usage_limit(run, code)
            if reset:
                # A session that did real work before the limit counts: three in a row and the
                # issue parks, so a misread error cannot refund attempts forever. One that hit
                # the limit at once does not, or a weekly limit would park everything.
                key = f"limit-{run.issue}"
                if run.tool_calls:
                    self.state.attempts[key] = self.state.attempts.get(key, 0) + 1
                if self.state.attempts.get(key, 0) >= 3:
                    self.state.attempts.pop(key)
                    self.park(run.issue, f"Three sessions in a row ended on a usage-limit error after doing work: {reset}")
                    continue
                self.state.attempts[str(run.issue)] = max(0, self.state.attempts.get(str(run.issue), 1) - 1)
                self.pause(reset)
                return True
            self.state.attempts.pop(f"limit-{run.issue}", None)
            if hit_disk_full(run, code) and not self.delivered(run):
                # Capped like a limit: a failing test that names ENOSPC reads the same.
                key = f"disk-{run.issue}"
                self.state.attempts[key] = self.state.attempts.get(key, 0) + 1
                if self.state.attempts[key] >= 3 and not low_disk():
                    self.state.attempts.pop(key)
                    self.park(run.issue, "Three sessions in a row reported a full disk, but the disk has room. See the session logs.")
                    continue
                self.state.attempts[str(run.issue)] = max(0, self.state.attempts.get(str(run.issue), 1) - 1)
                if run.kind == "worker":
                    set_flow_label(run.issue, "ready")
                self.pause_disk(low_disk() or f"{run.kind} for #{run.issue} failed with a disk-full error")
                return True
            self.state.attempts.pop(f"disk-{run.issue}", None)
            if self.state.disk_low:   # a session ran without a disk error: the episode is over
                self.state.disk_low = False
                self.state.save()
                log("disk space back; sessions run again")
            if self.state.limit_notified:
                self.state.limit_notified = False
                self.state.save()
            try:
                {"worker": self.finish_worker, "reviewer": self.finish_reviewer, "agree": self.finish_agreement}[run.kind](run, code)
            except Exception as e:  # noqa: BLE001 — one issue's trouble must not end the build
                self.failed_step(run.issue, f"handling the {run.kind}'s result", e)
            if self.state.stopped:
                return False
            if self.state.paused_until:
                return True     # a pause ended every session: nothing left to walk through

        self.process_councils()
        self.settle_pending_councils()
        if self.state.verify_owed:
            if time.time() < self.verify_retry_at:
                return True
            try:
                self.run_owed_verify()
            except (subprocess.CalledProcessError, OSError) as e:
                now = time.time()
                self.state.verify_failing_since = self.state.verify_failing_since or now
                self.state.save()
                failing = (now - self.state.verify_failing_since) / 60
                log(f"could not verify {INTEGRATION} for {failing:.0f} min: {e!r}")
                # As patient as a merge is with GitHub, then stop and say so.
                if failing > CONFIG.get("verify_retry_min", 45):
                    detail = (getattr(e, "stderr", "") or "")[-800:]
                    push(f"{REPO}: build stopped", f"`{INTEGRATION}` could not be verified: {e!r}")
                    self.stop(f"`{INTEGRATION}` could not be verified for {failing:.0f} minutes: {e!r}\n\n```\n{detail}\n```")
                    return False
                self.verify_retry_at = now + min(300, CONFIG["poll_seconds"] * 4)
                return True
            if self.state.stopped:
                return False
            if self.state.paused_until:
                return True
        self.process_approved()
        if self.state.stopped:
            return False
        if self.state.verify_owed and not self.state.paused_until:
            return True     # a merge above could not be verified: nothing new starts on it yet
        if not self.state.paused_until:
            self.start_queued_reviewers()
        if self.state.paused_until:
            return True

        issues = self.current_issues()
        self.watch(issues)
        self.reconcile(issues)
        if self.state.stopped:
            return False
        if self.state.paused_until:
            return True
        issues = self.current_issues()      # reconcile may have recorded merges and filed a P0
        where = low_disk()
        if where:
            self.pause_disk(where)
            return True
        if not self.runs and not self.approved and not self.councils and not self.review_queue and not self.checks_wait:
            self.state.save()
            self_upgrade()          # only with nothing live: a re-exec would orphan running sessions
        try:
            self.advance_rules_pr()
        except Exception as e:  # noqa: BLE001
            log(f"rules PR check failed: {str(e)[:200]}")
        troubled = False
        try:
            troubled = self.advance_check_waits()
        except Exception as e:  # noqa: BLE001
            log(f"checks wait failed: {str(e)[:200]}")
            troubled = True
        spawned = False
        held = not self.build_contract_ok()
        for issue in ([] if held else self.dispatchable(issues)[: max(0, self.worker_slots())]):
            try:
                if self.needs_agreement(issue):
                    self.spawn_agreement(issue)
                else:
                    self.spawn_worker(issue, extra=self.pending_extra.pop(issue.number, ""))
                spawned = spawned or any(r.issue == issue.number for r in self.runs)
            except Exception as e:  # noqa: BLE001
                self.failed_step(issue.number, "spawning its worker", e)
        try:
            self.board(force=spawned)
        except Exception as e:  # noqa: BLE001
            log(f"board update failed: {e}")
        if held and any(i.state == "OPEN" and str(i.number) not in self.state.parked for i in issues):
            return True     # waiting for the owner's go: not finished while there is work left

        if (not self.runs and not self.approved and not self.councils and not self.state.council_pending
                and not self.review_queue and not self.checks_wait and not self.dispatchable(issues) and not self.busy_branches
                and not troubled):
            open_left = [i for i in issues if i.state == "OPEN" and str(i.number) not in self.state.parked]
            if open_left:
                self.digest(f"Finished this pass: {len(open_left)} issue(s) still open but not dispatchable "
                            "(blocked by a parked issue, or missing the `ready` label).")
            else:
                self.digest("**Finished.** Every issue of the milestone is merged or parked.")
            self.state.finished = True
            self.state.save()
            self.board(force=True)
            monitor("finished", f"`{self.milestone}` finished: {len(self.state.merged)} merged, {len(self.state.parked)} parked",
                    milestone=self.milestone, url=f"https://github.com/{REPO}/issues/{self.tracking}",
                    waits_owner=bool(self.state.parked) or None)
            try:
                self.retro()
            except Exception as e:  # noqa: BLE001 — a retro must never keep a milestone open
                log(f"retro failed: {e}")
            try:
                prune_logs()
            except Exception as e:  # noqa: BLE001 — housekeeping must never keep a milestone open
                log(f"pruning old logs failed: {e}")
            demo_url = None
            if not open_left and not self.state.parked:
                try:
                    demo_url = self.demo()
                except Exception as e:  # noqa: BLE001
                    log(f"demo failed: {e}")
            self.end_notice(issues, demo_url)
            self.complete()
            return False
        return True

    def complete(self) -> None:
        """A milestone with every issue merged: close its tracking issue and the milestone, so
        the milestones page shows it as done."""
        open_left = [i for i in self.current_issues() if i.state == "OPEN"]
        if open_left or self.state.parked:
            return
        gh("issue", "close", str(self.tracking), "--comment", f"Milestone `{self.milestone}` complete.", check=False)
        rows = gh_json("api", f"repos/{REPO}/milestones?state=all&per_page=100")
        number = next((m["number"] for m in rows if m.get("title") == self.milestone), None)
        if number:
            sh(["gh", "api", "-X", "PATCH", f"repos/{REPO}/milestones/{number}", "-f", "state=closed"], check=False)
        log(f"milestone `{self.milestone}` complete and closed")

    def run(self) -> int:
        if self.state.stopped:
            log(f"build of `{self.milestone}` was stopped: {self.state.stopped.splitlines()[0]} — `start` to resume")
            return 0
        if self.state.finished:
            # A permanent service unit starts this at boot; after the end there is nothing to
            # do, and a second digest would only be noise — unless an issue could start now
            # (unparked, a new follow-up, `ready` added later, its blocker closed).
            ready = dispatchable_now(milestone_issues(self.milestone))
            if not ready:
                log(f"build of `{self.milestone}` already finished; nothing to do")
                return 0
            log(f"build of `{self.milestone}` had finished; {len(ready)} issue(s) ready again, resuming")
            self.state.finished = False
            if self.state.tm_session:     # a fresh task-manager session, with what it decided carried
                self.state.tm_carry = carried_summary(self.state)
                self.state.tm_session = None
            self.state.save()
        if privileged_group():
            log(f"warning: this dispatcher runs as a privileged user ({privileged_group()}); its sessions have those "
                "rights. Builds are meant to run as the build user (build.start: autostart).")
            if not self.state.privileged_noted:
                try:
                    comment(self.tracking, f"⚠ This build runs as a privileged user ({privileged_group()}), so its "
                                           "sessions have those rights (Docker is root on most machines). "
                                           "Builds are meant to run as the build user: see `build.start: autostart`.")
                    self.state.privileged_noted = True
                    self.state.save()
                except Exception as e:  # noqa: BLE001
                    log(f"could not comment on the tracking issue: {e}")
        log(f"build of `{self.milestone}` — workers={CONFIG['workers']} area_exclusive={CONFIG['area_exclusive']} "
            f"task_manager={'on' if self.tm.enabled else 'off'}")
        self.beat(passed=True)      # before the first pass: health must not read a dead one's heartbeat
        while self.tick():
            self.beat(passed=True)
            if self.once and not self.runs and not self.approved and not self.councils and not self.review_queue and not self.checks_wait:
                break
            time.sleep(CONFIG["poll_seconds"])
        self.end_councils()
        return 0    # a stopped build is a finished process: `start` resumes it, a restart cannot


def posted_file(out: Path) -> Path:
    """Where a council verdict file goes once its verdict is posted: never read as an answer."""
    return out.with_name(out.name + ".posted")


class _Answered:
    """Stands in for a council call that ended before a restart; its answer is on disk."""
    pid = 0

    def poll(self) -> int:
        return 0


SELF = Path(__file__).resolve()
SELF_TEXT = SELF.read_text() if SELF.exists() else ""
LOCK = None                 # the open .build/lock of a running dispatcher (handed on by self_upgrade)


def self_upgrade() -> None:
    """A kit update rewrote scripts/build.py while this dispatcher ran. Between sessions (nothing
    live), re-execute the new version in place: same arguments, state on disk and on GitHub, so
    nothing is lost and nobody has to restart the service by hand. Only a committed change on the
    integration branch counts (kit-update commits it): an edit in progress, a checkout of another
    branch or a file that does not compile (caught mid-write) waits. The dispatcher lock is handed
    to the new process (BUILD_LOCK_FD), so a second dispatcher cannot slip in during the exec."""
    try:
        now = SELF.read_text()
    except OSError:
        return
    if now == SELF_TEXT:
        return
    branch = sh(["git", "rev-parse", "--abbrev-ref", "HEAD"], check=False).stdout.strip()
    if branch != INTEGRATION:
        return
    if sh(["git", "diff", "--quiet", "HEAD", "--", str(SELF.relative_to(ROOT))], check=False).returncode != 0:
        return
    try:
        compile(now, str(SELF), "exec")
    except (SyntaxError, ValueError):
        return
    log("scripts/build.py changed on disk (kit update); re-executing the new version")
    sys.stdout.flush()
    sys.stderr.flush()
    env = dict(os.environ)
    if LOCK is not None:
        os.set_inheritable(LOCK.fileno(), True)
        env["BUILD_LOCK_FD"] = str(LOCK.fileno())
    os.execve(sys.executable, [sys.executable, str(SELF), *sys.argv[1:]], env)


def roadmap_line(roadmap: list[str], current: str) -> str:
    parts = []
    for m in roadmap:
        st = State.load(m)
        if m == current and not st.finished:
            parts.append(f"▶ **{m}**")
        elif st.finished and not st.parked:
            parts.append(f"✓ {m}")
        elif st.finished:
            parts.append(f"⏸ {m} ({len(st.parked)} parked)")
        else:
            parts.append(f"· {m}")
    return " → ".join(parts)


def polish_waiting() -> bool:
    try:
        return any(i.state == "OPEN" and "ready" in i.labels for i in milestone_issues("polish"))
    except subprocess.CalledProcessError:
        return False


def under_way(st: "State") -> bool:
    """A milestone a dispatcher already worked on: it runs to its end (digest, retro, end notice)."""
    return bool(st.merged or st.attempts or st.parked or st.agreed or st.board_comment)


def note_waiting(milestone: str) -> str:
    """Whether a milestone that has not started must not start yet, because every open issue of
    it waits on another milestone (milestone_wait). Recorded in its state for `status`, and told
    to the owner once (the end notice of the milestone before it usually told it). A milestone
    already under way is never held: it finishes as before."""
    st = State.load(milestone)
    if st.finished or st.stopped or under_way(st):
        return ""
    try:
        wait = milestone_wait(milestone)
    except Exception as e:  # noqa: BLE001 — never keep a milestone from starting over this
        log(f"could not check what `{milestone}` waits on: {str(e)[:120]}")
        return ""
    text = wait_text(wait) if wait else ""
    if not text:
        if st.waiting_on or st.wait_told:
            # It starts now, for the first time: its start time is now, not when it was first held.
            st.waiting_on = st.wait_told = ""
            st.started = dt.datetime.now().isoformat(timespec="seconds")
            st.save()
        return ""
    log(f"`{milestone}` not started: every open issue waits on {text}")
    tell_waiting(st, text)
    return text


def tell_waiting(st: "State", text: str) -> None:
    """Record what a milestone that was not started waits on; tell the owner once, when it is
    first held. Later changes (a blocker closed, one more parked) only update the record.
    Counted as told once a push was delivered, or with notices off or no push URL at all."""
    if st.waiting_on != text:
        st.waiting_on = text
        st.save()
    if st.wait_told:
        return
    how = ("It starts by itself once one of its issues can start." if CONFIG.get("start") == "autostart"
           else "A running build looks at it again after each milestone; otherwise run `start` again once one "
                "of its issues can start.")
    told = (CONFIG.get("progress_notify", "merges") == "none" or not notify_url()
            or push(f"{REPO}: `{st.milestone}` waits", f"`{st.milestone}` was not started: every open issue waits on {text}. {how}"))
    if told:
        st.wait_told = text
        st.save()


def carried_summary(prev: "State") -> str:
    """What the task manager of the next milestone needs from the one before: its decisions, its
    parks and their causes, the standing rules, open retro issues. Short: durable things live on
    GitHub, and a long carried history is what made every call expensive."""
    lines = [f"From `{prev.milestone}`:"]
    lines += [f"- decision {e}" for e in [x for x in prev.events if not re.search(r": (WAIT|OK)\b", x)][-15:]]
    lines += [f"- parked #{n}: {r.splitlines()[0][:160]}" for n, r in prev.parked.items()]
    if prev.tm_carry:
        # A milestone resumed after its end carries its own decisions already: say each line once,
        # and the standing rules and open retros only here, below.
        seen = {l.strip() for l in lines}
        older = [l for l in prev.tm_carry.splitlines()
                 if l.strip() not in seen and not l.startswith(("Standing rules:", "Open retro issues:", "From `" + prev.milestone + "`"))
                 and l.strip() != "Carried before that (shortened):"]
        while older and not older[-1].strip():
            older.pop()
        if any(l.strip() for l in older):
            lines += ["", "Carried before that (shortened):", "\n".join(older)[:1500]]
    try:
        retros = gh_json("issue", "list", "--label", "retro", "--state", "open", "--limit", "20", "--json", "number,title")
        if retros:
            lines += ["", "Open retro issues: " + "; ".join(f"#{r['number']} {r['title'][:70]}" for r in retros)]
    except Exception:  # noqa: BLE001
        pass
    lines += ["", "Standing rules: see docs/agents/build-rules.md on the integration branch, if it exists."]
    return "\n".join(lines)[:4000]


def run_roadmap(roadmap: list[str], once: bool, live: bool = False) -> int:
    """Build the milestones in order. A milestone ends when every issue is merged or parked;
    parked issues do not hold up the next milestone (issues that depend on them simply wait).
    The task manager's session and the area durations carry over. With `live`, the roadmap
    file is read again after every milestone, so milestones queued by a `start` while this
    dispatcher runs are built after the current one."""
    carry: State | None = None
    done: list[str] = []
    for gap in quality_gaps():
        log(f"warning: {gap}")
    if not git_identity():
        log("warning: git has no user.name or user.email for this clone: demo and WIP commits will fail")
    if not session_token():
        log(f"warning: no session token in {HOST_DIR}/session_token: sessions use the token `gh` is logged in with")
    while True:
        if live:
            roadmap = read_roadmap() or roadmap
        m, waiting = None, []
        for x in roadmap:
            if x in done:
                continue
            if note_waiting(x):
                waiting.append(x)   # every open issue waits on another milestone: looked at again after the next
                continue
            m = x
            break
        if m is None and live and CONFIG.get("followups", "polish") == "polish" \
                and "polish" not in done and "polish" not in roadmap and polish_waiting():
            # Once only: a polish already on the roadmap that waits is held like any milestone.
            # Non-blocking review findings, built once the roadmap is through.
            MILESTONE_FILE.write_text("\n".join(read_roadmap() + ["polish"]) + "\n")
            log("roadmap done; building the review follow-ups in `polish`")
            continue
        if m is None:
            break
        done.append(m)
        build = Build(m, once=once, roadmap=roadmap)
        if carry:
            # A fresh task-manager session per milestone: one session for the whole build re-reads
            # every earlier digest on each call. What matters is carried as a short summary.
            if not build.state.tm_session and not build.state.tm_carry:
                build.state.tm_carry = carried_summary(carry)
            for area, ds in carry.durations.items():
                build.state.durations.setdefault(area, ds)
            build.state.save()
        code = build.run()
        if build.state.stopped:
            return code
        if once and build.runs:
            return code
        carry = build.state
    return 0


TOO_MANY_FILES = "(more than 3000 files: GitHub lists no more)"


def conflicting_files(issue: int) -> list[str]:
    """Best effort: the files a merge of the integration branch into the issue's branch conflicts in."""
    try:
        sh(["git", "fetch", "-q", "origin", INTEGRATION, f"issue-{issue}"], timeout=60)
        out = sh(["git", "merge-tree", "--write-tree", "--name-only", "--no-messages",
                  f"origin/issue-{issue}", f"origin/{INTEGRATION}"], check=False, timeout=60).stdout
        return [l for l in out.splitlines()[1:] if l.strip()][:20]
    except Exception:  # noqa: BLE001 — the paths are a courtesy, never a reason to fail
        return []


def paths_overlap(a: set[str], b: set[str]) -> bool:
    """Whether two sets of paths (files, folders, globs) may touch the same file. Conservative:
    a folder covers what is in it, and a glob against anything that it could match."""
    def literal(p: str) -> str:
        # The folder part before the first glob character: `src/*/x.py` -> `src`, `*.md` and `src*` -> ``.
        cut = min([p.index(c) for c in "*?[" if c in p] or [len(p)])
        if cut == len(p):
            return p
        head = p[:cut]
        return head.rsplit("/", 1)[0] if "/" in head else ""

    def under(p: str, folder: str) -> bool:
        return not folder or p == folder or p.startswith(folder + "/")

    for x in a:
        for y in b:
            x, y = x.rstrip("/"), y.rstrip("/")
            if x == y or x.startswith(y + "/") or y.startswith(x + "/") \
                    or fnmatch.fnmatch(x, y) or fnmatch.fnmatch(y, x):
                return True
            # A glob may match files below the other path, or the other path below the glob's folder.
            if any(c in x + y for c in "*?["):
                lx, ly = literal(x), literal(y)
                if under(lx, ly) or under(ly, lx):
                    return True
    return False


def pr_files(pr: int, renames: bool = False) -> list[str]:
    """The PR's files; with `renames`, the old name of a renamed file too. A list GitHub cut
    at 3000 ends with TOO_MANY_FILES, which no allowlist contains."""
    names: list[str] = []
    for page in range(1, 31):       # GitHub lists at most 3000 files
        rows = gh_json("api", f"repos/{REPO}/pulls/{pr}/files?per_page=100&page={page}")
        names += [n for f in rows for n in (f.get("filename", ""), f.get("previous_filename") if renames else None) if n]
        if len(rows) < 100:
            break
    else:
        count = (gh_json("pr", "view", str(pr), "--json", "changedFiles") or {}).get("changedFiles")
        if not isinstance(count, int) or count > 3000:     # unknown counts as too many
            names.append(TOO_MANY_FILES)
    return names


def council_blocked_after_approval(pr: int, head: str) -> bool:
    """Whether a council BLOCK stands against the latest approval of this head. Only an approval
    newer than the BLOCK that names it (`council: BLOCK`) has overruled it; newer alone does not
    mean the reviewer read it."""
    rows = gh_json("api", f"repos/{REPO}/issues/{pr}/comments?per_page=100")
    blocks = [c.get("created_at") or "" for c in rows if (c.get("body") or "").startswith("**Council: BLOCK")]
    if not blocks:
        return False
    reviews = [r for r in gh_json("api", f"repos/{REPO}/pulls/{pr}/reviews") if r.get("commit_id") == head
               and (m := VERDICT.match(r.get("body") or "")) and m.group(1).lower().startswith("approv")]
    if not reviews:
        return True
    latest = max(reviews, key=lambda r: r.get("submitted_at") or "")
    if (latest.get("submitted_at") or "") <= max(blocks):
        return True
    return not re.search(r"^\W*council:\W*BLOCK\b", latest.get("body") or "", re.I | re.M)


def risky_diff(diff: str, risky: list[str], limit: int = 100_000) -> str:
    """The diff for the council. One too large for a useful answer is cut to the risky files."""
    if len(diff) <= limit or not risky:
        return diff
    parts = re.split(r"(?m)^(?=diff --git )", diff)
    kept = [p for p in parts if any(p.split("\n", 1)[0].endswith(f" b/{n}") for n in risky)]
    return "".join(kept) + f"\n[… cut to the files on risky paths: {len(parts) - len(kept)} other parts left out]\n"


def approval_body(pr: int, head: str) -> str:
    rows = [r for r in gh_json("api", f"repos/{REPO}/pulls/{pr}/reviews") if r.get("commit_id") == head]
    bodies = [r.get("body") or "" for r in sorted(rows, key=lambda r: r.get("submitted_at") or "")
              if (m := VERDICT.match(r.get("body") or "")) and m.group(1).lower().startswith("approv")]
    return bodies[-1] if bodies else ""


def first_finding(pr: int) -> str:
    """The first finding of the latest send-back review, one line, for the retro."""
    try:
        rows = gh_json("api", f"repos/{REPO}/pulls/{pr}/reviews")
    except Exception:  # noqa: BLE001
        return ""
    for r in sorted(rows, key=lambda r: r.get("submitted_at") or "", reverse=True):
        body = r.get("body") or ""
        if body.lstrip().startswith("**Changes requested"):
            m = re.search(r"^\s*1\.\s*(.+)$", body, re.M)
            line = (m.group(1) if m else next((l for l in body.splitlines()[2:] if l.strip()), "")).strip()
            return re.sub(r"[*`]", "", line)[:160]
    return ""


def review_progress(pr: int, head_sha: str) -> tuple[int | None, int | None]:
    """`Findings: N new, M carried over` from the latest review on the head, or (None, None)."""
    rows = gh_json("api", f"repos/{REPO}/pulls/{pr}/reviews")
    rows = [r for r in rows if not head_sha or r.get("commit_id") == head_sha]
    for r in sorted(rows, key=lambda r: r.get("submitted_at") or "", reverse=True):
        m = re.search(r"Findings:\s*(\d+)\s*new,\s*(\d+)\s*carried", r.get("body") or "", re.I)
        if m:
            return int(m.group(1)), int(m.group(2))
    return None, None


# --------------------------------------------------------------------------- commands

UNIT_TEMPLATE = Path.home() / ".config" / "systemd" / "user" / "claude-build@.service"


def unit_name() -> str:
    """The permanent template unit from claude-config when it is installed, else the
    transient unit systemd-run creates."""
    # The repository folder's own name, case kept: the template unit runs in ~/repos/%i, so
    # `claude-build@wattlas` for ~/repos/Wattlas needed a lowercase symlink.
    repo = ROOT.name
    return f"claude-build@{repo}" if UNIT_TEMPLATE.exists() else f"claude-build-{repo}"


def unit_names() -> list[str]:
    """Every name a dispatcher of this repository may run under: both unit kinds, with the
    folder's case and lowercased (before 1.13.1 the name was lowercased)."""
    names = []
    for repo in dict.fromkeys((ROOT.name, ROOT.name.lower())):
        names += [f"claude-build-{repo}", f"claude-build@{repo}"]
    return names


def dispatcher_running() -> bool:
    """True when a dispatcher holds .build/lock for this repository."""
    import fcntl
    path = BUILD_DIR / "lock"
    if not path.exists():
        return False
    with open(path, "a") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(fh, fcntl.LOCK_UN)
    return False


def privileged_group() -> str | None:
    """A group of the current user that reaches root or the owner's data (docker, sudo, ...):
    a build started from such a user gives its permission-skipping sessions those rights."""
    import grp
    if os.geteuid() == 0:
        return "root"
    names = set()
    for gid in {*os.getgroups(), os.getgid(), os.getegid()}:
        try:
            names.add(grp.getgrgid(gid).gr_name)
        except KeyError:
            continue
    found = next((g for g in CONFIG.get("privileged_groups") or [] if g in names), None)
    if not found and CONFIG.get("privileged_groups"):
        # A heuristic, not a proof: the usual ways to root on a build machine.
        host = os.environ.get("DOCKER_HOST", "")
        socks = ["/var/run/docker.sock"] + ([host[len("unix://"):]] if host.startswith("unix://") else [])
        def rootful(sock: str) -> bool:     # a socket the user owns (rootless Docker) gives no extra rights
            try:
                return os.access(sock, os.W_OK) and os.stat(sock).st_uid != os.getuid()
            except OSError:
                return False
        if any(rootful(sock) for sock in socks):
            found = "docker (it can write the Docker socket)"
        elif host.startswith(("tcp://", "ssh://")):
            found = f"docker (DOCKER_HOST={host})"
    return found


def cmd_start(slugs: list[str], restart: bool = False, as_privileged: bool = False) -> int:
    """`start v1 v2 v3` — the roadmap, in build order. A milestone already finished stays
    finished (a boot-time run skips it); `stopped` is cleared so a restart resumes.
    While a dispatcher runs, `start` queues: new milestones are appended to the roadmap and
    built after the current ones, without a restart (`--restart` restarts anyway)."""
    group = privileged_group()
    if group and not as_privileged:
        print(f"not started: this user is privileged ({group}), so the build's sessions would get its rights. "
              "Start builds as the build user (`build.start: autostart` lets it start them by itself), or pass "
              "--as-privileged-user if the owner explicitly asked for this.", file=sys.stderr)
        return 1
    ensure_build_dir()
    fetched = sh(["git", "fetch", "origin", INTEGRATION], check=False)
    if fetched.returncode != 0:
        print(f"warning: could not fetch {INTEGRATION}; the build contract is read from the last fetched copy: "
              f"{(fetched.stderr or '').strip()[-200:]}", file=sys.stderr)
    for slug in slugs:
        st = State.load(slug)
        if st.contract_required is False or (st.contract_required is None and (st.merged or st.attempts or st.parked or st.agreed)):
            continue    # under way before the build contract existed
        if st.finished:
            continue    # nothing new starts here; a dispatcher holds new work on a changed page by itself
        problem = build_contract_problem(slug)
        if problem:
            print(f"not started: `{slug}`: {problem}", file=sys.stderr)
            return 1
    # An explicit start resumes every stop the owner made in this clone, so starting part of a
    # stopped roadmap does not leave the rest holding autostart forever.
    for path in BUILD_DIR.glob("state-*.json"):
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if data.get("stopped") == OWNER_STOP and data.get("milestone"):
            st = State.load(data["milestone"])
            st.stopped = None
            st.save()
            if st.milestone not in slugs:
                print(f"also cleared the owner's stop on `{st.milestone}`")
    if dispatcher_running() and not restart and wait_for_update():
        print("waited for autostart's update of the clone to finish")
    if dispatcher_running() and lock_holder() == RETRO_HOLDER:
        print("the retro of an ended build holds the lock; the dispatcher starts once it is done")
    elif dispatcher_running() and not restart:
        current = read_roadmap()
        added = [s for s in slugs if s not in current]
        MILESTONE_FILE.write_text("\n".join(current + added) + "\n")
        for slug in added:
            st = State.load(slug)
            if st.stopped:
                st.stopped = None
                st.save()
        if added:
            print(f"a build is running; queued {', '.join(added)} after {', '.join(current) or 'the current milestone'}")
        else:
            print(f"a build is running and already has {', '.join(slugs)} on its roadmap; nothing to add")
        return 0
    MILESTONE_FILE.write_text("\n".join(slugs) + "\n")
    for slug in slugs:
        st = State.load(slug)
        if st.stopped:
            st.stopped = None
            st.save()
    unit = unit_name()
    cmd = [sys.executable, str(Path(__file__).resolve()), "run"]
    if shutil.which("systemctl"):
        # Exactly one dispatcher per repository. Stop both unit names: the transient one a
        # pre-1.6 `start` created and the permanent one. Two at once share .build/ and the
        # worktrees and tear each other down (sekond/todo, 2026-11-09 08:27 UTC).
        for other in unit_names():
            subprocess.run(["systemctl", "--user", "stop", other], capture_output=True)
            subprocess.run(["systemctl", "--user", "reset-failed", other], capture_output=True)
    if UNIT_TEMPLATE.exists() and shutil.which("systemctl"):
        proc = subprocess.run(["systemctl", "--user", "restart", unit], capture_output=True, text=True)
        if proc.returncode != 0:
            print(proc.stderr.strip() or proc.stdout.strip(), file=sys.stderr)
            return proc.returncode
        subprocess.run(["systemctl", "--user", "enable", unit], capture_output=True)  # survives a reboot
        print(f"started {unit}. Follow it with: journalctl --user -u {unit} -f")
        return 0
    if shutil.which("systemd-run"):
        proc = subprocess.run(["systemd-run", "--user", "--unit", unit, "--collect",
                               "-p", f"WorkingDirectory={ROOT}", "-E", f"PATH={os.environ.get('PATH', '')}",
                               "-E", f"HOME={os.environ.get('HOME', '')}", *cmd], capture_output=True, text=True)
        if proc.returncode != 0:
            print(proc.stderr.strip() or proc.stdout.strip(), file=sys.stderr)
            return proc.returncode
        print(f"started {unit} (transient; a reboot does not resume it — install claude-config's "
              f"claude-build@.service for that). Follow it with: journalctl --user -u {unit} -f")
        return 0
    logf = BUILD_DIR / "run.log"
    with open(logf, "a") as fh:
        subprocess.Popen(cmd, cwd=ROOT, stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
    print(f"started in the background (no systemd here). Log: {logf}")
    return 0


def cmd_run(milestones: list[str] | None, once: bool) -> int:
    live = not milestones
    roadmap = milestones or read_roadmap()
    if not roadmap:
        sys.exit("build: no milestone — pass --milestone or run `build.py start <slug> [<slug> ...]`")
    # One dispatcher per repository, whatever started it: an exclusive lock on .build/lock.
    # After a self-upgrade the lock arrives already held (BUILD_LOCK_FD) and preflight passed.
    global LOCK
    import fcntl
    ensure_build_dir()
    inherited = os.environ.pop("BUILD_LOCK_FD", "")
    if inherited.isdigit():
        lock = os.fdopen(int(inherited), "r+")
        os.set_inheritable(lock.fileno(), False)
    else:
        preflight()
        lock = open(BUILD_DIR / "lock", "a+")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        # The retro of an ended build holds the lock for a while: an owner's `start` during it must
        # still end in a running dispatcher, so wait (bounded) rather than exit.
        if (BUILD_DIR / "lock").exists() and lock_holder() == RETRO_HOLDER:
            wait = ((CONFIG.get("retro") or {}).get("ended_timeout_min", 10) + 5) * 60
            log(f"the retro of an ended build holds the lock; waiting up to {wait / 60:.0f} minutes for it")
            end = time.time() + wait
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.time() >= end:
                        sys.exit("build: the retro of an ended build still holds .build/lock; giving up")
                    time.sleep(RETRO_LOCK_POLL)
        else:
            sys.exit("build: another dispatcher is already running for this repository (lock .build/lock); "
                     "`scripts/build.py stop` first, or let it finish")
    lock.seek(0)
    lock.truncate()
    lock.write(f"{os.getpid()}\n")
    lock.flush()
    LOCK = lock
    UPDATE_NOTE.unlink(missing_ok=True)    # holding the lock makes a left-over update note stale (a killed autostart)
    return run_roadmap(roadmap, once, live)


def cmd_status() -> int:
    roadmap = read_roadmap()
    current = next((m for m in roadmap if not State.load(m).finished and not State.load(m).waiting_on),
                   roadmap[-1] if roadmap else None)
    if not current or not state_file(current).exists() and not STATE_FILE.exists():
        print("no build state")
        return 0
    if len(roadmap) > 1:
        print("Roadmap: " + roadmap_line(roadmap, current).replace("**", ""))
    for m_ in roadmap:
        st = State.load(m_)
        if st.waiting_on and not st.finished:
            print(f"`{m_}` not started: every open issue waits on {st.waiting_on}")
    s = State.load(current).__dict__
    if s.get("board_comment"):
        # The board text itself, so /status in a session shows the same thing the issue shows.
        body = sh(["gh", "api", f"repos/{REPO}/issues/comments/{s['board_comment']}", "--jq", ".body"], check=False).stdout
        if body.strip():
            print(body.strip())
            print()
    print(f"milestone {s['milestone']} — merged {len(s['merged'])}, parked {len(s['parked'])}, "
          f"attempts {sum(s['attempts'].values())}"
          + (f", paused until {s['paused_until']}" if s.get("paused_until") else "")
          + (f", STOPPED: {s['stopped']}" if s.get("stopped") else "")
          + (", finished" if s.get("finished") else ""))
    if s.get("board_comment"):
        print(f"status board: https://github.com/{REPO}/issues/{tracking_issue(s['milestone'])}#issuecomment-{s['board_comment']}")
    if shutil.which("systemctl"):
        subprocess.run(["systemctl", "--user", "--no-pager", "status", unit_name()], check=False)
    return 0


WATCH_COLORS = ["36", "33", "35", "32", "34", "31"]


def watch_label(path: Path) -> str | None:
    """dispatcher.log -> `dispatcher`; worker-36.2.txt -> `worker #36`; review logs and task
    manager logs by their role. Worker and reviewer `.log` files are raw stream-json: the `.txt` beside
    them is the readable copy, so they are skipped."""
    name = path.name
    if name == "dispatcher.log":
        return "dispatcher"
    m = re.match(r"(worker|reviewer)-(\d+)\.\w+\.(txt|log)$", name)
    if m:
        kind, issue, ext = m.groups()
        if ext != "txt":        # both roles stream: the .log is raw stream-json, the .txt beside it readable
            return None
        return f"{kind} #{issue}"
    if name.startswith("task-manager."):
        return "task manager"
    return None


def cmd_watch(recent_min: float = 30, duration: float | None = None, color: bool | None = None) -> int:
    """Follow the whole build in one terminal: dispatcher events, every worker's and reviewer's
    prose and shell commands as they happen, task-manager output when it finishes. New
    sessions are picked up as they start. Ctrl+C ends it; the build keeps running."""
    color = sys.stdout.isatty() if color is None else color
    offsets: dict[Path, int] = {}
    colors: dict[str, str] = {}
    since = time.time() - recent_min * 60
    first = True
    end = time.time() + duration if duration else None
    print(f"watching {LOG_DIR} — Ctrl+C to stop (the build keeps running)", flush=True)
    try:
        while end is None or time.time() < end:
            files = sorted(LOG_DIR.glob("*")) if LOG_DIR.exists() else []
            for path in files:
                label = watch_label(path)
                if not label:
                    continue
                if path not in offsets:
                    try:
                        st = path.stat()
                    except OSError:
                        continue
                    if first and st.st_mtime < since:
                        offsets[path] = st.st_size        # old session: do not replay it
                        continue
                    if first:                              # running now: show its last lines
                        data = path.read_bytes()
                        tail = b"".join(data.splitlines(keepends=True)[-5:])
                        offsets[path] = len(data) - len(tail)
                    else:
                        offsets[path] = 0                  # started since: show it all
                try:
                    with open(path, "rb") as fh:
                        fh.seek(offsets[path])
                        chunk = fh.read()
                except OSError:
                    continue
                if not chunk or (not chunk.endswith(b"\n") and b"\n" not in chunk):
                    continue
                complete = chunk[: chunk.rfind(b"\n") + 1]
                offsets[path] += len(complete)
                code = colors.setdefault(label, WATCH_COLORS[len(colors) % len(WATCH_COLORS)])
                tag = f"\033[{code}m{label:>14}\033[0m" if color else f"{label:>14}"
                for line in complete.decode(errors="replace").splitlines():
                    if line.startswith("$ claude ") or not line.strip():
                        continue                           # the launch command and blank lines
                    print(f"{tag} │ {line[:400]}", flush=True)
            first = False
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    return 0


OWNER_STOP = "stopped by the owner (`scripts/build.py stop`); `start` resumes it"


def mark_owner_stop() -> list[str]:
    """Record the owner's stop on every milestone of the roadmap not stopped yet, finished ones
    included (one resumes when one of its issues could start again). Returns the milestones it marked."""
    marked = []
    for m in read_roadmap():
        st = State.load(m)
        if not st.stopped:
            st.stopped = OWNER_STOP
            st.save()
            marked.append(m)
    return marked


def cmd_stop() -> int:
    """Stop the dispatcher and record the stop on every milestone of the roadmap, so neither a
    reboot nor `autostart` resumes it; only an explicit `start` does. Fails, and takes its marks
    back, when the dispatcher is still running afterwards (no user bus, say)."""
    unit = unit_name()
    marked = mark_owner_stop()      # before: autostart reading in between sees the stop
    if shutil.which("systemctl"):
        for other in unit_names() + [retro_unit()]:
            subprocess.run(["systemctl", "--user", "stop", other], capture_output=True)
    deadline = time.time() + 20
    while dispatcher_running() and time.time() < deadline:
        time.sleep(0.5)
    if dispatcher_running():
        for m in marked:            # the build goes on: it must not stop by surprise at a later milestone
            st = State.load(m)
            if st.stopped == OWNER_STOP:
                st.stopped = None
                st.save()
        print(f"not stopped: a dispatcher still holds {BUILD_DIR / 'lock'}. Run this as the user it runs as, "
              "with its user bus (export XDG_RUNTIME_DIR=/run/user/$(id -u)).", file=sys.stderr)
        return 1
    mark_owner_stop()       # after: a dispatcher saving its state on the way out cannot undo it
    print(f"stopped {unit}; worktrees under .claude/worktrees/ are kept for inspection")
    return 0


def cmd_confirm_contract(path: Path, owner_said_go: bool) -> int:
    """The owner's `go` on the build contract, written under it with a fingerprint of the exact
    text. Any later change to the text undoes it, and the build starts no new work until the
    owner confirms again. Commit the result and merge it to the integration branch."""
    if not path.is_file():
        print(f"no such file: {path}", file=sys.stderr)
        return 1
    try:
        defect = page_defect(path.read_bytes().decode("utf-8"))
    except UnicodeDecodeError:
        defect = "it is not UTF-8 text"
    if defect:
        print(f"not confirmed: {path} is not usable as a build contract: {defect}", file=sys.stderr)
        return 1
    if not owner_said_go:
        print(contract_body(path.read_text()))
        print(contract_summary(path.read_text()))
        if not sys.stdin.isatty():
            print("confirming needs the owner: run this in a terminal and type go, or let /build do it after "
                  "the owner typed go there", file=sys.stderr)
            return 2
        if input("Type go to confirm this build contract: ").strip().lower() != "go":
            print("not confirmed")
            return 1
    print(confirm_contract(path))
    print(f"now commit {path} and merge it to {INTEGRATION}; the build starts new work once it is there")
    return 0


HELD_NOTE = "autostart-held.json"


def read_held() -> dict:
    try:
        data = json.loads((BUILD_DIR / HELD_NOTE).read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def held_note(milestone: str) -> None:
    """Tell the owner that autostart holds a milestone with issues in flight, from its second
    held run (so not a dispatcher in its restart window): once on the milestone's tracking issue,
    and, with a push address, by push until one is delivered. Forgotten when the hold ends."""
    held = read_held()
    entry = held.get(milestone) or {"runs": 0, "commented": False, "pushed": False}
    entry["runs"] += 1
    if entry["runs"] >= 2:
        text = (f"Autostart found issues of `{milestone}` in progress or in review, but no dispatcher of its clone on "
                "them, so it starts nothing. If no other build runs it, set those issues back to `ready`; autostart "
                "then starts it within minutes.")
        if not entry.get("commented"):
            try:
                comment(tracking_issue(milestone), f"⏸ **Held by autostart.** {text}")
                entry["commented"] = True
            except Exception as e:  # noqa: BLE001 — tried again on the next run
                log(f"could not comment on `{milestone}`'s tracking issue: {e}")
        # The comment may not notify anyone (the build user may post as the owner): with a push
        # address, the hold counts as told only once a push was delivered, and is retried until then.
        if notify_url() and not entry.get("pushed"):
            entry["pushed"] = push(f"{REPO}: `{milestone}` waits for you", text)
    held[milestone] = entry
    ensure_build_dir()
    (BUILD_DIR / HELD_NOTE).write_text(json.dumps(held))


def release_held_notes(still_held: set[str]) -> None:
    held = read_held()
    if set(held) - still_held:
        (BUILD_DIR / HELD_NOTE).write_text(json.dumps({m: v for m, v in held.items() if m in still_held}))


def update_clone() -> str | None:
    """Fetch and fast-forward a clean clone on the integration branch, holding `.build/lock` so a
    dispatcher unit starting meanwhile exits 1 and is restarted 60 s later instead of running on a
    half-updated tree. The lock does not cover the moment Python reads build.py before `run` takes
    it. Returns why it could not, or None. Never called under a running dispatcher."""
    import fcntl
    try:
        fetched = sh(["git", "fetch", "origin", INTEGRATION], check=False, timeout=180)
    except subprocess.TimeoutExpired:
        fetched = None
    if not fetched or fetched.returncode != 0:
        return "could not fetch"
    branch = sh(["git", "rev-parse", "--abbrev-ref", "HEAD"], check=False).stdout.strip()
    dirty = sh(["git", "status", "--porcelain", "--untracked-files=no"], check=False).stdout.strip()
    if branch == INTEGRATION and dirty:
        # Python bytecode a test run rewrote is never work: put it back, so it cannot hold a start.
        # Only files HEAD has (modified or deleted), read NUL-separated so no path is quoted.
        changed = sh(["git", "diff", "--name-only", "-z", "--diff-filter=MD", "HEAD"], check=False).stdout
        bytecode = [f for f in changed.split("\0") if f and (f.endswith(".pyc") or "__pycache__/" in f)]
        if bytecode:
            sh(["git", "checkout", "HEAD", "--", *bytecode], check=False)
            log(f"autostart: put back {len(bytecode)} rewritten bytecode file(s) in the clone")
            dirty = sh(["git", "status", "--porcelain", "--untracked-files=no"], check=False).stdout.strip()
    if branch != INTEGRATION or dirty:
        # Porcelain is `XY path`; the output was stripped, so the first line may have lost its leading space.
        files = [m.group(1) for m in (re.match(r"\s*\S{1,2}\s+(.+)$", l) for l in dirty.splitlines()) if m]
        changed = (f" with changes in {', '.join(files[:3])}" + (f" and {len(files) - 3} more" if len(files) > 3 else "")
                   if files else "")
        return f"the clone is on `{branch}`{changed}, not a clean `{INTEGRATION}`"
    ensure_build_dir()
    with open(BUILD_DIR / "lock", "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return "a dispatcher took the lock meanwhile; not updated this time"
        UPDATE_NOTE.write_text(f"{os.getpid()}\n")     # `start` waits for this holder instead of queueing
        try:
            if sh(["git", "merge", "--ff-only", f"origin/{INTEGRATION}"], check=False).returncode != 0:
                return f"`{INTEGRATION}` does not fast-forward to origin"
        finally:
            UPDATE_NOTE.unlink(missing_ok=True)
            fcntl.flock(lock, fcntl.LOCK_UN)
    return None


UPDATE_NOTE = BUILD_DIR / "lock-update"
BLOCKED_FILE = BUILD_DIR / "autostart-blocked.json"   # {since, reason}: autostart could not update the clone


def wait_for_update(seconds: float = 60) -> bool:
    """When `.build/lock` is held by autostart's clone update and not by a dispatcher, wait for it
    (a fast-forward takes seconds). True when the lock was the update's and is free now."""
    if not update_note_live():
        return False
    end = time.time() + seconds
    while time.time() < end and update_note_live():
        time.sleep(1)
    return not dispatcher_running()


def update_note_live() -> bool:
    """The update note exists and names a process that is alive: a note left by a killed autostart
    (SIGKILL, or SIGTERM, which runs no `finally`) is not waited for."""
    try:
        pid = int(UPDATE_NOTE.read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return UPDATE_NOTE.exists()    # unreadable or half-written: the update is being written
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def failed_start_note() -> None:
    """A start that does not take (a dispatcher dying in its preflight, or stuck restarting) is
    retried every few minutes; after three runs in a row with no dispatcher up, push once. One
    count for both kinds of run, reset only when a dispatcher is found running."""
    note = BUILD_DIR / "autostart.json"
    try:
        seen = json.loads(note.read_text()) if note.exists() else {}
    except ValueError:
        seen = {}
    seen = {"tries": int(seen.get("tries", 0)) + 1, "told": bool(seen.get("told"))}
    if seen["tries"] >= 3 and not seen["told"]:
        seen["told"] = push(f"{REPO}: the build does not start",
                            f"autostart has found no dispatcher up {seen['tries']} times in a row, after starting one "
                            "or while its unit restarts. Look at the dispatcher's journal as the build user.")
    ensure_build_dir()
    note.write_text(json.dumps(seen))


def unit_coming_up() -> bool:
    """This clone's dispatcher unit is between two runs (systemd's restart window, a boot)."""
    if not shutil.which("systemctl"):
        return False
    proc = subprocess.run(["systemctl", "--user", "is-active", unit_name()], capture_output=True, text=True)
    # `active` with nobody holding the lock (the caller checks) is a dispatcher still starting:
    # Python loads before `run` takes the lock. Counted like the restart window, so a dispatcher
    # that crashes at every start is still reported (#131).
    return proc.stdout.strip() in ("activating", "reloading", "active")


# --------------------------------------------------------------------------- health and the monitor chat

MONITOR_PREFIX = "ship-kit-monitor "        # journal lines the owner's monitor chat reads
HEARTBEAT_FILE = BUILD_DIR / "heartbeat.json"
STATUS_FILE = BUILD_DIR / "status.json"
ALERTS_FILE = BUILD_DIR / "alerts.json"
BUILD_USER_SHELL = "sudo -iu claude-build"   # how the owner's account gets to the build user's side


def monitor(kind: str, text: str, severity: str = "routine", **fields) -> None:
    """One line for the owner's monitor chat, in the journal: the fixed prefix, then JSON. `kind`
    is status | alert | cleared | merged | parked | finished | paused | retro. Structured fields
    and the build's own sentences only: never text from a transcript or a tool result."""
    rec = {"repo": REPO, "kind": kind, "severity": severity, "t": round(time.time()),
           "text": redact(text)[:500], **{k: v for k, v in fields.items() if v is not None}}
    print(MONITOR_PREFIX + json.dumps(rec, ensure_ascii=False), flush=True)


def write_json(path: Path, data) -> None:
    try:
        ensure_build_dir()
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data))
        tmp.replace(path)
    except OSError:
        pass


def read_json(path: Path, default):
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return default
    return data if isinstance(data, type(default)) else default


def stalled_checks(head: str, since: float, now: float) -> str | None:
    """Why a PR's checks have not got going, or None: a required check that never appeared (none
    configured: no check at all), or a check queued with no runner taking it. Red, green and
    running checks are not this: the dispatcher handles those."""
    limit = (CONFIG.get("health") or {}).get("checks_min", 10) * 60
    if now - since < limit:
        return None
    data = gh_json("api", f"repos/{REPO}/commits/{head}/check-runs?per_page=100")
    runs = data.get("check_runs", []) if isinstance(data, dict) else []
    names = {r.get("name", "") for r in runs}
    required = CONFIG.get("required_checks") or []
    missing = [n for n in required if n not in names] if required else ([] if runs else ["any check"])

    def age(r: dict) -> float:
        try:
            return now - dt.datetime.fromisoformat((r.get("started_at") or "").replace("Z", "+00:00")).timestamp()
        except ValueError:
            return 0.0
    queued = [r.get("name", "") for r in runs if r.get("status") in ("queued", "waiting", "pending", "requested")
              and age(r) > limit]
    if missing:
        return f"{', '.join(missing)} not started after {int((now - since) / 60)} min"
    if queued:
        return f"{', '.join(queued)} queued for over {int(limit / 60)} min with no runner taking it (is the runner online?)"
    return None


def github_reachable() -> bool:
    try:
        urllib.request.urlopen("https://api.github.com/zen", timeout=10).close()
        return True
    except Exception:  # noqa: BLE001 - any failure means: not known
        return False


def login_problems(now: float) -> list[tuple[str, str, str, str]]:
    """(key, severity, text, command) for the build user's `gh` and Claude logins."""
    out = []
    if shutil.which("gh"):
        try:
            proc = subprocess.run(["gh", "auth", "status"], capture_output=True, text=True, timeout=30)
            said = proc.stdout + proc.stderr
        except (OSError, subprocess.TimeoutExpired):
            proc, said = None, ""
        if proc is not None and proc.returncode != 0:
            # gh says "the token is invalid" when it cannot reach GitHub at all: believe it only
            # when GitHub answers an unauthenticated request.
            if github_reachable() and re.search(r"not logged in|invalid|expired|re-?authenticate|auth login", said, re.I):
                out.append(("gh-login", "critical", "the build user's GitHub login no longer works",
                            f"{BUILD_USER_SHELL} gh auth login"))
            else:   # no network, GitHub down: not known to be the login; an open alert stays as it is
                out.append(("gh-login", "unknown", "", ""))
        elif proc is None:
            out.append(("gh-login", "unknown", "", ""))
    if shutil.which("claude"):
        try:
            proc = subprocess.run(["claude", "auth", "status"], capture_output=True, text=True, timeout=30)
            info = json.loads(proc.stdout or "{}")
        except (OSError, subprocess.TimeoutExpired, ValueError):
            info = {}
            out += [("claude-login", "unknown", "", ""), ("claude-login-expiring", "unknown", "", "")]
        if info.get("loggedIn") is False:
            out.append(("claude-login", "critical", "the build user's Claude login has ended",
                        f"{BUILD_USER_SHELL} claude, then /login"))
        elif info.get("loginExpiresAt"):
            try:
                left = dt.datetime.fromisoformat(info["loginExpiresAt"].replace("Z", "+00:00")).timestamp() - now
            except ValueError:
                left = None
            days = (CONFIG.get("health") or {}).get("login_days", 2)
            if left is not None and left < days * 86400:
                out.append(("claude-login-expiring", "routine",
                            f"the build user's Claude login expires in {max(0, int(left / 3600))} h",
                            f"{BUILD_USER_SHELL} claude, then /login"))
    return out


def health_findings(now: float) -> tuple[dict[str, dict], set[str]]:
    """Everything wrong right now, by a stable key, and the keys whose check could not run this
    time (GitHub or the network failed): an alert under such a key stays as it was, neither
    cleared nor opened again. Read from this clone's files and GitHub, so it works when no
    dispatcher runs."""
    cfg = CONFIG.get("health") or {}
    found: dict[str, dict] = {}
    unknown: set[str] = set()

    def add(key: str, severity: str, text: str, command: str = "", milestone: str | None = None,
            issue: int | None = None, owner: bool = False, after: float = 0) -> None:
        found[key] = {"severity": severity, "text": text, "command": command, "milestone": milestone,
                      "issue": issue, "waits_owner": owner, "after": after}

    running = dispatcher_running()
    journal = f"{BUILD_USER_SHELL} journalctl --user -n 50 -u {unit_name()}"
    held = read_held()
    # A milestone the build stopped itself (a red or unverifiable integration branch, a failed
    # check) holds every start in this clone, roadmap or not: the same state files autostart reads.
    stopped_here = []
    for path in sorted(BUILD_DIR.glob("state-*.json")):
        data = read_json(path, {})
        if data.get("stopped") and data.get("stopped") != OWNER_STOP and data.get("milestone"):
            stopped_here.append((data["milestone"], str(data["stopped"])))
    if stopped_here:
        try:
            open_titles = {x["title"] for x in gh_json("api", f"repos/{REPO}/milestones?state=open&per_page=100")}
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, ValueError, TypeError, KeyError):
            open_titles = None
            unknown.update(f"stopped-{m}" for m, _ in stopped_here)
        for m, why in stopped_here if open_titles is not None else []:
            if m in open_titles:
                # The build's own sentence only: a red-main stop goes on with the task manager's
                # words, and no monitor line carries a session's text.
                reason = why.splitlines()[0].split(" Task manager:")[0][:300]
                add(f"stopped-{m}", "critical", f"`{m}` is stopped, so nothing in this repository starts: {reason}",
                    f"{BUILD_USER_SHELL}, then: cd {ROOT} && python3 scripts/build.py start {shlex.quote(m)}",
                    m, owner=True)
    for m in read_roadmap():
        st = State.load(m)
        if st.stopped or st.waiting_on or not read_events(m):
            continue
        is_held = (held.get(m) or {}).get("runs", 0) >= 2
        if is_held:
            add(f"held-{m}", "critical", f"`{m}` is held: issues are in progress or in review, but no dispatcher "
                "runs them. If no other build runs it, set those issues back to `ready`.",
                f"gh issue list -R {REPO} --milestone {shlex.quote(m)} --label in-review", m, owner=True)
        if st.contract_hold and not st.finished:
            try:
                rel = read_build_contract(m)[0]
            except Exception:  # noqa: BLE001 - the alert matters more than the path
                rel = "docs/prd/<name>.contract.md"
            hold = st.contract_hold
            if "confirm-contract" in hold and "<" not in rel:      # not confirmed yet, or changed since
                command = f"read {rel}; on your go: python3 scripts/build.py confirm-contract {rel} --owner-said-go"
            elif "no usable build contract" in hold:
                command = f"/build in {REPO}: write the milestone's contract page, then confirm it"
            else:       # two pages, a defect, an unreadable branch: the text says what to do
                command = ""
            add(f"contract-{m}", "critical", f"`{m}` starts no new work: {st.contract_hold.splitlines()[0][:400]}",
                command, m, owner=True)
        if is_held:
            pass            # said above; a held milestone is not also a dead dispatcher
        elif not st.finished and not running:
            add("dead", "critical", f"no dispatcher runs, but `{m}` has work in flight", journal, m,
                after=cfg.get("dead_min", 4) * 60)
        elif st.finished and st.parked and not running:
            try:
                open_parked = [i.number for i in milestone_issues(m) if i.state == "OPEN" and str(i.number) in st.parked]
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired, ValueError):
                unknown.add(f"parked-{m}")
                open_parked = []
            if open_parked:
                first = open_parked[0]
                add(f"parked-{m}", "critical", f"`{m}` ended with {len(open_parked)} parked issue(s) waiting for you: "
                    + ", ".join(f"#{n}" for n in open_parked),
                    f"answer on the issue, then: gh issue edit {first} -R {REPO} --remove-label blocked --add-label ready",
                    m, first, owner=True)
    beat = read_json(HEARTBEAT_FILE, {})
    # A heartbeat left by a dispatcher that is gone says nothing about the one that runs now.
    alive = bool(beat.get("pid")) and pid_alive(int(beat["pid"]))
    if running and beat.get("t") and alive and now - beat["t"] > cfg.get("stuck_min", 10) * 60:
        add("stuck", "critical", f"the dispatcher runs but has not moved for {int((now - beat['t']) / 60)} min",
            journal, beat.get("milestone"))
    status = read_json(STATUS_FILE, {})
    if running and status and now - status.get("t", 0) < 15 * 60:
        for w in status.get("waits") or []:
            try:
                why = stalled_checks(w["head"], w["since"], now)
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired, ValueError, KeyError):
                unknown.add(f"checks-{w.get('issue')}")
                continue
            if why:
                try:
                    conflict = gh_json("pr", "view", str(w["pr"]), "--json", "mergeable").get("mergeable") == "CONFLICTING"
                except (subprocess.CalledProcessError, subprocess.TimeoutExpired, ValueError, AttributeError):
                    conflict = False
                add(f"checks-{w['issue']}", "critical", f"#{w['issue']}: PR #{w['pr']} waits for its checks: {why}"
                    + ("; the PR conflicts with its base, and GitHub runs no pull_request checks on it" if conflict else ""),
                    f"gh pr checks {w['pr']} -R {REPO}", status.get("milestone"), w["issue"])
    blocked = read_json(BLOCKED_FILE, {})
    if blocked.get("since") and not running:
        minutes = int((now - blocked["since"]) / 60)
        add("autostart-blocked", "critical", f"autostart has not been able to update this clone for {minutes} min, so no "
            f"build starts or resumes: {blocked.get('reason', '')}",
            f"{BUILD_USER_SHELL} git -C {ROOT} status --short", owner=True, after=15 * 60)
    where = low_disk()
    if where:
        add("disk", "critical", f"disk nearly full: {where}", "df -h", owner=True)
    try:
        u = shutil.disk_usage("/tmp")
        if u.total and u.free * 100 / u.total < cfg.get("tmp_free_pct", 10):
            add("tmp", "critical", f"/tmp has {u.free * 100 // u.total}% free", "du -sh /tmp/* | sort -h | tail")
    except OSError:
        pass
    for key, severity, text, command in login_problems(now):
        if severity == "unknown":
            unknown.add(key)
        else:
            add(key, severity, text, command, owner=True)
    for gap in quality_gaps():
        add("gap-" + re.sub(r"[^a-z]+", "-", gap.split(":")[0].lower())[:40], "routine", f"setup: {gap}")
    if not git_identity():
        add("gap-git-identity", "routine", "setup: git has no user.name or user.email for this clone; demo and "
            "WIP commits fail", f"git -C {ROOT} config user.name '<name>' && git -C {ROOT} config user.email '<email>'")
    if not session_token():
        add("gap-session-token", "routine", f"setup: no session token in {HOST_DIR}/session_token; sessions use the "
            "token `gh` is logged in with")
    return found, unknown


NOT_WORK = {"tm", "alert", "alert_cleared"}       # events that do not mean the build moved
RETRO_LOCK_POLL = 2.0                            # seconds between tries while a retro holds the lock
RETRO_HOLDER = "retro"                            # first word in .build/lock while an ended build's retro runs


def lock_holder() -> str:
    """Who holds `.build/lock`: `retro` while the retro of an ended build runs, else the
    dispatcher's pid as written there (or "" when free or unreadable)."""
    if not dispatcher_running():
        return ""
    try:
        return ((BUILD_DIR / "lock").read_text().split() or [""])[0]
    except OSError:
        return ""


def retro_unit() -> str:
    return f"claude-build-retro-{ROOT.name}"


def ended_badly(now: float) -> list[tuple[str, str, float]]:
    """(milestone, how it ended, its last work event) for each milestone that ended without
    finishing: work recorded, not finished, no dispatcher and none starting, quiet for
    `retro.bad_end_min` minutes, and no retro for this ending yet."""
    cfg = CONFIG.get("retro") or {}
    if not cfg.get("enabled", True) or dispatcher_running() or unit_coming_up():
        return []
    held, out = read_held(), []
    for m in read_roadmap():
        st = State.load(m)
        # Work only: the retro's own task-manager call and health's alerts are not the build moving.
        ev = [e for e in read_events(m) if e.get("kind") not in NOT_WORK]
        if not ev or st.finished or st.waiting_on:
            continue
        last = float(ev[-1]["t"])
        if now - last < cfg.get("bad_end_min", 60) * 60 or st.retro_end >= last:
            continue
        if now - last > cfg.get("bad_end_max_days", 7) * 86400:
            continue        # long quiet (an old milestone met on a rollout): no retro of a stale ending
        ending = (("stopped by the owner" if st.stopped == OWNER_STOP else "stopped by the build") if st.stopped
                  else "held by autostart: issues in flight and no dispatcher" if (held.get(m) or {}).get("runs", 0) >= 2
                  else "the dispatcher died with work in flight")
        out.append((m, ending, last))
    return out


def spawn_retro(milestone: str, ending: str, last: float) -> bool:
    """Start the retro of an ended build as its own transient user unit: the timer's service
    kills what it leaves behind and limits each run to minutes; the task manager may need more.
    The unit takes `.build/lock` itself. False when it could not be started."""
    group = privileged_group()
    if group:
        log(f"no retro of an ended build: this user is privileged ({group}) and the task manager skips permissions")
        return False
    if not shutil.which("systemd-run"):
        log("systemd-run is missing: the retro of an ended build cannot run on its own unit")
        return False
    if shutil.which("systemctl"):
        try:
            active = subprocess.run(["systemctl", "--user", "is-active", retro_unit()], capture_output=True, text=True).stdout.strip()
        except OSError:
            active = ""
        if active in ("active", "activating"):
            return True
    env = [f"-E{k}={os.environ[k]}" for k in ("TMPDIR", "CLAUDE_CODE_TMPDIR") if os.environ.get(k)]
    try:
        proc = subprocess.run(["systemd-run", "--user", "--unit", retro_unit(), "--collect",
                           "-p", f"WorkingDirectory={ROOT}", "-E", f"PATH={os.environ.get('PATH', '')}",
                           "-E", f"HOME={os.environ.get('HOME', '')}", *env,
                           sys.executable, str(SELF), "retro-ended", milestone, "--ending", ending, "--last", str(last)],
                          capture_output=True, text=True)
    except OSError as e:
        log(f"could not start the retro of `{milestone}`: {e}")
        return False
    if proc.returncode != 0:
        log(f"could not start the retro of `{milestone}`: {(proc.stderr or proc.stdout).strip()[:200]}")
        return False
    log(f"`{milestone}` ended without finishing ({ending}); its retro runs as {retro_unit()}")
    return True


def start_retro_once(milestone: str, ending: str, last: float, now: float) -> None:
    """At most one start attempt per ending per hour; a failed one sends one routine monitor line."""
    tries = read_json(BUILD_DIR / "retro-start.json", {})
    key = f"{milestone}@{last}"
    prev = tries.get(key) or {}
    if now - prev.get("t", 0) < 3600:
        return
    ok = spawn_retro(milestone, ending, last)
    tries = {key: {"t": now, "told": bool(prev.get("told")) or not ok}}     # older endings are done with
    write_json(BUILD_DIR / "retro-start.json", tries)
    if not ok and not prev.get("told"):
        monitor("alert", f"the retro of `{milestone}` (ended: {ending}) could not be started; health tries again in an hour",
                "routine", key=f"retro-failed-{milestone}", milestone=milestone)


def cmd_retro_ended(milestone: str, ending: str, last: float | None) -> int:
    """The retro of an ended build, under `.build/lock` marked `retro`, so no dispatcher starts on
    the milestone meanwhile (a `start` still starts its unit, which waits for the lock). The
    ending is marked done first, so a failing retro is not repeated."""
    import fcntl
    group = privileged_group()
    if group:
        print(f"no retro of an ended build: this user is privileged ({group}); run it as the build user", file=sys.stderr)
        return 1
    ensure_build_dir()
    with open(BUILD_DIR / "lock", "a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print("a dispatcher runs for this repository: no retro of an ending now", file=sys.stderr)
            monitor("alert", f"the retro of `{milestone}` (ended: {ending}) did not run: the lock is held", "routine",
                    key=f"retro-failed-{milestone}", milestone=milestone)
            return 1
        lock.seek(0); lock.truncate(); lock.write(f"{RETRO_HOLDER} {os.getpid()}\n"); lock.flush()
        try:
            st = State.load(milestone)
            ev = [e for e in read_events(milestone) if e.get("kind") not in NOT_WORK]
            st.retro_end = last if last is not None else (float(ev[-1]["t"]) if ev else time.time())
            st.save_own(("retro_end",))
            try:
                Build(milestone, retro_only=True).retro(ending=ending)
            except Exception as e:  # noqa: BLE001 - said once; the next ending gets its own retro
                log(f"retro of `{milestone}` failed: {e}")
                monitor("alert", f"the retro of `{milestone}` (ended: {ending}) failed: {str(e)[:200]}", "routine",
                        key=f"retro-failed-{milestone}", milestone=milestone)
        finally:
            lock.seek(0); lock.truncate(); lock.flush()
    return 0


def milestone_for_events() -> str | None:
    """The milestone a host-wide alert is recorded under for the retro: the first one in flight,
    else the last of the roadmap that has events."""
    with_events = [m for m in read_roadmap() if read_events(m)]
    inflight = [m for m in with_events if not State.load(m).finished]
    if inflight:
        return inflight[0]
    return with_events[-1] if with_events else None


def cmd_health(now: float | None = None) -> int:
    """Check this clone's build from outside the dispatcher and print monitor lines: one `alert`
    when a finding opens, one `cleared` when it ends, and one `status` line every run. Open
    alerts are kept in .build/alerts.json and recorded as events, so the retro sees them."""
    if not (CONFIG.get("health") or {}).get("enabled", True):
        return 0
    now = time.time() if now is None else now
    found, unknown = health_findings(now)
    data = read_json(ALERTS_FILE, {})
    seen, open_ = data.get("seen") or {}, data.get("open") or {}
    fallback = milestone_for_events()
    for key, f in found.items():
        seen.setdefault(key, now)
        after = f.pop("after", 0)
        if key in open_ or now - seen[key] < after:
            continue
        open_[key] = {**f, "since": seen[key]}
        monitor("alert", f["text"], f["severity"], key=key, command=f["command"] or None,
                milestone=f["milestone"], issue=f["issue"], waits_owner=f["waits_owner"] or None)
        m = f["milestone"] or fallback
        if m:
            record(m, "alert", f["issue"], key=key, severity=f["severity"], text=redact(f["text"])[:300])
    for key in [k for k in open_ if k not in found and k not in unknown]:
        o = open_.pop(key)
        minutes = round((now - o.get("since", now)) / 60)
        monitor("cleared", f"cleared after {minutes} min: {o.get('text', key)}", o.get("severity", "routine"),
                key=key, milestone=o.get("milestone"), issue=o.get("issue"))
        m = o.get("milestone") or fallback
        if m:
            record(m, "alert_cleared", o.get("issue"), key=key, severity=o.get("severity"), minutes=minutes)
    seen = {k: v for k, v in seen.items() if k in found or k in unknown}
    write_json(ALERTS_FILE, {"seen": seen, "open": open_})
    if not privileged_group():
        for m, ending, last in ended_badly(now)[:1]:      # one at a time: it takes the lock
            start_retro_once(m, ending, last, now)
    status = read_json(STATUS_FILE, {})
    running = dispatcher_running()
    fresh = bool(running and status and now - status.get("t", 0) < 15 * 60)
    if fresh:
        text = (f"`{status.get('milestone')}`: {status.get('merged', 0)} merged, {len(status.get('sessions') or [])} "
                f"session(s) running, {status.get('parked', 0)} parked")
    else:
        text = "no build running" if not running else "a dispatcher runs; no status from it yet"
    monitor("status", text, dispatcher="running" if running else "none",
            milestone=status.get("milestone") if fresh else None,
            issues=status.get("issues") if fresh else None,
            sessions=status.get("sessions") if fresh else None,
            paused_until=status.get("paused_until") if fresh else None,
            alerts=[{"key": k, "severity": o.get("severity"), "text": o.get("text"), "since": round(o.get("since", now)),
                     "command": o.get("command") or None, "waits_owner": bool(o.get("waits_owner"))}
                    for k, o in open_.items()])
    return 0


def cmd_autostart() -> int:
    """`autostart`, then the health check of this clone (when `build.start` is `autostart` and
    this user is not privileged): the build user's 5-minute timer runs both."""
    try:
        return autostart()
    finally:            # also when autostart failed: that is when the owner most needs to hear
        if CONFIG.get("start") == "autostart" and not privileged_group():
            try:
                cmd_health()
            except Exception as e:  # noqa: BLE001 - a health check must never break autostart
                log(f"health check failed: {e}")


def autostart() -> int:
    """Run by the build user's timer, in its own clone, when `build.start` is `autostart`: start
    what the owner confirmed. Fast-forward the integration branch (not under a running build),
    then start, or queue, the open milestones every confirmed build contract page names, in the
    block's order. While any open milestone of the clone is stopped, nothing starts; a finished
    milestone counts again once one of its issues could start now; one with issues in flight and
    no dispatcher here is held for the owner, never taken over. Prints what it did.

    The clone is brought up to date first, whatever the start mode and even while its dispatcher
    unit restarts: a PR that turns autostart on, or a fix for a failing start, must reach it. If
    that changed this script, it runs again as the new version before deciding anything."""
    auto = CONFIG.get("start") == "autostart"
    if privileged_group():
        if not auto:    # the owner's own clone, say: never touched, nothing to report
            print("autostart: build.start is not `autostart` here, and this user is privileged; nothing to do")
            return 0
        print(f"autostart: refused, this user is privileged ({privileged_group()}); run it as the build user", file=sys.stderr)
        return 1
    running = dispatcher_running()
    if running:
        (BUILD_DIR / "autostart.json").unlink(missing_ok=True)    # a dispatcher is up: starts are working
        BLOCKED_FILE.unlink(missing_ok=True)
    else:
        problem = update_clone()
        if problem:
            # In session mode the clone only waits for the switch: say it quietly. In autostart
            # mode it matters, and a dispatcher stuck restarting must still be counted and reported.
            if not auto:
                print(f"autostart: {problem}; build.start is not `autostart` here, so nothing else to do")
                return 0
            print(f"autostart: {problem}; nothing started", file=sys.stderr)
            note = read_json(BLOCKED_FILE, {})
            ensure_build_dir()
            BLOCKED_FILE.write_text(json.dumps({"since": note.get("since") or time.time(), "reason": problem}))
            if not dispatcher_running() and unit_coming_up():    # asked again: one may have started meanwhile
                failed_start_note()
            return 1
        BLOCKED_FILE.unlink(missing_ok=True)
        if SELF.exists() and SELF.read_text() != SELF_TEXT and not os.environ.get("AUTOSTART_REEXEC"):
            # A kit update or a changed build config (build.start, ...) came in: decide as the new version.
            print("autostart: scripts/build.py changed; running it again as the new version")
            os.environ["AUTOSTART_REEXEC"] = "1"
            sys.stdout.flush()
            os.execv(sys.executable, [sys.executable, str(SELF), "autostart"])
    if CONFIG.get("start") != "autostart":
        print("autostart: build.start is not `autostart` here; `/build` starts builds in this repository")
        return 0
    if not CONFIG.get("build_contract"):
        print("autostart: build.build_contract is off; nothing is started without a confirmed page")
        return 0
    if not (UNIT_TEMPLATE.exists() and shutil.which("systemctl")):
        # Without the template unit a dispatcher is a transient unit: no restart after a crash,
        # gone after a reboot, and its milestone would sit held. Refuse, and say so once.
        print(f"autostart: refused, {UNIT_TEMPLATE} is missing; install claude-build@.service as this user "
              "(see docs/build-system.md)", file=sys.stderr)
        flag = BUILD_DIR / "autostart-no-unit"
        if not flag.exists() and push(f"{REPO}: autostart cannot start builds",
                                      f"{UNIT_TEMPLATE} is missing for the build user; install claude-build@.service."):
            ensure_build_dir()
            flag.write_text("told\n")
        return 1
    (BUILD_DIR / "autostart-no-unit").unlink(missing_ok=True)
    if not dispatcher_running() and unit_coming_up():    # asked again: not the tick-start value
        # The restart window. A dispatcher that fails at every start spends nearly all its time
        # here, so these runs count toward the "does not start" notice like failed starts do.
        print("autostart: this clone's dispatcher is restarting; nothing to do")
        failed_start_note()
        return 0
    try:
        open_titles = {m["title"] for m in gh_json("api", f"repos/{REPO}/milestones?state=open&per_page=100")
                       if m.get("state", "open") == "open"}
    except Exception as e:  # noqa: BLE001
        print(f"autostart: could not list the milestones: {e}", file=sys.stderr)
        return 1
    # A stop is repo-wide (a red integration branch, or the owner): while any open milestone of
    # this clone is stopped, nothing starts, whatever page it is on, until an explicit `start`.
    for path in sorted(BUILD_DIR.glob("state-*.json")):
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if data.get("stopped") and data.get("milestone") in open_titles:
            print(f"autostart: `{data['milestone']}` is stopped ({str(data['stopped']).splitlines()[0][:100]}); "
                  f"nothing starts until `scripts/build.py start '{data['milestone']}'` (or the milestone is closed)")
            return 0
    wanted: list[str] = []
    held: set[str] = set()
    waiting: dict[str, str] = {}    # milestone -> what every open issue of it waits on
    for rel in contract_pages() or []:
        text, _ = read_page(rel)
        if not text or page_defect(text):
            continue
        found = contract_confirmation(text)
        if not found or found.group(2) != contract_hash(text):
            continue
        for m in contract_block(text)[0]["milestones"]:
            st = State.load(m)
            if m not in open_titles:
                continue
            issues = milestone_issues(m)
            if st.stopped:
                print(f"autostart: `{m}` is stopped; nothing starts until `scripts/build.py start '{m}'`")
                return 0
            # Open issues only: a closed one may keep a stale flow label (a split, a failed relabel).
            in_flight = [i for i in issues if i.state == "OPEN" and i.labels & {"in-progress", "in-review"}]
            if not (running and m in read_roadmap()) and in_flight:
                # Issues in flight and no dispatcher of this clone on them: another clone builds it,
                # or a build that died left its labels. Autostart cannot tell which, so it never
                # takes over: it holds and tells the owner. A dispatcher of this clone restarts by
                # its unit (the template is required above) and a stopped one is held by its stop,
                # so a hold means two clones met, or the clone lost its state.
                print(f"autostart: `{m}` has issues in flight and no dispatcher here; held. If no other build "
                      "runs it, set its in-progress and in-review issues back to `ready`.")
                held.add(m)
                held_note(m)
                break
            mine = running and m in read_roadmap()
            ready_now = [] if mine and not st.finished else dispatchable_now(issues)
            if st.finished and not ready_now:
                continue    # finished, unless an issue could start now (the same rule `run` uses)
            wait = {} if mine or ready_now or under_way(st) else milestone_wait(m, issues)
            if wait:
                waiting[m] = wait_text(wait)
            problem = build_contract_problem(m)
            if problem:
                print(f"autostart: `{m}` cannot start: {problem}; its later milestones wait too")
                break
            if m not in wanted:
                wanted.append(m)
    release_held_notes(held)
    if held or not wanted:
        # Nothing was started, so no start failed: an old count must not swallow, or hurry, the
        # next "does not start" notice.
        (BUILD_DIR / "autostart.json").unlink(missing_ok=True)
    if held:
        # Like a stop, a hold is repo-wide: a start would rewrite the roadmap and stop the units.
        print(f"autostart: nothing starts while {', '.join(sorted(held))} is held")
        return 0
    if not wanted:
        print("autostart: nothing to start")
        return 0
    if all(m in waiting for m in wanted):
        # A start would only find every issue waiting on another milestone: once is enough, and
        # the dispatcher of that run told the owner. It starts once one of them could start.
        (BUILD_DIR / "autostart.json").unlink(missing_ok=True)
        print("autostart: nothing to start; " + "; ".join(f"`{m}` waits on {t}" for m, t in waiting.items()))
        for m, t in waiting.items():
            tell_waiting(State.load(m), t)    # no dispatcher may ever run to say it
        return 0
    if running and all(m in read_roadmap() for m in wanted):
        print(f"autostart: already building {', '.join(wanted)}")
        return 0
    if not running:
        failed_start_note()
    print(f"autostart: starting {', '.join(wanted)}")
    return cmd_start(wanted)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start"); s.add_argument("slugs", nargs="+")
    s.add_argument("--as-privileged-user", action="store_true",
                   help="start even though this user is in a privileged group (only when the owner asked for it)")
    sub.add_parser("autostart", help="start the open milestones of confirmed build contracts (the build user's timer runs this)")
    sub.add_parser("health", help="check this clone's build from outside the dispatcher and print monitor lines")
    s.add_argument("--restart", action="store_true", help="restart a running dispatcher instead of queueing")
    r = sub.add_parser("run"); r.add_argument("--milestone", action="append"); r.add_argument("--once", action="store_true")
    sub.add_parser("status"); sub.add_parser("stop")
    sub.add_parser("notify-test", help="send a test push to the notify URL of this repository or this machine")
    rt = sub.add_parser("retro", help="print the numbers of a milestone's build (where the time went, send-backs, parks)")
    rt.add_argument("milestone", nargs="?")
    re_ = sub.add_parser("retro-ended", help="the retro of a milestone that ended without finishing (health starts it)")
    re_.add_argument("milestone"); re_.add_argument("--ending", default="the dispatcher died with work in flight")
    re_.add_argument("--last", type=float, default=None)
    cp = sub.add_parser("check-plan", help="flag `Blocked by` lines between issues whose Files: lines do not overlap, "
                                           "and (with build.contract) issues the build would park for their contract")
    cp.add_argument("milestones", nargs="+", help="the milestone titles of the plan")
    stp = sub.add_parser("stats", help="the build's numbers: lead time by holder, live sessions, idle gaps, cost per role")
    stp.add_argument("milestone", nargs="?")
    stp.add_argument("--since", help="only events from this time on (ISO, e.g. 2026-11-12T00:00)")
    stp.add_argument("--json", action="store_true", help="the same data as JSON, to compare builds")
    ck = sub.add_parser("check-contract", help="say whether a build contract page is usable, and print what the build will enforce from it")
    ck.add_argument("path")
    cc = sub.add_parser("confirm-contract", help="record the owner's go on a build contract (docs/prd/<name>.contract.md)")
    cc.add_argument("path")
    cc.add_argument("--owner-said-go", action="store_true",
                    help="the owner typed go to /build after reading this contract; do not ask again")
    w = sub.add_parser("watch", help="follow every session of the build live in this terminal")
    w.add_argument("--recent", type=float, default=30, help="minutes back that count as running at the start")
    w.add_argument("--for", dest="duration", type=float, help="stop after this many seconds")
    a = ap.parse_args()
    if a.cmd == "start":
        return cmd_start(a.slugs, a.restart, a.as_privileged_user)
    if a.cmd == "autostart":
        return cmd_autostart()
    if a.cmd == "health":
        return cmd_health()
    if a.cmd == "run":
        return cmd_run(a.milestone, a.once)
    if a.cmd == "notify-test":
        if not notify_url():
            print(f"no notify URL: set build.notify_url in .ship-kit.yml, or put one in {HOST_DIR / 'notify_url'}")
            return 1
        push(f"{REPO}: test", "The build can reach your phone. Parks, pauses and finished milestones arrive here.")
        print(f"sent to {notify_url()}")
        return 0
    if a.cmd == "retro-ended":
        return cmd_retro_ended(a.milestone, a.ending, a.last)
    if a.cmd == "retro":
        ms = [a.milestone] if a.milestone else read_roadmap()
        for m_ in ms:
            print(f"## {m_}\n\n{retro_report(m_)}\n\n{github_counts(m_)}\n\n{stats_text(stats(m_))}")
        return 0
    if a.cmd == "check-plan":
        by_m = {m_: milestone_issues(m_) for m_ in a.milestones}
        flags, explained = plan_flags([i for m_ in a.milestones for i in by_m[m_]])
        flags += contract_flags(by_m)
        for f in flags:
            print(f"- {f}")
        if explained:
            print("Content dependencies between issues with disjoint files (show them in the gate):")
            for e in explained:
                print(f"  {e}")
        print(f"{len(flags)} problem(s) to explain or change." if flags
              else "plan ok: every Blocked by between disjoint files names the output it uses"
                   + (", and every issue has a usable contract." if CONFIG.get("contract") else "."))
        return 1 if flags else 0
    if a.cmd == "stats":
        since = dt.datetime.fromisoformat(a.since).timestamp() if a.since else None
        out = [stats(m_, since) for m_ in ([a.milestone] if a.milestone else read_roadmap())]
        print(json.dumps(out, indent=2) if a.json else "\n\n".join(stats_text(o) for o in out))
        return 0
    if a.cmd == "check-contract":
        try:
            text = Path(a.path).read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            print("not usable: it is not UTF-8 text", file=sys.stderr)
            return 1
        defect = page_defect(text)
        if defect:
            print(f"not usable: {defect}", file=sys.stderr)
            return 1
        print(contract_summary(text))
        return 0
    if a.cmd == "confirm-contract":
        return cmd_confirm_contract(Path(a.path), a.owner_said_go)
    if a.cmd == "watch":
        return cmd_watch(a.recent, a.duration)
    if a.cmd == "status":
        return cmd_status()
    return cmd_stop()


if __name__ == "__main__":
    sys.exit(main())
