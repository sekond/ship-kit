#!/usr/bin/env python3
"""Ask the LLM council (karpathy/llm-council, self-hosted) for a verdict.

    python3 scripts/council.py --purpose spec  --file docs/prd/v2.md --file ROADMAP.md --out docs/prd/v2.council.md
    python3 scripts/council.py --purpose merge --file issue.md --file pr.diff --out .build/council-pr-41.md
    python3 scripts/council.py --purpose ask   "Should the reminder endpoint be polled or pushed?" --file notes.md

Several models answer on their own, rank each other's answers anonymously, and a chairman
model writes the verdict. This script sends one question with the given files to the
council's HTTP API and prints a short report: the verdict, the chairman's synthesis, the
ranking, and every member who disagreed with the chairman.

The council is a brake: it runs at the spec gate (`build.council.spec`) and before risky
merges (`build.council.risky_merge`), never per task. Its URL is `LLM_COUNCIL_URL` or
`build.council.url`. Rendered by ship-kit; edit the template, not this copy.

Exit codes: 0 a verdict, 2 the council could not be reached or gave no verdict (the caller
goes on without it and says so), 1 bad arguments.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

CONFIG = json.loads(r'''@@BUILD_JSON@@''').get("council", {})
MAX_CONTEXT = 150_000  # characters of attached files; the rest is cut with a note

PURPOSES = {
    "spec": {
        "verdicts": ("SOUND", "REVISE"),
        "brief": (
            "You review the plan of a software build before an autonomous team of AI workers "
            "implements it. Below are the product requirements (PRD), the roadmap of milestones "
            "and the issues cut from it. Find what would make the build fail or deliver the "
            "wrong thing: gaps, contradictions, acceptance criteria a reviewer could not check, "
            "issues too large for one session, missing dependencies between issues, a milestone "
            "that leaves nothing the owner can try, and risks the plan ignores. Two issues whose "
            "`Files:` lines overlap (in the default files mode), or with a `Serialise with:` line, never run at the same time "
            "already; ask for `Blocked by:` only where one issue needs another's output. Do not restate "
            "what is fine. List concrete points, most important first, each with what to change."
        ),
    },
    "merge": {
        "verdicts": ("APPROVE", "BLOCK"),
        "brief": (
            "You review a pull request that touches a risky part of a codebase (for example a "
            "database migration, security, or deleting data) before it is merged without a "
            "human. Below are a context file (where the PR lands, what it depends on and whether that "
            "is merged already, what else it changes, which tests it touches), the issue with its acceptance "
            "criteria and the diff. Do not report as missing what the context says is already merged. Find what would lose or corrupt data, break existing users, open a "
            "security hole, or fail the acceptance criteria. Ignore style. List concrete points, "
            "each with file and line and what fixed looks like. For each point, say whether the behaviour "
            "already exists on the base branch (the context shows the risky files before the PR, with line "
            "numbers): a point about behaviour that predates the PR is non-blocking unless the PR makes it "
            "worse. A fix that contradicts a Done-when box or a trade-off the PRD settles is a conflict with "
            "the issue, for the reviewer to note: never a reason for BLOCK. BLOCK only for a point that is "
            "new in this PR or made worse by it, and would cause one of the harms above."
        ),
    },
    "ask": {
        "verdicts": ("YES", "NO"),
        "brief": "Answer the question below. Weigh the alternatives and say which one you would take.",
    },
}


def build_prompt(purpose: str, question: str, files: list[Path]) -> str:
    p = PURPOSES[purpose]
    parts = [p["brief"]]
    if question:
        parts += ["", "Question:", question]
    budget = MAX_CONTEXT
    for f in files:
        text = f.read_text(errors="replace")
        if len(text) > budget:
            text = text[:max(0, budget)] + f"\n[… cut: {len(text) - budget} more characters]"
        budget -= len(text)
        parts += ["", f"===== {f.name} =====", text]
    good, bad = p["verdicts"]
    parts += ["", f"End your answer with exactly one line: `VERDICT: {good}` or `VERDICT: {bad}`."]
    return "\n".join(parts)


def verdict_of(text: str, allowed: tuple[str, str]) -> str | None:
    found = re.findall(r"VERDICT:\s*\**\s*(" + "|".join(allowed) + r")\b", text or "", re.I)
    return found[-1].upper() if found else None


def post(url: str, payload: dict, timeout: float) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def ask(base: str, prompt: str, timeout: float) -> dict:
    conv = post(f"{base}/api/conversations", {}, 30)
    return post(f"{base}/api/conversations/{conv['id']}/message", {"content": prompt}, timeout)


def report(purpose: str, result: dict) -> tuple[str, str | None]:
    allowed = PURPOSES[purpose]["verdicts"]
    chair = result.get("stage3") or {}
    members = result.get("stage1") or []
    votes = {m.get("model", "?"): verdict_of(m.get("response", ""), allowed) for m in members}
    verdict = verdict_of(chair.get("response", ""), allowed)
    if verdict is None:  # the chairman forgot the line: the members' majority decides
        counted = [v for v in votes.values() if v]
        if counted:
            verdict = max(allowed, key=counted.count)
    ranking = (result.get("metadata") or {}).get("aggregate_rankings") or []
    lines = [f"**Council: {verdict or 'no verdict'}**  ·  "
             f"{sum(1 for v in votes.values() if v == verdict)} of {len(members)} members agree  ·  "
             f"chairman {chair.get('model', '?')}", ""]
    lines += [chair.get("response", "").strip(), ""]
    if ranking:
        lines.append("Ranking (anonymous peer review, lower is better): " + ", ".join(
            f"{r['model']} {r['average_rank']:.2f}" for r in ranking))
        lines.append("")
    claude = [m.get("model", "") for m in members if m.get("model", "").startswith("anthropic/")]
    if claude:
        lines += [f"Note: {', '.join(claude)} is a Claude model, like the workers and the reviewer. A member from "
                  "another vendor sees what they miss; swap it in the council's config.py.", ""]
    dissent = [m for m in members if votes.get(m.get("model")) not in (verdict, None)]
    if dissent:
        lines.append("**Dissent**")
        for m in dissent:
            text = m.get("response", "").strip()
            lines += ["", f"*{m.get('model')}* ({votes[m.get('model')]}):", text[:1500] + (" …" if len(text) > 1500 else "")]
    remember(purpose, verdict, sum(1 for v in votes.values() if v == verdict), len(members))
    return "\n".join(lines).rstrip() + "\n", verdict


def remember(purpose: str, verdict: str | None, agree: int, members: int) -> None:
    """One line per council call in the main checkout's .build/council.jsonl, for the retro."""
    import subprocess
    import time
    try:
        common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                                capture_output=True, text=True, timeout=10).stdout.strip()
        if not common:
            return
        build_dir = Path(common).parent / ".build"
        build_dir.mkdir(exist_ok=True)
        if not (build_dir / ".gitignore").exists():
            (build_dir / ".gitignore").write_text("*\n")
        with open(build_dir / "council.jsonl", "a") as fh:
            fh.write(json.dumps({"t": round(time.time()), "purpose": purpose, "verdict": verdict,
                                 "agree": agree, "members": members}) + "\n")
    except Exception:  # noqa: BLE001 — bookkeeping only
        pass


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--purpose", choices=sorted(PURPOSES), required=True)
    ap.add_argument("--file", action="append", type=Path, default=[], help="attach a file (repeatable)")
    ap.add_argument("--out", type=Path, help="also write the report here")
    ap.add_argument("question", nargs="?", default="")
    args = ap.parse_args(argv)
    missing = [str(f) for f in args.file if not f.is_file()]
    if missing:
        print(f"council: no such file: {', '.join(missing)}", file=sys.stderr)
        return 1
    if args.purpose == "ask" and not args.question:
        print("council: --purpose ask needs a question", file=sys.stderr)
        return 1
    base = (os.environ.get("LLM_COUNCIL_URL") or CONFIG.get("url") or "").rstrip("/")
    if not base:
        print("council: not configured — set LLM_COUNCIL_URL or build.council.url", file=sys.stderr)
        return 2
    timeout = float(CONFIG.get("timeout_min", 10)) * 60
    try:
        result = ask(base, build_prompt(args.purpose, args.question, args.file), timeout)
    except (urllib.error.URLError, OSError, ValueError, KeyError) as e:
        print(f"council: unreachable at {base}: {e}", file=sys.stderr)
        return 2
    text, verdict = report(args.purpose, result)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        # A temp file in the same directory, then a rename: a writer that dies leaves no cut file.
        tmp = args.out.with_name(f".{args.out.name}.{os.getpid()}.tmp")
        try:
            tmp.write_text(text)
            os.replace(tmp, args.out)
        finally:
            tmp.unlink(missing_ok=True)
    print(text, end="")
    return 0 if verdict else 2


if __name__ == "__main__":
    sys.exit(main())
