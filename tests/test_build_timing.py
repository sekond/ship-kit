"""build_timing.py: the events file and what the summary reads from it (#405)."""
from __future__ import annotations

import datetime as dt
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from rendered import ROOT

spec = importlib.util.spec_from_file_location("build_timing", ROOT / "scripts/build_timing.py")
timing = importlib.util.module_from_spec(spec)
spec.loader.exec_module(timing)
T0 = dt.datetime(2026, 12, 26, 9, 0, tzinfo=dt.timezone.utc)


def at(minutes: float) -> dt.datetime:
    return T0 + dt.timedelta(minutes=minutes)


@pytest.fixture
def root(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path / "checkout" / "app"


def lines(root: Path) -> list[dict]:
    return [json.loads(line) for line in timing.path(root).read_text().splitlines()]


def test_an_event_holds_only_what_its_names_say(root: Path) -> None:
    assert timing.path(root) == Path.home() / ".local/state/claude-build/app/timing.jsonl"
    assert timing.record(root, "worker", at(0), at(5), 12, "claude", run="0123abcd")
    assert timing.record(root, "review", at(5), at(9), "12; rm -rf", "Claude Opus (secret)", run="not hex")
    assert timing.record(root, "preflight", at(10), milestone=7, issues=[3, "x", 1, 2.5, True])
    assert not timing.record(root, "anything else", at(0))
    assert not timing.record(root, "worker", "yesterday")
    first, second, third = lines(root)
    assert first == {"run": "0123abcd", "phase": "worker", "issue": 12, "provider": "claude",
                     "start": "2026-12-26T09:00:00+00:00", "end": "2026-12-26T09:05:00+00:00"}
    assert second == {"run": "", "phase": "review", "start": "2026-12-26T09:05:00+00:00", "end": "2026-12-26T09:09:00+00:00"}
    assert third["issues"] == [1, 3] and third["milestone"] == 7 and third["start"] == third["end"]


def test_times_are_written_in_utc_whatever_zone_they_came_in(root: Path) -> None:
    berlin = dt.timezone(dt.timedelta(hours=1))
    timing.record(root, "checks", dt.datetime(2026, 12, 26, 10, 0, tzinfo=berlin), issue=1)
    assert lines(root)[0]["start"] == "2026-12-26T09:00:00+00:00"


def test_reading_skips_what_is_not_an_event(root: Path) -> None:
    timing.record(root, "worker", at(0), at(5), 1, "claude")
    with timing.path(root).open("a") as out:
        out.write("not json\n[1, 2]\n{}\n" + json.dumps({"phase": "worker", "start": "soon", "end": "later"}) + "\n"
                  + json.dumps({"run": "x", "phase": "party", "start": at(0).isoformat(), "end": at(1).isoformat()}) + "\n"
                  + json.dumps({"run": "x", "phase": "checks", "start": at(3).isoformat(), "end": at(1).isoformat()}) + "\n"
                  + json.dumps({"run": "x", "phase": "checks", "start": "2026-12-26T09:00:00", "end": "2026-12-26T09:01:00"}) + "\n")
    timing.record(root, "review", at(5), at(6), 1, "codex")
    assert [(row["phase"], row["start"]) for row in timing.read(root)] == [("worker", at(0)), ("review", at(5))]
    assert timing.read(root.parent / "nothing-here") == []


def test_a_failed_write_raises_nothing(root: Path) -> None:
    timing.path(root).parent.mkdir(parents=True)
    timing.path(root).mkdir()
    assert timing.record(root, "worker", at(0), at(1), 1) is False and timing.read(root) == []


def test_overlapping_spans_are_counted_once() -> None:
    assert timing.seconds([]) == 0
    assert timing.seconds([(at(0), at(10)), (at(5), at(20)), (at(30), at(40)), (at(32), at(35))]) == 30 * 60
    assert timing.spell(90) == "1.5 min" and timing.spell(3600) == "1 h 0 min" and timing.spell(8400) == "2 h 20 min"


def event(run: str, phase: str, start: float, end: float | None = None, issue: int | None = None, **more) -> dict:
    row = {"run": run, "phase": phase, "start": at(start), "end": at(start if end is None else end), **more}
    return row | ({"issue": issue} if issue is not None else {})


def test_an_interrupted_run_counts_the_gap_to_the_restart_as_waiting() -> None:
    """The first run was cut off in its review of #4 and blocked #5; the second starts both again."""
    events = [event("a", "worker", 0, 10, 4), event("a", "review", 10, 14, 4),
              event("a", "worker", 14, 20, 5), event("a", "blocked", 20, issue=5),
              event("b", "checks", 80, 81, 4), event("b", "review", 81, 85, 4),
              event("b", "worker", 85, 95, 5), event("b", "worker", 95, 99, 6)]
    before, spans = timing.waits(events, "b")
    assert before == {4: 66 * 60, 5: 65 * 60}                 # 14 → 80 and 20 → 85; #6 is new
    assert timing.seconds(spans) == 71 * 60                   # 14 → 85, the overlap counted once
    assert timing.waits(events, "a") == ({}, [])              # the first run waited for nobody


def test_a_plans_first_run_counts_the_time_from_the_preflight_to_go() -> None:
    plan = [event("p1", "plan", 0, milestone=7, issues=[1, 2]),
            event("p1", "preflight", 5, milestone=7, issues=[1, 2]),      # asked for `go`
            event("p2", "preflight", 6, milestone=9, issues=[8]),         # another milestone's
            event("p3", "go", 50, milestone=7, issues=[1, 2])]
    first = plan + [event("a", "worker", 52, 60, 1), event("a", "blocked", 60, issue=1)]
    assert timing.waits(first, "a") == ({}, [(at(5), at(50))])
    again = first + [event("b", "worker", 120, 130, 1), event("b", "worker", 130, 140, 2)]
    before, spans = timing.waits(again, "b")                  # a restart: the plan's wait was the first run's
    assert before == {1: 60 * 60} and spans == [(at(60), at(120))]
    other = plan + [event("c", "worker", 52, 60, 30)]        # a direct run on an issue the plan does not hold
    assert timing.waits(other, "c") == ({}, [])


def test_the_table_is_left_out_when_the_run_worked_on_nothing_or_anything_fails(root: Path) -> None:
    loop = SimpleNamespace(ROOT=root)
    rows = [SimpleNamespace(number=1)]
    assert timing.table(loop, rows) == []                     # no file yet
    timing.record(root, "worker", at(0), at(30), 1, "claude", run="ffffffff")
    assert timing.table(loop, rows) == []                     # only another run's events
    timing.record(root, "worker", at(40), at(55), 1, "claude")
    timing.record(root, "merge", at(55), issue=1)
    text = "\n".join(timing.table(loop, rows + [SimpleNamespace(number=2)]))
    assert "The machine worked 15.0 min. Waiting for the owner before that: 10.0 min." in text
    assert "| #1 | 15.0 | - | - | - | - | 10.0 |" in text and "| #2 |" not in text
    assert timing.table(loop, [object()]) == []               # a row without a number: no table, no error
