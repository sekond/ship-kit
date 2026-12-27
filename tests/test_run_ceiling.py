"""The run's ceiling in the serial loop (#441): `build.run_max_sessions` and `build.run_max_usd` end a run
before the session that would pass them. Real git, the fake `gh`, `claude` and `codex`; the module's own
rules are in tests/test_build_ceiling.py."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from harness import Harness
from test_build_serial import (FLOW, _fakes_executable, direct_run, direct_summaries, edit_state,  # noqa: F401
                               monitor_alerts, prs_of, relabel_ready, run_loop, summaries)


def started(h: Harness, since: int = 0) -> list[tuple[str, int]]:
    """(role, issue) of every session, in order."""
    return [(e["role"], e["issue"]) for e in h.events()[since:] if e["event"] == "start"]


def blocked_with(h: Harness, n: int) -> str:
    """The build's block comment on the issue."""
    [said] = [c for c in h.comments(n) if c.startswith("**Blocked by the build.**")]
    return said


def review_rounds(summary: str, n: int) -> int:
    """The summary's `Review rounds` column of one issue."""
    return int(re.search(rf"^\| #{n} [^|]*\|[^|]*\| [\d.]+ \| (\d+) \|", summary, re.M).group(1))


def test_a_run_stops_before_the_session_that_would_pass_the_ceiling_and_another_start_goes_on(
        tmp_path: Path, monkeypatch, capsys) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.issue(2, "site")
    code, sleeps = run_loop(h, monkeypatch, {"run_max_sessions": 1})
    line = "1 of 1 sessions started (build.run_max_sessions); no reviewer session was started"
    assert code == 0 and sleeps == [] and started(h) == [("worker", 1)]
    [pr] = prs_of(h, 1)
    assert pr["state"] == "OPEN" and not prs_of(h, 2)          # what the worker pushed stays; nothing of #2 exists
    assert h.labels(1) & FLOW == {"blocked"} and h.labels(2) & FLOW == {"ready"} and h.comments(2) == []
    said = blocked_with(h, 1)
    assert said.startswith(f"**Blocked by the build.** the run reached its ceiling: {line}\n\n"
                           "Open on the issue at that point: PR #")
    assert " is ready, its checks are green, and it has no review of its head. What it pushed stays. Raise" in said
    assert "another start counts from zero." in said and "swap `blocked` for `ready`" in said
    [summary] = summaries(h)
    assert review_rounds(summary, 1) == 0          # no reviewer started: that was no review round
    assert (f"**The run ended early at its ceiling:** {line}. #1 is blocked with this line and keeps what it "
            "pushed; no later issue was started. Another start counts from zero.\n") in summary
    assert "**0 merged, 1 blocked, 0 waiting, 1 not started.**\n\nRun ceiling: 1 of 1 sessions started, 0 USD counted.\n" in summary
    assert "| #1 Issue 1 | blocked: the run reached its ceiling: 1 of 1 sessions started (build.run_max_sessions)" in summary
    assert "| #2 Issue 2 | not started: the run ended at its ceiling |" in summary and "usage limit" not in summary
    out = capsys.readouterr().out
    assert "[build] run ceiling: 1 session\n" in out
    ended = [a["text"] for a in monitor_alerts(out) if "run ended" in a["text"]]
    assert ended == ["`m1` run ended early at its ceiling: 0 merged, 1 blocked, 0 waiting, 1 not started."]
    blocked = [a["text"] for a in monitor_alerts(out) if "blocked:" in a["text"]]
    assert blocked == [f"#1 blocked: the run reached its ceiling: {line}"]

    before = len(h.events())                       # the owner lets it go on: a run counts from zero
    relabel_ready(h, 1)
    code, _ = run_loop(h, monkeypatch, {"run_max_sessions": 3})
    assert code == 0 and started(h, before) == [("reviewer", 1), ("worker", 2), ("reviewer", 2)]
    assert [p["state"] for n in (1, 2) for p in prs_of(h, n)] == ["MERGED", "MERGED"]    # #1 on the pull request it had
    later = summaries(h)[-1]
    assert "**2 merged, 0 blocked, 0 waiting.**\n\nRun ceiling: 3 of 3 sessions started, 0 USD counted.\n" in later
    assert "ended early" not in later              # at the ceiling after the last merge: nothing was left to start


def test_at_the_ceiling_between_two_issues_none_is_blocked_and_an_approved_head_still_merges(
        tmp_path: Path, monkeypatch, capsys) -> None:
    h = Harness(tmp_path)
    for n in (1, 2, 3):
        h.issue(n, "pipeline")
    code, _ = run_loop(h, monkeypatch, {"run_max_sessions": 2})
    assert code == 0 and started(h) == [("worker", 1), ("reviewer", 1)]
    assert prs_of(h, 1)[0]["state"] == "MERGED"    # the merge needs no session: nothing is left half way
    assert h.labels(2) & FLOW == h.labels(3) & FLOW == {"ready"} and h.comments(2) == h.comments(3) == []
    [summary] = summaries(h)
    assert ("**The run ended early at its ceiling:** 2 of 2 sessions started (build.run_max_sessions). No issue "
            "was in progress; from #2 on nothing was started. Another start counts from zero.\n") in summary
    assert "**1 merged, 0 blocked, 0 waiting, 2 not started.**" in summary
    assert summary.count("| not started: the run ended at its ceiling |") == 2
    out = capsys.readouterr().out
    assert [a["text"] for a in monitor_alerts(out)] == [
        "`m1` run ended early at its ceiling: 1 merged, 0 blocked, 0 waiting, 2 not started."]


def test_the_costs_the_sessions_report_add_up_to_the_ceiling(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    for n in (1, 2, 3):
        h.issue(n, "pipeline")
    h.scenario_data = {"cost": {"worker": 1.25, "reviewer": 0.5}}
    code, _ = run_loop(h, monkeypatch, {"run_max_usd": 3})
    # 1.25, 1.75, 3.0: the ceiling is reached after #2's worker, so #2 gets no reviewer
    assert code == 0 and started(h) == [("worker", 1), ("reviewer", 1), ("worker", 2)]
    assert prs_of(h, 1)[0]["state"] == "MERGED" and prs_of(h, 2)[0]["state"] == "OPEN" and not prs_of(h, 3)
    assert h.labels(2) & FLOW == {"blocked"} and h.labels(3) & FLOW == {"ready"}
    [summary] = summaries(h)
    assert ("**The run ended early at its ceiling:** 3 USD counted, the ceiling is 3 USD (build.run_max_usd); "
            "no reviewer session was started. #2 is blocked") in summary
    assert "\nRun ceiling: 3 sessions started, 3 of 3 USD counted.\n" in summary


def test_a_session_without_a_cost_figure_counts_with_the_session_budget(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.issue(2, "site")
    h.codex()                                      # Codex reviews what Claude wrote, and reports no cost
    h.scenario_data = {"cost": {"worker": 3}}
    code, _ = run_loop(h, monkeypatch, {"reviewer_provider": "other", "run_max_usd": 20, "max_budget_usd": 15})
    # 3, then 15 for the Codex review, then 3: 21
    assert code == 0 and started(h) == [("worker", 1), ("reviewer", 1), ("worker", 2)]
    assert [e.get("provider", "claude") for e in h.events() if e["event"] == "start"] == ["claude", "codex", "claude"]
    assert prs_of(h, 1)[0]["state"] == "MERGED" and h.labels(2) & FLOW == {"blocked"}
    [summary] = summaries(h)
    counted = "; 1 session without a cost figure counts with 15 USD each"
    assert (f"**The run ended early at its ceiling:** 21 USD counted, the ceiling is 20 USD (build.run_max_usd{counted}); "
            "no reviewer session was started. #2 is blocked") in summary
    assert f"\nRun ceiling: 3 sessions started, 21 of 20 USD counted{counted}.\n" in summary


def test_a_codex_session_alone_can_reach_the_cost_ceiling(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.issue(2, "site")
    h.codex()
    h.scenario_data = {"cost": {"worker": 3}}
    code, _ = run_loop(h, monkeypatch, {"reviewer_provider": "other", "run_max_usd": 20})
    assert code == 0 and started(h) == [("worker", 1), ("reviewer", 1)]
    assert prs_of(h, 1)[0]["state"] == "MERGED" and h.labels(2) & FLOW == {"ready"} and not prs_of(h, 2)
    [summary] = summaries(h)
    assert ("**The run ended early at its ceiling:** 28 USD counted, the ceiling is 20 USD (build.run_max_usd; "
            "1 session without a cost figure counts with 25 USD each). No issue was in progress; from #2 on "
            "nothing was started.") in summary


def test_a_repeat_after_a_usage_limit_is_a_session_and_is_not_waited_for_at_the_ceiling(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.issue(2, "site")
    h.scenario_data = {"worker": {"1": ["usage", "pr"]}}      # resets at 3pm Berlin: a wait of four hours
    code, sleeps = run_loop(h, monkeypatch, {"run_max_sessions": 1})
    assert code == 0 and sleeps == [] and started(h) == [("worker", 1)]
    assert h.labels(1) & FLOW == {"blocked"} and h.labels(2) & FLOW == {"ready"}
    [summary] = summaries(h)
    assert ("**The run ended early at its ceiling:** 1 of 1 sessions started (build.run_max_sessions); no worker "
            "session was started after the usage limit. #1 is blocked") in summary
    assert "ended early at a usage limit" not in summary
    assert "\n\nNo step of the issue had failed at that point. What it pushed stays." in blocked_with(h, 1)

    h2 = Harness(tmp_path / "two")                 # below the ceiling the limit is waited for, and the repeat counts
    h2.issue(1, "pipeline")
    h2.scenario_data = {"worker": {"1": ["usage", "pr"]}}
    code, sleeps = run_loop(h2, monkeypatch, {"run_max_sessions": 2})
    assert code == 0 and sleeps == [4 * 3600 + 60] and started(h2) == [("worker", 1), ("worker", 1)]
    assert h2.labels(1) & FLOW == {"blocked"}
    assert "2 of 2 sessions started (build.run_max_sessions); no reviewer session was started" in summaries(h2)[0]


def test_the_advisors_session_counts_as_any_other(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.scenario_data = {"worker": {"1": ["question", "pr"]}, "advisor": {"1": "answer"}}
    code, _ = run_loop(h, monkeypatch, {"run_max_sessions": 2})
    assert code == 0 and started(h) == [("worker", 1), ("advisor", 1)]
    assert h.labels(1) & FLOW == {"blocked"}
    assert "2 of 2 sessions started (build.run_max_sessions); no worker session was started. #1 is blocked" in summaries(h)[0]
    assert ("\n\nOpen on the issue at that point: the advisor answered the worker's question, and the worker has "
            "not gone on with the answer. What it pushed stays.") in blocked_with(h, 1)


@pytest.mark.parametrize("case, said", [
    ("question", "the worker asked a question (its `[question]` comment is above), and it has no answer"),
    ("red check", "the attempt before did not finish: the check(s) tests are red on the PR head"),
    ("second review", "")])
def test_the_block_at_the_ceiling_names_what_stood_open_on_the_issue(tmp_path: Path, monkeypatch, case: str, said: str) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    most = 1
    if case == "question":
        h.scenario_data = {"worker": {"1": ["question", "pr"]}, "advisor": {"1": "answer"}}
    elif case == "red check":
        h.gh["checks"] = {"1": ["failure"]}
    else:                                          # sent back and revised: the second review is the session refused
        h.issue(2, "site")
        h.scenario_data, most = {"reviewer": {"1": ["reject", "merge"]}}, 3
    code, _ = run_loop(h, monkeypatch, {"run_max_sessions": most})
    assert code == 0
    if case == "second review":                    # #1 took all three; #2 is not begun, so nothing says "blocked" there
        assert started(h) == [("worker", 1), ("reviewer", 1), ("worker", 1)] and h.comments(2) == []
        text = blocked_with(h, 1)
        assert "\n\nOpen on the issue at that point: PR #" in text and "no review of its head" in text
        assert "sent PR #" not in text and review_rounds(summaries(h)[0], 1) == 1      # the findings were addressed
        return
    assert started(h) == [("worker", 1)] and h.labels(1) & FLOW == {"blocked"}
    text = blocked_with(h, 1)
    assert f"\n\nOpen on the issue at that point: {said}. What it pushed stays." in text
    assert "Nothing is wrong" not in text and "No step of the issue had failed" not in text
    if case == "question":
        assert "| did not finish |" in summaries(h)[0]         # the advisor's column: its session did not start


def test_a_pull_request_sent_back_at_the_ceiling_waits_as_it_is(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.scenario_data = {"reviewer": {"1": ["reject", "merge"]}}
    code, _ = run_loop(h, monkeypatch, {"run_max_sessions": 2})
    assert code == 0 and started(h) == [("worker", 1), ("reviewer", 1)]
    [pr] = prs_of(h, 1)
    assert pr["state"] == "OPEN" and h.labels(1) & FLOW == {"blocked"}
    assert "no worker session was started. #1 is blocked" in summaries(h)[0]
    assert review_rounds(summaries(h)[0], 1) == 1
    assert re.search(r"\n\nOpen on the issue at that point: the review sent PR #\d+ back, and its findings "
                     r"\(on the pull request\) are not addressed\. What it pushed stays\.", blocked_with(h, 1))
    before = len(h.events())
    relabel_ready(h, 1)
    code, _ = run_loop(h, monkeypatch)             # no ceiling in this start
    assert code == 0 and [p["state"] for p in prs_of(h, 1)] == ["MERGED"]
    assert started(h, before)[-2:] == [("worker", 1), ("reviewer", 1)]
    assert "eiling" not in summaries(h)[-1]


def test_a_reset_too_far_away_ends_the_run_at_the_usage_limit_though_the_ceiling_is_reached_too(
        tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.scenario_data = {"worker": {"1": "usage"}}   # resets at 3pm Berlin: four hours away
    code, sleeps = run_loop(h, monkeypatch, {"run_max_sessions": 1}, patch=lambda mod: setattr(mod, "LIMIT_WAIT_MAX", 3600))
    assert code == 0 and sleeps == [] and started(h) == [("worker", 1)]
    assert h.labels(1) & FLOW == {"ready"} and h.comments(1) == []      # back on its label, as without a ceiling
    [summary] = summaries(h)
    assert "The run ended early at a usage limit" in summary and "ended early at its ceiling" not in summary


def test_a_session_that_could_not_be_started_counts_too(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.issue(2, "site")

    def no_sandbox(mod) -> None:
        def capture(*args, **kwargs):
            raise OSError("bwrap: not found")
        mod.claude.capture = capture
    code, _ = run_loop(h, monkeypatch, {"run_max_sessions": 1}, patch=no_sandbox)
    assert code == 0 and started(h) == [] and h.mod.spent.sessions == 1
    assert h.labels(1) & FLOW == {"blocked"} and "the build loop failed on this issue" in blocked_with(h, 1)
    assert h.labels(2) & FLOW == {"ready"} and h.comments(2) == []
    [summary] = summaries(h)
    assert "1 of 1 sessions started (build.run_max_sessions). No issue was in progress; from #2 on nothing was started" in summary


def test_at_its_ceiling_a_run_still_does_what_needs_no_session(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.issue(2, "site", labels=("blocked",))
    code, _ = run_loop(h, monkeypatch, {"run_max_sessions": 2})
    assert code == 0 and started(h) == [("worker", 1), ("reviewer", 1)]
    [summary] = summaries(h)                       # nothing was left to start: the run did not end early
    assert "**1 merged, 1 blocked, 0 waiting.**" in summary and "ended early" not in summary
    assert "| #2 Issue 2 | blocked: labelled `blocked` before its turn |" in summary

    h2 = Harness(tmp_path / "two")                 # the same with an issue to start between two that need no session
    for n, labels in ((1, ("ready",)), (2, ("blocked",)), (3, ("ready",)), (4, ("blocked",))):
        h2.issue(n, "pipeline", labels=labels)
    code, _ = run_loop(h2, monkeypatch, {"run_max_sessions": 2})
    assert code == 0 and started(h2) == [("worker", 1), ("reviewer", 1)]
    [summary] = summaries(h2)
    assert "No issue was in progress; from #3 on nothing was started" in summary
    assert "**1 merged, 2 blocked, 0 waiting, 1 not started.**" in summary
    assert "| #3 Issue 3 | not started: the run ended at its ceiling |" in summary
    assert "| #4 Issue 4 | blocked: labelled `blocked` before its turn |" in summary
    assert h2.labels(3) & FLOW == {"ready"} and h2.comments(3) == []

    h3 = Harness(tmp_path / "three")               # a run stopped between a merge and the close: finished at the ceiling too
    h3.issue(1, "pipeline")
    h3.gh["close_delay"] = 10**9
    assert run_loop(h3, monkeypatch)[0] == 0

    def stopped_before_the_close(state) -> None:
        state["issues"]["1"]["state"] = "OPEN"
        state["issues"]["1"]["labels"].append("in-review")
    edit_state(h3, stopped_before_the_close)

    def at_the_ceiling(mod) -> None:
        real = mod.ceiling.Tally

        def tally(config):
            one = real(config)
            one.start()
            one.end(0)
            return one
        mod.ceiling.Tally = tally
    before = len(h3.events())
    code, _ = run_loop(h3, monkeypatch, {"run_max_sessions": 1}, patch=at_the_ceiling)
    assert code == 0 and started(h3, before) == []
    assert h3.github()["issues"]["1"]["state"] == "CLOSED" and not h3.labels(1) & FLOW
    assert "**1 merged, 0 blocked, 0 waiting.**" in summaries(h3)[-1] and "ended early" not in summaries(h3)[-1]


def test_at_the_ceiling_an_issue_is_not_looked_into_any_further(tmp_path: Path, monkeypatch) -> None:
    """What the loop asks of an issue before its first session (an input on the build machine) is asked by
    the start that has room for the session. A dependency that cannot be used is a block in any run."""
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.issue(2, "pipeline", needs="env:MISSING_TOKEN")
    h.issue(3, "pipeline", blocked_by=(99,))
    monkeypatch.delenv("MISSING_TOKEN", raising=False)
    code, _ = run_loop(h, monkeypatch, {"run_max_sessions": 2})
    assert code == 0 and started(h) == [("worker", 1), ("reviewer", 1)]
    assert h.labels(2) & FLOW == {"ready"} and h.comments(2) == []
    assert "blocked" in h.labels(3) and "#99" in blocked_with(h, 3)
    [summary] = summaries(h)
    assert "**1 merged, 1 blocked, 0 waiting, 1 not started.**" in summary
    assert "| not started: the run ended at its ceiling |" in summary and "MISSING_TOKEN" not in summary
    assert "No issue was in progress; from #2 on nothing was started" in summary


@pytest.mark.parametrize("how", ["planned", "direct"])
def test_an_issue_that_waits_for_one_the_ceiling_left_unstarted_waits_and_is_not_touched(
        tmp_path: Path, monkeypatch, how: str) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.issue(2, "site")
    h.issue(3, "site", blocked_by=(2,))            # read after the ceiling: its blocker was not started
    if how == "planned":
        code, _ = run_loop(h, monkeypatch, {"run_max_sessions": 2})
        [summary] = summaries(h)
    else:
        code, _ = direct_run(h, monkeypatch, 1, 2, 3, config={"run_max_sessions": 2})
        [summary] = direct_summaries(h)
    assert code == 0 and started(h) == [("worker", 1), ("reviewer", 1)]
    assert "No issue was in progress; from #2 on nothing was started" in summary
    assert "**1 merged, 0 blocked, 1 waiting, 1 not started.**" in summary
    assert "| #2 Issue 2 | not started: the run ended at its ceiling |" in summary
    assert "| #3 Issue 3 | waiting for #2 (open) |" in summary
    assert h.labels(2) & FLOW == h.labels(3) & FLOW == {"ready"} and h.comments(2) == h.comments(3) == []


def test_a_session_budget_that_is_no_number_ends_no_run_without_a_cost_ceiling(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.codex()                                      # its review reports no cost, and there is no figure to count it with
    code, _ = run_loop(h, monkeypatch, {"reviewer_provider": "other", "run_max_sessions": 10, "max_budget_usd": "25"})
    assert code == 0 and started(h) == [("worker", 1), ("reviewer", 1)] and prs_of(h, 1)[0]["state"] == "MERGED"
    [summary] = summaries(h)
    assert ("\nRun ceiling: 2 of 10 sessions started, 0 USD counted; 1 session without a cost figure is not in the "
            "sum (build.max_budget_usd is no number).\n") in summary


def test_a_direct_run_takes_the_ceiling_from_the_repositorys_settings(tmp_path: Path, monkeypatch, capsys) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.issue(2, "site")
    code, _ = direct_run(h, monkeypatch, 1, 2, config={"run_max_sessions": 2})
    assert code == 0 and started(h) == [("worker", 1), ("reviewer", 1)]
    assert prs_of(h, 1)[0]["state"] == "MERGED" and h.labels(2) & FLOW == {"ready"}
    [summary] = direct_summaries(h)
    assert "**The run ended early at its ceiling:** 2 of 2 sessions started (build.run_max_sessions). No issue was in progress; from #2 on" in summary
    assert "[build] run ceiling: 2 sessions\n" in capsys.readouterr().out


@pytest.mark.parametrize("config, said", [
    ({"run_max_sessions": 0}, "build.run_max_sessions must be a whole number from 1 (empty: no ceiling)"),
    ({"run_max_usd": "50"}, "build.run_max_usd must be a number above 0 (empty: no ceiling)"),
    ({"run_max_usd": 50, "max_budget_usd": 0}, "build.max_budget_usd must be a number above 0")])
def test_a_ceiling_that_cannot_be_read_refuses_the_start(tmp_path: Path, monkeypatch, capsys, config: dict, said: str) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    code, _ = run_loop(h, monkeypatch, config)
    assert code == 9 and started(h) == [] and h.labels(1) & FLOW == {"ready"}
    assert not [i for i in h.github()["issues"].values() if i["title"].startswith("Build: ")]   # nothing was written
    assert f"[build] refusing to start: {said}" in capsys.readouterr().out


def test_without_the_keys_a_run_says_nothing_about_a_ceiling(tmp_path: Path, monkeypatch, capsys) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.issue(2, "site")
    h.scenario_data = {"cost": {"worker": 400, "reviewer": 400}}      # whatever the sessions report
    code, _ = run_loop(h, monkeypatch, {"run_max_sessions": None, "run_max_usd": ""})
    assert code == 0 and [p["state"] for n in (1, 2) for p in prs_of(h, n)] == ["MERGED", "MERGED"]
    assert h.mod.spent.sessions == 4 and h.mod.spent.reported == 1600 and not h.mod.spent.limited
    [summary] = summaries(h)
    assert "eiling" not in summary and "eiling" not in capsys.readouterr().out
    assert "**2 merged, 0 blocked, 0 waiting.**\n\n| Issue | Result |" in summary
