"""The run's ceiling in the serial loop (#441): `build.run_max_sessions` and `build.run_max_usd` end a run
before the session that would pass them. Real git, the fake `gh`, `claude` and `codex`; the module's own
rules are in tests/test_build_ceiling.py."""
from __future__ import annotations

from pathlib import Path

import pytest

from harness import Harness
from test_build_serial import (FLOW, _fakes_executable, direct_run, direct_summaries, monitor_alerts,  # noqa: F401
                               prs_of, relabel_ready, run_loop, summaries)


def started(h: Harness, since: int = 0) -> list[tuple[str, int]]:
    """(role, issue) of every session, in order."""
    return [(e["role"], e["issue"]) for e in h.events()[since:] if e["event"] == "start"]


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
    [said] = [c for c in h.comments(1) if c.startswith("**Blocked by the build.**")]
    assert said.startswith(f"**Blocked by the build.** the run reached its ceiling: {line}\n\n"
                           "Nothing is wrong with the issue itself, and what it pushed stays.")
    assert "another start counts from zero." in said and "swap `blocked` for `ready`" in said
    [summary] = summaries(h)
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
    assert [p["state"] for n in (1, 2) for p in prs_of(h, n)] == ["MERGED", "MERGED"] and prs_of(h, 1)[0]["number"] == pr["number"]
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
            "was in progress; #2 and what follows it were not started. Another start counts from zero.\n") in summary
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
            "1 session without a cost figure counts with 25 USD each). No issue was in progress; #2 and what "
            "follows it were not started.") in summary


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


def test_a_pull_request_sent_back_at_the_ceiling_waits_as_it_is(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.scenario_data = {"reviewer": {"1": ["reject", "merge"]}}
    code, _ = run_loop(h, monkeypatch, {"run_max_sessions": 2})
    assert code == 0 and started(h) == [("worker", 1), ("reviewer", 1)]
    [pr] = prs_of(h, 1)
    assert pr["state"] == "OPEN" and h.labels(1) & FLOW == {"blocked"}
    assert "no worker session was started. #1 is blocked" in summaries(h)[0]
    before = len(h.events())
    relabel_ready(h, 1)
    code, _ = run_loop(h, monkeypatch)             # no ceiling in this start
    assert code == 0 and [p["state"] for p in prs_of(h, 1)] == ["MERGED"]
    assert started(h, before)[-2:] == [("worker", 1), ("reviewer", 1)]
    assert "eiling" not in summaries(h)[-1]


def test_a_direct_run_takes_the_ceiling_from_the_repositorys_settings(tmp_path: Path, monkeypatch, capsys) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.issue(2, "site")
    code, _ = direct_run(h, monkeypatch, 1, 2, config={"run_max_sessions": 2})
    assert code == 0 and started(h) == [("worker", 1), ("reviewer", 1)]
    assert prs_of(h, 1)[0]["state"] == "MERGED" and h.labels(2) & FLOW == {"ready"}
    [summary] = direct_summaries(h)
    assert "**The run ended early at its ceiling:** 2 of 2 sessions started (build.run_max_sessions). No issue was in progress; #2" in summary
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
