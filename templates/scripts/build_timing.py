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
PROVIDERS = ("claude", "codex")               # the kit's own names (build_session.provider_of): nothing else is written
OPEN = os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC   # as the authors record: a link or a pipe at the path stops nothing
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
        if provider in PROVIDERS:
            row["provider"] = provider
        target = path(root)
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with os.fdopen(os.open(target, os.O_WRONLY | os.O_APPEND | os.O_CREAT | OPEN, 0o600), "a") as out:
            out.write(json.dumps(row, sort_keys=True) + "\n")
        return True
    except Exception:  # noqa: BLE001 — a line that cannot be written is left out
        return False


def read(root) -> list[dict]:
    """The events in the order they were written. A line that is not an event of this module is skipped."""
    rows = []
    try:
        with os.fdopen(os.open(path(root), os.O_RDONLY | OPEN), encoding="utf-8", errors="replace") as file:
            lines = file.read().splitlines()
    except OSError:
        return rows
    for line in lines:
        try:
            row = json.loads(line)
            row["start"], row["end"] = (dt.datetime.fromisoformat(row[key]) for key in ("start", "end"))
            whole = all(type(row.get(key, 0)) is int for key in ("issue", "milestone"))
            if (row["phase"] in PHASES and isinstance(row["run"], str) and whole and row["start"].tzinfo
                    and row["end"] >= row["start"] and all(type(n) is int for n in row.get("issues", []))):
                rows.append(row)
        except Exception:  # noqa: BLE001 — written by something else, or by hand
            continue
    return rows


def wrap(loop, one_session, wait_checks, block, finish):
    """The loop's four steps, each writing its event. They behave as before: an event is written also when
    a step raises, and writing it never raises."""
    limited, reviewed = {}, set()             # (kind, issue): when a session ended at a usage limit; issues reviewed

    def clock():                              # the bookkeeping of a step never changes what the step does
        try:
            return loop.now()
        except Exception:  # noqa: BLE001
            return None

    def note(phase, start, issue, **more):
        try:
            record(loop.ROOT, phase, start, loop.now(), issue, **more)
        except Exception:  # noqa: BLE001
            pass

    def session_ended(kind, n, start, result):
        phase = KINDS.get(kind)
        if phase == "worker" and n in reviewed:
            phase = "revision"                # a worker session after this run's review of the issue
        if phase == "review":
            reviewed.add(n)
        if phase:
            note(phase, start, n, provider=str(loop.used.get(n, {}).get(kind, "")).split(" ")[0])
        if result and result[1]:
            limited[(kind, n)] = loop.now()

    @functools.wraps(one_session)
    def timed_session(kind, n, *args, **kwargs):
        start, result = clock(), None
        try:
            if (kind, n) in limited:          # the loop slept until the reset and repeats the step
                note("limit", limited.pop((kind, n)), n)
        except Exception:  # noqa: BLE001
            pass
        try:
            result = one_session(kind, n, *args, **kwargs)
            return result
        finally:
            try:
                session_ended(kind, n, start, result)
            except Exception:  # noqa: BLE001
                pass

    @functools.wraps(wait_checks)
    def timed_checks(sha, st, *args, **kwargs):
        start = clock()
        try:
            return wait_checks(sha, st, *args, **kwargs)
        finally:
            note("checks", start, getattr(st, "number", None))

    @functools.wraps(block)
    def timed_block(st, *args, **kwargs):
        note("blocked", clock(), getattr(st, "number", None))
        return block(st, *args, **kwargs)

    @functools.wraps(finish)
    def timed_finish(n, *args, **kwargs):
        note("merge", clock(), n)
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
    """What this run waited for the owner, up to its first step and never past it: per issue the time
    since an earlier run last worked on it (a block, an interruption), and the one span the total is.
    When this run takes up issues an earlier run left, the span begins where the first of them was left,
    planned again since or not. Otherwise it is, in a plan's first run, the time from the passed
    preflight to the `go` after it, and in a later run the time since an earlier run last worked on an
    issue of the same plan."""
    mine = [i for i, e in enumerate(events) if e["run"] == run and e["phase"] not in PLANNING]
    if not mine:
        return {}, []
    began, planned = events[mine[0]]["start"], events[:mine[0]]
    issues, last = {events[i].get("issue") for i in mine} - {None}, {}
    worked = [(i, e) for i, e in enumerate(planned) if e["phase"] not in PLANNING]
    for _, e in worked:
        last[e.get("issue")] = max(last.get(e.get("issue"), e["end"]), e["end"])
    before = {n: (began - last[n]).total_seconds() for n in issues if n in last and began > last[n]}

    def at(phase, where):
        return [i for i in where if planned[i]["phase"] == phase
                and planned[i].get("milestone") == planned[go].get("milestone")]
    go = next((i for i in range(len(planned) - 1, -1, -1) if planned[i]["phase"] == "go"
               and issues & set(planned[i].get("issues", ()))), None)
    plan = issues | set(planned[go].get("issues", ()) if go is not None else ())
    asked = at("preflight", range(go)) if go is not None else []
    if before:
        span = (min(last[n] for n in before), began)
    elif asked and not any(e.get("issue") in plan for i, e in worked if i > asked[-1]):
        # Of two `go` after one preflight (`verify` ran again) the first ended the owner's part.
        span = (planned[asked[-1]]["end"], min(planned[at("go", range(asked[-1], go + 1))[0]]["start"], began))
    else:
        left = [last[n] for n in plan if n in last]
        span = (max(left), began) if left else None
    return before, [span] if span and span[1] > span[0] else []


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
                            "from an earlier run's last work on the issue to this run's first step. The owner's wait "
                            "is the longest of these. When no earlier run worked on these issues, it is the time "
                            "from the passed preflight to `go` in a plan's first run, and otherwise the time since "
                            "an earlier run's last work on their plan."]
    except Exception:  # noqa: BLE001 — the summary is posted with or without these lines
        return []
