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
    assert timing.record(root, "advisor", at(11), at(12), 12, "sk-live-0123456789abcdef")   # no name of the kit's
    assert timing.record(root, "advisor", at(11), at(12), 12, ["claude"])
    assert not timing.record(root, "anything else", at(0))
    assert not timing.record(root, "worker", "yesterday")
    first, second, third, fourth, fifth = lines(root)
    assert "provider" not in fourth and "provider" not in fifth and "sk-live" not in timing.path(root).read_text()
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
                  + json.dumps({"run": "x", "phase": "checks", "start": "2026-12-26T09:00:00", "end": "2026-12-26T09:01:00"}) + "\n"
                  + json.dumps({"phase": "review", "start": at(1).isoformat(), "end": at(2).isoformat(), "issue": 1}) + "\n"
                  + json.dumps({"run": 7, "phase": "review", "start": at(1).isoformat(), "end": at(2).isoformat()}) + "\n"
                  + json.dumps({"run": "x", "phase": "review", "start": at(1).isoformat(), "end": at(2).isoformat(),
                                "issue": "1"}) + "\n"
                  + json.dumps({"run": "x", "phase": "go", "start": at(1).isoformat(), "end": at(2).isoformat(),
                                "issues": [1, "two"]}) + "\n")
    timing.record(root, "review", at(5), at(6), 1, "codex")
    assert [(row["phase"], row["start"]) for row in timing.read(root)] == [("worker", at(0)), ("review", at(5))]
    assert timing.read(root.parent / "nothing-here") == []


def test_a_failed_write_raises_nothing(root: Path) -> None:
    timing.path(root).parent.mkdir(parents=True)
    timing.path(root).mkdir()
    assert timing.record(root, "worker", at(0), at(1), 1) is False and timing.read(root) == []


def test_a_pipe_or_a_link_at_the_path_is_neither_waited_for_nor_followed(root: Path, tmp_path: Path) -> None:
    import os
    timing.path(root).parent.mkdir(parents=True)
    os.mkfifo(timing.path(root))                              # opening it for writing would wait for a reader
    assert timing.record(root, "worker", at(0), at(1), 1) is False and timing.read(root) == []
    timing.path(root).unlink()
    elsewhere = tmp_path / "elsewhere.jsonl"
    elsewhere.write_text("")
    timing.path(root).symlink_to(elsewhere)
    assert timing.record(root, "worker", at(0), at(1), 1) is False and timing.read(root) == []
    assert elsewhere.read_text() == ""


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
    assert before == {4: 66 * 60, 5: 60 * 60}                 # 14 → 80 and 20 → 80, the run's first step; #6 is new
    assert spans == [(at(14), at(80))]                        # nothing after 80: from there the machine works
    assert timing.waits(events, "a") == ({}, [])              # the first run waited for nobody


def test_the_owners_wait_ends_where_the_run_begins() -> None:
    """Three issues were blocked; the run that takes them up works an hour on each. Only the time before
    its first step is the owner's, however late the third issue's turn comes."""
    events = [event("a", "worker", 0, 40, 1), event("a", "blocked", 40, issue=1),
              event("a", "worker", 40, 80, 2), event("a", "blocked", 80, issue=2),
              event("a", "worker", 80, 120, 3), event("a", "blocked", 120, issue=3),
              event("b", "worker", 121, 181, 1), event("b", "worker", 181, 241, 2), event("b", "worker", 241, 301, 3)]
    before, spans = timing.waits(events, "b")
    assert before == {1: 81 * 60, 2: 41 * 60, 3: 60} and spans == [(at(40), at(121))]


def test_a_restart_on_an_issue_no_run_touched_counts_the_gap_since_the_plans_last_work() -> None:
    """The plan holds #1 and #2. The first run blocks #1 while #2 waits for it; hours later a run builds #2."""
    plan = [event("p1", "preflight", 0, milestone=7, issues=[1, 2]), event("p2", "go", 45, milestone=7, issues=[1, 2])]
    first = plan + [event("a", "worker", 46, 70, 1), event("a", "blocked", 70, issue=1)]
    assert timing.waits(first, "a") == ({}, [(at(0), at(45))])
    assert timing.waits(first + [event("b", "worker", 610, 630, 2)], "b") == ({}, [(at(70), at(610))])
    killed = plan + [event("a", "worker", 46, 70, 1), event("a", "merge", 70, issue=1)]     # and no line for #2
    assert timing.waits(killed + [event("b", "worker", 610, 630, 2)], "b") == ({}, [(at(70), at(610))])
    other = first + [event("x", "worker", 300, 320, 40), event("b", "worker", 610, 630, 2)]  # #40 is no part of it
    assert timing.waits(other, "b") == ({}, [(at(70), at(610))])


def test_a_blocked_issue_that_is_planned_again_still_waited_since_the_block() -> None:
    """#1 was blocked at 40. The owner edits it, the plan is frozen again and gets a new `go`: the wait
    is the time since the block, as #1's own row says, and no five minutes between preflight and `go`."""
    first = [event("p1", "preflight", 0, milestone=7, issues=[1, 2]), event("p2", "go", 10, milestone=7, issues=[1, 2]),
             event("a", "worker", 11, 40, 1), event("a", "blocked", 40, issue=1)]
    again = first + [event("p3", "preflight", 590, milestone=7, issues=[1, 2]), event("p4", "go", 595, milestone=7, issues=[1, 2])]
    assert timing.waits(again + [event("b", "worker", 600, 620, 1), event("b", "worker", 620, 640, 2)], "b") == (
        {1: 560 * 60}, [(at(40), at(600))])
    direct = [event("a", "worker", 11, 40, 1), event("a", "blocked", 40, issue=1)] + again[4:]   # blocked in a direct run
    assert timing.waits(direct + [event("b", "worker", 600, 620, 1)], "b") == ({1: 560 * 60}, [(at(40), at(600))])
    only_new = again + [event("b", "worker", 600, 620, 2)]    # the run takes up nothing a run left: the new plan's wait
    assert timing.waits(only_new, "b") == ({}, [(at(590), at(595))])
    late = [event("p1", "preflight", 0, milestone=7, issues=[1]), event("p2", "go", 50, milestone=7, issues=[1]),
            event("a", "worker", 45, 60, 1)]      # the clock was set back: no wait ends past the first step
    assert timing.waits(late, "a") == ({}, [(at(0), at(45))])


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


def test_a_repeated_go_adds_no_wait() -> None:
    """`verify` can run twice: the start block failed after it, or somebody ran it again after a first run."""
    asked = [event("p1", "preflight", 5, milestone=7, issues=[1, 2])]
    twice = asked + [event("p2", "go", 50, milestone=7, issues=[1, 2]), event("p3", "go", 58, milestone=7, issues=[1, 2]),
                     event("a", "worker", 60, 70, 1)]
    assert timing.waits(twice, "a") == ({}, [(at(5), at(50))])            # the first `go` ended the owner's part
    later = twice + [event("a", "blocked", 70, issue=1), event("p4", "go", 100, milestone=7, issues=[1, 2]),
                     event("b", "worker", 110, 120, 1), event("b", "worker", 120, 130, 2)]
    before, spans = timing.waits(later, "b")                  # the first run is not the owner's wait
    assert before == {1: 40 * 60} and spans == [(at(70), at(110))]
    again = later + [event("p5", "preflight", 200, milestone=7, issues=[1, 2, 3]),     # planned again, a new `go`
                     event("p6", "go", 230, milestone=7, issues=[1, 2, 3]), event("c", "worker", 231, 240, 3)]
    assert timing.waits(again, "c") == ({}, [(at(200), at(230))])


class Clock:
    def __init__(self) -> None:
        self.minute = 0.0

    def now(self) -> dt.datetime:
        return at(self.minute)


def test_the_wrapped_steps_behave_as_before_whatever_the_bookkeeping_does(root: Path) -> None:
    clock = Clock()
    loop = SimpleNamespace(ROOT=root, now=clock.now, used={1: {"worker": "claude sonnet", "reviewer": "codex gpt"}})

    def one_session(kind, n, prompt):
        clock.minute += 4
        if prompt == "boom":
            raise RuntimeError("the session's own failure")
        return ("ok", "", "", 0)

    def wait_checks(sha, st):
        clock.minute += 2
        return ("green", [], [])

    session, checks, block, finish = timing.wrap(loop, one_session, wait_checks, lambda st, reason: reason, lambda n, st: n)
    timing.path(root).parent.mkdir(parents=True)
    timing.path(root).write_text(json.dumps({"phase": "review", "issue": 1, "start": at(0).isoformat(),
                                             "end": at(1).isoformat()}) + "\n[]\n")   # lines of another hand
    st = SimpleNamespace(number=1)
    assert session("worker", 1, "p") == ("ok", "", "", 0) and checks("abc", st) == ("green", [], [])
    assert session("reviewer", 1, "p") == ("ok", "", "", 0) and session("worker", 1, "p") == ("ok", "", "", 0)
    with pytest.raises(RuntimeError, match="the session's own failure"):
        session("advisor", 1, "boom")
    assert block(st, "why") == "why" and finish(1, st) == 1
    assert [(e["phase"], e.get("provider")) for e in timing.read(root)] == [
        ("worker", "claude"), ("checks", None), ("review", "codex"), ("revision", "claude"), ("advisor", None),
        ("blocked", None), ("merge", None)]
    loop.used = {1: "not a record"}                           # the bookkeeping fails: the step's result stands
    assert session("worker", 1, "p") == ("ok", "", "", 0)
    with pytest.raises(RuntimeError, match="the session's own failure"):
        session("worker", 1, "boom")
    timing.path(root).unlink()
    timing.path(root).mkdir()                                 # nothing can be written at all
    assert session("reviewer", 1, "p") == ("ok", "", "", 0) and checks("abc", st) == ("green", [], [])
    assert block(st, "why") == "why" and finish(1, st) == 1
    loop.now = lambda: 1 / 0                                  # not even the time can be read
    assert session("reviewer", 1, "p") == ("ok", "", "", 0) and checks("abc", st) == ("green", [], [])
    assert block(st, "why") == "why" and finish(1, st) == 1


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
