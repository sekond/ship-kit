"""How long each phase of a build took (#405): one line per event in the owner's state folder, and the
summary's small table. The file holds numbers, phase names, times and provider names, and nothing else:
no title, no text of an issue, no command, no log. Nothing here may stop a build: a line that cannot be
written is left out, and a table that cannot be made is left out of the summary."""
import datetime as dt
import functools
import json
import os
import re
import secrets
from pathlib import Path

PLANNING = ("plan", "preflight", "go")        # /build's own steps: snapshot taken, freeze passed, verify after `go`
MACHINE = ("worker", "revision", "checks", "review", "advisor")   # the phases that take the machine's time
PHASES = (*PLANNING, *MACHINE, "merge", "blocked", "limit")       # merge and blocked are moments; limit is a pause
KINDS = {"worker": "worker", "reviewer": "review", "advisor": "advisor"}   # a session's kind and its phase
PROVIDER = re.compile(r"[a-z0-9][a-z0-9._-]{0,39}")
RUN = secrets.token_hex(4)                    # one per start of the loop: a restart writes under a new one


def path(root: Path) -> Path:
    """Beside the loop's own record (build_session.authors): the owner's home, which no session reads."""
    return Path.home() / ".local/state/claude-build" / Path(root).name / "timing.jsonl"


def stamp(when) -> str:
    return when.astimezone(dt.timezone.utc).isoformat(timespec="seconds")


def record(root, phase, start, end=None, issue=None, provider="", milestone=None, issues=(), run=RUN) -> bool:
    """Append one event. Only what the names say gets in: a known phase, whole numbers, two times, a
    provider's name. Anything else is dropped, and a failure writes nothing and raises nothing."""
    try:
        if phase not in PHASES:
            return False
        row = {"run": run if re.fullmatch(r"[0-9a-f]{8}", str(run)) else "", "phase": phase,
               "start": stamp(start), "end": stamp(end or start)}
        if type(issue) is int:
            row["issue"] = issue
        if type(milestone) is int:
            row["milestone"] = milestone
        if issues:
            row["issues"] = sorted(n for n in issues if type(n) is int)
        if isinstance(provider, str) and PROVIDER.fullmatch(provider):
            row["provider"] = provider
        target = path(root)
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with os.fdopen(os.open(target, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600), "a") as out:
            out.write(json.dumps(row, sort_keys=True) + "\n")
        return True
    except (OSError, ValueError, TypeError, AttributeError):
        return False


def read(root) -> list[dict]:
    """The events in the order they were written. A line that is not an event of this module is skipped."""
    rows = []
    try:
        lines = path(root).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return rows
    for line in lines:
        try:
            row = json.loads(line)
            row["start"], row["end"] = (dt.datetime.fromisoformat(row[key]) for key in ("start", "end"))
            if row["phase"] in PHASES and row["start"].tzinfo and row["end"] >= row["start"]:
                rows.append(row)
        except (ValueError, TypeError, KeyError, AttributeError):
            continue
    return rows


def wrap(loop, one_session, wait_checks, block, finish):
    """The loop's four steps, each writing its event. They behave as before: an event is written also when
    a step raises, and writing it never raises."""
    limited = {}                              # (kind, issue): when a session ended at a usage limit

    @functools.wraps(one_session)
    def timed_session(kind, n, *args, **kwargs):
        start, result = loop.now(), None
        if (kind, n) in limited:              # the loop slept until the reset and repeats the step
            record(loop.ROOT, "limit", limited.pop((kind, n)), start, n)
        try:
            result = one_session(kind, n, *args, **kwargs)
            return result
        finally:
            end, phase = loop.now(), KINDS.get(kind)
            if phase == "worker" and any(e["run"] == RUN and e.get("issue") == n and e["phase"] == "review"
                                         for e in read(loop.ROOT)):
                phase = "revision"            # a worker session after this run's review of the issue
            if phase:
                record(loop.ROOT, phase, start, end, n, str(loop.used.get(n, {}).get(kind, "")).split(" ")[0])
            if result and result[1]:
                limited[(kind, n)] = end

    @functools.wraps(wait_checks)
    def timed_checks(sha, st, *args, **kwargs):
        start = loop.now()
        try:
            return wait_checks(sha, st, *args, **kwargs)
        finally:
            record(loop.ROOT, "checks", start, loop.now(), getattr(st, "number", None))

    @functools.wraps(block)
    def timed_block(st, *args, **kwargs):
        record(loop.ROOT, "blocked", loop.now(), issue=getattr(st, "number", None))
        return block(st, *args, **kwargs)

    @functools.wraps(finish)
    def timed_finish(n, *args, **kwargs):
        record(loop.ROOT, "merge", loop.now(), issue=n)
        return finish(n, *args, **kwargs)

    return timed_session, timed_checks, timed_block, timed_finish


def seconds(spans) -> float:
    """The time the spans cover together: two that overlap are counted once."""
    total, reach = 0.0, None
    for start, end in sorted(spans):
        if reach is None or start > reach:
            total, reach = total + (end - start).total_seconds(), end
        elif end > reach:
            total, reach = total + (end - reach).total_seconds(), end
    return total


def waits(events, run=RUN) -> tuple[dict, list]:
    """What this run waited for the owner: per issue, the time since an earlier run last touched it (a
    block, an interruption), and the spans the total is made of. Those are the per-issue ones and, for a
    plan's first run, the time from the passed preflight to the first step after the owner's `go`."""
    before, spans, first = {}, [], {}
    mine = [i for i, e in enumerate(events) if e["run"] == run and e["phase"] not in PLANNING]
    for i in mine:
        first.setdefault(events[i].get("issue"), i)
    for issue, i in first.items():
        earlier = [e["end"] for e in events[:i] if e.get("issue") == issue and e["run"] != run
                   and e["phase"] not in PLANNING]
        if issue is not None and earlier and events[i]["start"] > max(earlier):
            before[issue] = (events[i]["start"] - max(earlier)).total_seconds()
            spans.append((max(earlier), events[i]["start"]))
    if mine:
        issues, planned = {n for n in first if n is not None}, events[:mine[0]]
        go = next((i for i in range(len(planned) - 1, -1, -1) if planned[i]["phase"] == "go"
                   and issues & set(planned[i].get("issues", ()))), None)
        # A restart finds its issues' events of the first run after the `go`: that wait is counted there.
        if go is not None and not any(e["phase"] not in PLANNING and e.get("issue") in issues for e in planned[go:]):
            asked = next((e for e in reversed(planned[:go]) if e["phase"] == "preflight"
                          and e.get("milestone") == planned[go].get("milestone")), None)
            if asked and planned[go]["start"] > asked["end"]:
                spans.append((asked["end"], planned[go]["start"]))
    return before, spans


def spell(amount: float) -> str:
    minutes = amount / 60
    return f"{minutes:.1f} min" if minutes < 60 else f"{int(minutes // 60)} h {int(minutes % 60)} min"


def table(loop, rows) -> list[str]:
    """The summary's lines on time: two totals and one row per issue this run worked on; [] when it
    worked on none, or when anything here fails."""
    try:
        events = read(loop.ROOT)
        mine = [e for e in events if e["run"] == RUN and e["phase"] not in PLANNING]
        if not mine:
            return []
        before, spans = waits(events)
        spent = {}
        for e in mine:
            took = spent.setdefault(e.get("issue"), {})
            took[e["phase"]] = took.get(e["phase"], 0.0) + (e["end"] - e["start"]).total_seconds()
        machine = sum(took.get(phase, 0.0) for took in spent.values() for phase in MACHINE)
        paused = sum(took.get("limit", 0.0) for took in spent.values())
        lines = ["", f"**Time.** The machine worked {spell(machine)}. Waiting for the owner before that: "
                     f"{spell(seconds(spans))}." + (f" Paused at a usage limit: {spell(paused)}." if paused else ""), "",
                 "| Issue | " + " | ".join(phase.capitalize() for phase in MACHINE) + " | Waited before |",
                 "|---" * (len(MACHINE) + 2) + "|"]
        for r in rows:
            took = spent.get(r.number)
            if took is None:
                continue
            cells = [f"{took[phase] / 60:.1f}" if phase in took else "-" for phase in MACHINE]
            waited = f"{before[r.number] / 60:.1f}" if r.number in before else "-"
            lines.append(f"| #{r.number} | " + " | ".join(cells) + f" | {waited} |")
        return lines + ["", "Minutes per phase in this run. Revision: worker sessions after a review. Waited before: "
                            "the time since an earlier run last worked on the issue. The owner's wait counts "
                            "overlapping spans once and, in a plan's first run, the time from the passed preflight "
                            "to the first step after `go`."]
    except Exception:  # noqa: BLE001 — the summary is posted with or without these lines
        return []
