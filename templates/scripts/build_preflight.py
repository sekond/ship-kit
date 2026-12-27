#!/usr/bin/env python3
"""The /build preflight (step 5): what would stop or mislead the serial loop, checked on the planned
issues before the owner's `go`. Run it in the main checkout, where the loop runs (`.env` and
scripts/build_serial.py are read from there):

    python3 scripts/build_preflight.py .build/issues-<name>.json

The JSON is the milestone's open issues as /build fetched them (number, title, body). It prints names,
never values, then `preflight: ok` (exit 0) or one problem per line (exit 1).

Besides secrets, blockers and cycles, three checks catch issue text that blocked issues in the first
real serial build (#255, Wattlas milestone 58):
- ripple: an issue that changes a data file a builder writes names the outputs
  `build.contract_generated` says data changes ripple into, or says why they stay as they are;
- producers: an issue that changes a data file lists the builder that writes it, or says
  "<builder> unchanged";
- removed text: a quoted string the issue removes or replaces, that a test of one of its pages asserts,
  comes with that test's name, so the issue says how the test changes.
"""
from __future__ import annotations

import fnmatch
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

DATA_PATHS = ["site/data/", "data/"]                  # build.preflight_data_paths
BUILDER_GLOBS = ["pipeline/builders/*.py"]            # build.preflight_builder_globs
TEST_PATHS = ["tests", "pipeline/tests", "functions/test"]   # build.preflight_test_paths
IGNORE = []                                           # build.preflight_ignore: data files rebuilt as a side effect
FILES = re.compile(r"^[ \t>*-]*\**Files\**:\**[ \t]*(.+)$", re.I | re.M)
CUE = re.compile(r"replac|remov|instead of|no longer|none of|placeholder|\bdrop", re.I)
WRITE = re.compile(r"\b(?:OUT|out|DEST|TARGET)\w*|(?i:write|dump)")   # "Writes site/data/x.json" in a docstring
QUOTED = re.compile(r'["“„]([^"“”\n]{5,80})["”“]')
SECRET = re.compile(r"\b[A-Z][A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD)\b")


def load_loop():
    spec = importlib.util.spec_from_file_location("loop", "scripts/build_serial.py")
    loop = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loop)
    return loop


def files_of(body: str) -> list[str]:
    """The paths on an issue's `Files:` lines: the first word of each comma-separated item."""
    out = []
    for line in FILES.findall(body):
        for item in line.split(","):
            word = item.strip().strip("`").split(" ")[0].strip("`")
            if "/" in word or "." in word:
                out.append(word)
    return out


def git_grep(text: str, paths: list[str], ignore_case: bool = False) -> list[str]:
    paths = [p for p in paths if any(Path().glob(p)) or Path(p).exists()]
    if not paths:
        return []
    args = ["git", "grep", "-l", "-F"] + (["-i"] if ignore_case else []) + ["-e", text, "--", *paths]
    out = subprocess.run(args, capture_output=True, text=True)
    return out.stdout.split() if out.returncode == 0 else []


def is_data(path: str, data_paths: list[str]) -> bool:
    return path.endswith((".json", ".csv")) and any(path.startswith(d) for d in data_paths)


def writers(f: str, n: int, issues: dict, globs: list[str]) -> set[str]:
    """The one builder that writes data file f, or none. On main: a builder whose line naming the file also
    says OUT, out, DEST, TARGET, write or dump (any case); a file several builders write is a hub and has none. In this
    milestone: a builder on another issue's Files: line whose name matches the file (build_storage_map
    writes storage_map_de.json) and whose issue names the file."""
    name, stem, found = Path(f).name, Path(f).stem, set()
    for p in git_grep(name, globs):
        lines = [x for x in Path(p).read_text(errors="replace").splitlines() if name in x]
        if any(WRITE.search(x) for x in lines):
            found.add(p)
    for m, other in issues.items():                # a builder planned in this milestone, not on main yet
        if m != n and name in (other.get("body") or ""):
            found |= {p for p in files_of(other.get("body") or "") if any(fnmatch.fnmatch(p, g) for g in globs)
                      and Path(p).stem.removeprefix("build_") in stem}
    return found if len(found) == 1 else set()


def ripple(n: int, body: str, files: list[str], gens: list[str], data: list[str]) -> list[str]:
    data = [f for f in data if not any(fnmatch.fnmatch(f, g) for g in gens)]
    if not data or not gens:
        return []
    tokens = files + re.findall(r"[\w./*-]+\.\w+", body)
    missing = [g for g in gens if g not in body and not any(fnmatch.fnmatch(t, g) for t in tokens)]
    return [f"#{n}: changes {data[0]} but does not name what data changes ripple into ({', '.join(missing)}, "
            "build.contract_generated): add them to Files: or the Done-when, or say why they stay as they are"
            ] if missing else []


def builders(n: int, body: str, files: list[str], written: dict[str, set[str]]) -> list[str]:
    problems = []
    for f, found in written.items():
        for p in sorted(found - set(files)):
            stem = Path(p).stem
            if not re.search(rf"{re.escape(stem)}\b[^\n]*\bunchanged\b", body, re.I):
                problems.append(f"#{n}: changes {f}, which {p} writes, but {p} is not on its Files: line: "
                                f"add it if a fix may be needed, or write \"{stem} unchanged\" with the reason")
    return problems


def removed_text(n: int, body: str, files: list[str], test_paths: list[str]) -> list[str]:
    pages = [x for f in files if f.endswith(".html") for x in (Path(f).name, "/" + Path(f).stem)]
    problems, seen = [], set()
    for line in body.splitlines():
        if not CUE.search(line):
            continue
        for text in QUOTED.findall(line):
            text = text.strip().rstrip("…").rstrip(".").strip()
            if (" " not in text and len(text) < 12) or text.lower() in seen:
                continue
            seen.add(text.lower())
            for test in git_grep(text, test_paths, ignore_case=True):
                source = Path(test).read_text(errors="replace")
                if Path(test).name not in body and any(page in source for page in pages):
                    problems.append(f"#{n}: removes or replaces \"{text}\", which {test} asserts: name that test "
                                    "and say how it changes")
    return problems


def secrets(n: int, body: str, loop, have: set[str]) -> list[str]:
    read = loop.needs_env({"body": body})            # the loop's own reading: these names are handed over
    problems = [f"#{n}: {x} is not in .env" for x in read if x not in have]
    for line in body.splitlines():
        if loop.NEEDS.match(line):
            problems += [f"#{n}: env:{x} is on a Needs line the loop does not read, so it is not handed over "
                         f"(write `Needs: env:NAME`, names separated by commas, semicolons or spaces): "
                         f"{line.strip()[:60]}"
                         for x in dict.fromkeys(re.findall(r"env:([A-Za-z_]\w*)", line, re.I)) if x not in read]
        elif re.match(r"[\W\d]*needs\W", line, re.I) and re.search(r"env:", line, re.I):
            problems.append(f"#{n}: a Needs line the loop ignores (write `Needs: env:NAME`): {line.strip()[:60]}")
    problems += [f"#{n}: names {x}, which is not in .env (a secret? then on a Needs: line and in .env)"
                 for x in sorted(set(SECRET.findall(body)) - have)]
    return problems


def blocked(n: int, issue: dict, loop, issues: dict) -> list[str]:
    problems = []
    for b in loop.blockers(issue):
        if b in issues:
            continue
        row = loop.live_issue(b)
        if not row or row["state"] == "MISSING":
            problems.append(f"#{n}: Blocked by #{b}, which cannot be read (does it exist?)")
        elif row["state"] != "CLOSED":
            problems.append(f"#{n}: Blocked by #{b}, open outside this milestone")
        elif row.get("stateReason") != "COMPLETED":
            problems.append(f"#{n}: Blocked by #{b}, closed without completion ({row.get('stateReason')})")
    return problems


def cycle(issues: dict, loop) -> list[str]:
    visited = set()

    def walk(n, path=()):
        if n in path:
            return path[path.index(n):] + (n,)
        if n in visited:
            return None
        visited.add(n)
        return next((c for b in loop.blockers(issues[n]) if b in issues for c in [walk(b, path + (n,))] if c), None)
    found = next((c for n in issues for c in [walk(n)] if c), None)
    return ["Blocked by cycle: " + " -> ".join(f"#{x}" for x in found)] if found else []


def check(loop, issues) -> int:
    cfg = loop.CONFIG
    issues = {i["number"]: i for i in issues
              if not (i.get("title") or "").startswith(loop.TRACKING_PREFIX)}   # as the loop skips `Build: …`
    env = open(".env").read() if os.path.isfile(".env") else ""
    have = set(re.findall(r"^\s*(?:export\s+)?([A-Za-z_]\w*)\s*=", env, re.M))
    data_paths = cfg.get("preflight_data_paths") or DATA_PATHS
    globs = cfg.get("preflight_builder_globs") or BUILDER_GLOBS
    test_paths = cfg.get("preflight_test_paths") or TEST_PATHS
    problems = []
    print("required_checks:", ", ".join(cfg.get("required_checks") or []) or "NOT SET")
    if not set(cfg.get("required_checks") or []) - {loop.review_gate.METADATA}:
        problems.append("build.required_checks is not set: the loop refuses to start")
    try:                                          # what a run on this plan may start and spend (#441)
        print("run ceiling:", loop.ceiling.describe(cfg))
    except ValueError as e:
        problems.append(f"{e}: the loop refuses to start")
    if not issues:                                # GitHub's listing lags behind issues filed seconds before
        problems.append("no open issue in the file: the milestone listing may lag right after filing; fetch the "
                        "issues again in a minute, and check the milestone number")
    for n, issue in sorted(issues.items()):
        body = issue.get("body") or ""
        files = files_of(body)
        problems += secrets(n, body, loop, have) + blocked(n, issue, loop, issues)
        data = [f for f in files if is_data(f, data_paths) and "*" not in f
                and not any(fnmatch.fnmatch(f, g) for g in cfg.get("preflight_ignore") or IGNORE)]
        written = {f: w for f in data for w in [writers(f, n, issues, globs)] if w}
        problems += ripple(n, body, files, cfg.get("contract_generated") or [], list(written))
        problems += builders(n, body, files, written) + removed_text(n, body, files, test_paths)
    problems += cycle(issues, loop)
    print("\n".join(problems) or "preflight: ok")
    return 1 if problems else 0


BRIEF = """You review the plan of a software build before AI workers implement it unattended: one issue at a
time, blockers first, each to a PR that a fresh reviewer and CI must pass. Below are the PRD and the
issues; you cannot read the code, so judge this text. Find what would make the build fail or deliver
the wrong thing: gaps, contradictions, Done-when boxes no command could check, issues too large for one
session, a missing `Blocked by` where one issue needs another's output, secrets or sources the plan
does not name, and risks it ignores. Do not restate what is fine. List concrete points, most important
first, each with what to change. Include a sentence explaining your assessment even if sound.
Finish with the scope line copied exactly below, then `VERDICT: SOUND` or `VERDICT: REVISE` on its own line."""


def post(url, body, timeout):
    """Return the raw response or a terminal transport failure. Keep ambiguous replies for inspection."""
    result = subprocess.run(["curl", "-q", "-s", "--proto", "=http,https", "-m", str(timeout),
                             "-H", "Content-Type: application/json", "--data-binary", "@-",
                             "-w", "%{http_code}", "--", url], input=body, capture_output=True)
    data, status = result.stdout[:-3], result.stdout[-3:]
    if status == b"202":
        raise ValueError("council pending: inspect the existing conversation")
    code = int(status)
    if code and not (200 <= code < 300 or code in (408, 429) or 500 <= code < 600):
        raise ValueError(f"unexpected council HTTP {code}")
    if result.returncode:
        reason = {5: "unreachable", 6: "unreachable", 7: "unreachable", 28: "timeout",
                  52: "no response", 56: "unreachable"}.get(result.returncode)
        if not reason or data.strip():
            raise ValueError("incomplete council exchange")
        return None, reason
    if not data.strip():
        if code in (408, 429) or 500 <= code < 600:
            return None, f"HTTP {code}"
        if 200 <= code < 300:
            return None, "no response"
    if not 200 <= code < 300:
        raise ValueError(f"unexpected council HTTP {code}")
    return data, None


def exchange(reference, payload):
    url = os.getenv("LLM_COUNCIL_URL")
    if not url:
        try:
            addresses = subprocess.check_output(["tailscale", "ip", "-4"], text=True, timeout=15).split()
        except subprocess.TimeoutExpired:
            return None, "timeout"
        except (OSError, subprocess.CalledProcessError):
            return None, "unreachable"
        if not addresses:
            return None, "unreachable"
        url = f"http://{addresses[0]}:3020"
    api = url.rstrip("/") + "/api/conversations"
    response, reason = post(api, b"{}", 30)
    if reason:
        return None, reason
    created = json.loads(response)
    key = created.get("id") if isinstance(created, dict) else None
    if not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", key):
        raise ValueError("invalid council conversation")
    with reference.open("x", encoding="utf-8") as out:
        out.write(key)
    return post(f"{api}/{key}/message", payload, 2400)


def consult(root, name, proposal, rows):
    """Persist the request before contacting the council. Never overwrite an earlier attempt."""
    base = root / ".build" / f"council-{name}"
    pending, part, request, report, failure = (base.with_suffix(ext) for ext in
                                               (".pending", ".part", ".in.json", ".json", ".failure"))
    note = root / "docs/prd" / f"{name}.council.md"
    if any(p.exists() for p in (pending, part, request, report, failure, base.with_suffix(".id"), note)):
        raise ValueError("existing council attempt: inspect before retrying")
    prd = (root / "docs/prd" / f"{name}.md").read_text(encoding="utf-8")
    prompt = (f"{BRIEF}\nScope: {proposal}\n\n===== PRD =====\n{prd}\n===== Issues =====\n"
              + json.dumps(rows, ensure_ascii=False))
    payload = json.dumps({"content": prompt}).encode()
    with request.open("xb") as out:
        pending.touch(exist_ok=False)
        out.write(payload)
    response, reason = exchange(base.with_suffix(".id"), payload)
    if reason:
        part.write_bytes(json.dumps({"scope": proposal, "reason": reason}).encode())
        part.replace(failure)
    else:
        part.write_bytes(response)
        part.replace(report)
    pending.unlink()


def route_gate(loop, mode, number, expected, head, *args):
    """V3 receives an explicit owner digest. Never upgrade a v2 scope in place."""
    routing = loop.helper("build_routing")
    _, rows = loop.scope.snapshot(loop, number)
    data = routing._committed(loop, number, head, expected)
    if ({t["issue"]: t["task"] for t in data["tasks"]} != {r["number"]: routing.digest(r) for r in rows}
            or not set(loop.CONFIG["required_checks"]).issubset(data["checks"]) or check(loop, rows)):
        raise ValueError("unapproved scope or checks")
    if loop.head_checks(head)[0] != "green":
        raise ValueError("scope checks must pass")
    if mode == "route-pin":
        pr, *prior = args
        if len(prior) > 1:
            raise ValueError("expected PR and optional prior commit")
        routing.pin(loop, data, expected, head, pr, rows, prior=prior[0] if prior else "0"*40)
    elif mode != "route-verify" or args:
        raise ValueError("unexpected route gate arguments")
    print(json.dumps(data, sort_keys=True))
    return 0


def main(argv: list[str]) -> int:
    loop = load_loop()
    if argv[1:] == ["--providers"]:
        print(json.dumps(loop.helper("build_access").diagnostics(), sort_keys=True))
        return 0
    scope = loop.scope
    if len(argv) == 2:                            # offline checks on an existing JSON file
        return check(loop, json.loads(Path(argv[1]).read_text()))
    try:
        if argv[1] in ("route-verify", "route-pin"):
            return route_gate(loop, argv[1], int(argv[2]), *argv[3:])
        mode, number, name, *args = argv[1:]
        number = int(number)
        scope.documents(loop.ROOT, name)           # check the PRD path before using the name
        path = Path(f".build/issues-{name}.json")
        milestone, rows = scope.snapshot(loop, number, marked=True)
        if mode == "snapshot":
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(scope.encode(rows))
            plan = scope.proposal(loop, milestone, name, rows)
            print("proposal", scope.proposal_id(plan), "report", scope.risk.report(loop.ROOT, name)[1])
            print("council required:", ", ".join(plan["risks"]) or "no")
            loop.timing.record(loop.ROOT, "plan", loop.now(), milestone=number, issues=[row["number"] for row in rows])
            return 0
        if rows != json.loads(path.read_bytes()):
            raise ValueError("issues changed after consultation")
        if mode == "consult":
            plan = scope.proposal(loop, milestone, name, rows)
            key = scope.proposal_id(plan)
            if args != [key]:
                raise ValueError("council proposal changed")
            consult(loop.ROOT, name, key, rows)
            raw, receipt = scope.risk.report(loop.ROOT, name)
            outage = scope.risk.unavailable(loop.ROOT, name, key, raw, receipt)
            print("Council unavailable: " + outage["reason"] if outage else "Read the council report")
            return 0
        data = scope.manifest(loop, milestone, name, rows)
        output = Path(scope.filename(number))
        if mode == "freeze":
            if check(loop, rows):
                return 1
            output.write_bytes(scope.encode(data))
            if data["decision"]["kind"] == "unavailable":
                print("Continuing without council review:", data["decision"]["reason"])
            print("risk decision:", data["decision"]["kind"], ", ".join(data["risks"]))
            tasks = {i["number"]: i for i in data["tasks"]}
            print(f"{output} for milestone #{number} {milestone['title']}")
            for n in scope.dependency_order(tasks, list(tasks)):
                deps = ", ".join(f"#{b}" for b in tasks[n]["blockers"])
                print(f"#{n} {tasks[n]['title']}" + (f" (Blocked by {deps})" if deps else ""))
            loop.timing.record(loop.ROOT, "preflight", loop.now(), milestone=number, issues=list(tasks))   # asked for `go`
        elif mode in ("verify", "pin"):
            if output.read_text(encoding="utf-8").encode() != scope.encode(data):
                raise ValueError("manifest, PRD or review decisions changed")
            scope.compare_commit(loop.sh, args[0], data)
            if check(loop, rows):
                return 1
            if mode == "verify":
                status, names, _ = loop.head_checks(args[0])
                if status != "green":
                    raise ValueError(f"PRD checks {status}: {', '.join(names)}")
                loop.timing.record(loop.ROOT, "go", loop.now(), milestone=number,      # the first step after the owner's `go`
                                   issues=[task["number"] for task in data["tasks"]])
            if mode == "pin":
                scope.pin(loop, data, *args)
        else:
            raise ValueError("expected snapshot, consult, freeze, verify or pin")
        return 0
    except (OSError, ValueError, TypeError, IndexError, KeyError, subprocess.CalledProcessError) as e:
        print(f"Cannot approve snapshot ({e}). Repeat /build preflight and owner approval.")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
