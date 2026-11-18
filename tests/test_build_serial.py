"""The serial build loop (templates/scripts/build_serial.py) against the fake `gh` and `claude`
(tests/fakes/) over real git: a bare origin, the rendered repo, the one build worktree. The script is
imported in-process from the rendered repo, so its clock and sleep are replaced and a usage-limit
sleep of hours takes no time."""
from __future__ import annotations

import datetime as dt
import importlib.util
import json
from pathlib import Path

import pytest

from test_build import FAKES, Harness, git

UTC = dt.timezone.utc


@pytest.fixture(autouse=True)
def _fakes_executable():
    for f in FAKES.iterdir():
        f.chmod(0o755)


def run_loop(h: Harness, monkeypatch, config: dict | None = None, milestone: str = "m1"):
    """One run of the loop on milestone m1: (exit code, the sleeps it asked for). The clock starts at
    2026-11-18 10:00 UTC and moves only when the loop sleeps."""
    if not h.state.exists():
        h.state.write_text(json.dumps(h.gh))
    h.scenario.write_text(json.dumps(h.scenario_data))
    env = h.env(FAKE_WORK_SECONDS="0")
    for key in ("HOME", "PATH", "FAKE_GH_STATE", "FAKE_LOG", "FAKE_SCENARIO", "FAKE_RED_FLAG", "FAKE_WORK_SECONDS"):
        monkeypatch.setenv(key, env[key])
    spec = importlib.util.spec_from_file_location("build_serial", h.repo / "scripts" / "build_serial.py")
    mod = h.mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.CONFIG.update(config or {})       # the rendered defaults otherwise: serial_review_rounds 2
    clock, sleeps = {"t": dt.datetime(2026, 11, 18, 10, 0, tzinfo=UTC)}, []

    def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        clock["t"] += dt.timedelta(seconds=seconds)

    mod.now, mod.sleep = (lambda: clock["t"]), fake_sleep
    return mod.run(milestone), sleeps


def worker_order(h: Harness) -> list[int]:
    return [e["issue"] for e in h.events() if e["event"] == "start" and e["role"] == "worker"]


def prompts(h: Harness, role: str, issue: int) -> list[str]:
    return [e["prompt"] for e in h.events() if e["event"] == "start" and e["role"] == role and e["issue"] == issue]


def summaries(h: Harness) -> list[str]:
    return [c for c in h.tracking_comments() if c.startswith("### Build summary")]


def prs_of(h: Harness, issue: int) -> list[dict]:
    return [p for p in h.github()["prs"].values() if p["issue"] == issue]


def test_two_issues_merge_in_order_and_the_main_checkout_stays_as_it_was(tmp_path: Path, monkeypatch, capsys) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.issue(2, "site")
    before = (git("rev-parse", "HEAD", cwd=h.repo), git("symbolic-ref", "HEAD", cwd=h.repo))
    code, _ = run_loop(h, monkeypatch)
    assert code == 0
    assert worker_order(h) == [1, 2]
    assert all(h.github()["issues"][str(n)]["state"] == "CLOSED" for n in (1, 2))
    assert [p["state"] for n in (1, 2) for p in prs_of(h, n)] == ["MERGED", "MERGED"]
    assert h.main_files() == ["work/issue-1.txt", "work/issue-2.txt"]
    assert not h.labels(1) & {"ready", "in-progress", "in-review", "blocked"}
    out = capsys.readouterr().out
    assert "[build] #1: merged PR #" in out and "[build] #2: merged PR #" in out
    assert (git("rev-parse", "HEAD", cwd=h.repo), git("symbolic-ref", "HEAD", cwd=h.repo)) == before
    assert git("status", "--porcelain", "--untracked-files=no", cwd=h.repo) == ""
    logs = sorted(p.name for p in (h.repo / ".build" / "logs").glob("*.log"))
    assert logs == ["reviewer-1.1.log", "reviewer-2.1.log", "worker-1.1.log", "worker-2.1.log"]


def test_every_session_runs_in_auto_mode_and_never_skips_permissions(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.scenario_data = {"reviewer": {"1": ["reject", "merge"]}}
    assert run_loop(h, monkeypatch)[0] == 0
    logs = list((h.repo / ".build" / "logs").glob("*.log"))
    assert len(logs) == 4                       # two workers, two reviewers
    for path in logs:
        cmd = json.loads(path.read_text().splitlines()[0].removeprefix("$ "))
        assert cmd[:2] == ["claude", "-p"] and "--dangerously-skip-permissions" not in cmd, cmd
        assert cmd[cmd.index("--permission-mode") + 1] == "auto"
        assert cmd[cmd.index("--max-budget-usd") + 1] == "25" and cmd[cmd.index("--max-turns") + 1] == "200"
    assert not any(e.get("skip_permissions") for e in h.events() if e["event"] == "start")


def test_blocked_by_lines_order_the_work(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline", blocked_by=(3,))
    h.issue(2, "site", blocked_by=(1,))
    h.issue(3, "data")
    assert run_loop(h, monkeypatch)[0] == 0
    assert worker_order(h) == [3, 1, 2]


def test_a_blocked_by_cycle_blocks_both_issues_without_a_session(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline", blocked_by=(2,))
    h.issue(2, "site", blocked_by=(1,))
    assert run_loop(h, monkeypatch)[0] == 1
    assert h.starts("worker") == 0 and "blocked" in h.labels(1) and "blocked" in h.labels(2)
    assert any("a `Blocked by` cycle" in c for c in h.comments(1) + h.comments(2))


def test_one_send_back_then_approval_merges_within_two_rounds(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.scenario_data = {"reviewer": {"1": ["reject", "merge"]}}
    assert run_loop(h, monkeypatch)[0] == 0
    fix = prompts(h, "worker", 1)[1]
    assert fix.startswith("/issue 1 --orchestrated\n\n") and "was sent back" in fix
    assert "**Changes requested.**" in fix and "Do not open a second PR" in fix
    assert h.starts("reviewer") == 2 and len(prs_of(h, 1)) == 1 and prs_of(h, 1)[0]["state"] == "MERGED"


def test_two_send_backs_block_the_issue_and_the_run_goes_on(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.issue(2, "site")
    h.scenario_data = {"reviewer": {"1": ["reject", "reject"]}}
    code, _ = run_loop(h, monkeypatch)
    assert code == 1
    assert "blocked" in h.labels(1) and h.github()["issues"]["1"]["state"] == "OPEN"
    blocked = [c for c in h.comments(1) if c.startswith("**Blocked by the build.**")]
    assert len(blocked) == 1 and "got 2 review(s) in this run" in blocked[0] and "asserts the wrong status" in blocked[0]
    assert prompts(h, "worker", 1)[1:] and len(prompts(h, "worker", 1)) == 2, "no third worker after the last send-back"
    assert h.starts("reviewer") == 3 and h.github()["issues"]["2"]["state"] == "CLOSED"


def test_a_failed_worker_is_retried_once_and_its_dependent_is_blocked_without_a_session(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.issue(2, "site", blocked_by=(1,))
    h.issue(3, "data")
    h.scenario_data = {"worker": {"1": ["fail", "fail"]}}
    assert run_loop(h, monkeypatch)[0] == 1
    retry = prompts(h, "worker", 1)[1]
    assert "The previous attempt did not finish" in retry and "could not make the tests pass" in retry
    assert worker_order(h) == [1, 1, 3]
    assert "blocked" in h.labels(1) and "blocked" in h.labels(2)
    assert any("Blocked by #1, which is blocked." in c for c in h.comments(2))
    assert any("could not make the tests pass" in c for c in h.comments(1)), "the log tail goes on the issue"
    assert h.github()["issues"]["3"]["state"] == "CLOSED"


def test_a_worker_question_blocks_the_issue_without_a_retry(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.scenario_data = {"worker": {"1": "question"}}
    assert run_loop(h, monkeypatch)[0] == 1
    assert h.starts("worker") == 1 and h.starts("reviewer") == 0
    assert any("asked a question" in c for c in h.comments(1)) and "blocked" in h.labels(1)


def test_red_checks_on_the_approved_head_do_not_merge(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.gh["checks"] = {"1": ["success", "failure"]}    # green before the review, red when it comes to the merge
    assert run_loop(h, monkeypatch)[0] == 1
    assert prs_of(h, 1)[0]["state"] == "OPEN" and "blocked" in h.labels(1)
    assert any("is approved, but its check(s) tests are red" in c for c in h.comments(1))


def test_pending_checks_are_waited_for_before_the_review(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.gh["checks"] = {"1": ["pending", "pending", "success"]}
    code, sleeps = run_loop(h, monkeypatch)
    assert code == 0 and sleeps == [30, 30]


def test_a_usage_limit_sleeps_until_the_reset_and_repeats_the_same_step(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.scenario_data = {"worker": {"1": ["usage", "pr"]}}      # "... will reset at 3pm (Europe/Berlin)."
    code, sleeps = run_loop(h, monkeypatch)
    assert code == 0
    assert sleeps == [4 * 3600 + 60], "10:00 UTC is 11:00 in Berlin: four hours to 3pm, plus a minute"
    assert [e["role"] for e in h.events() if e["event"] == "start"] == ["worker", "worker", "reviewer"]
    assert prompts(h, "worker", 1)[0] == prompts(h, "worker", 1)[1] == "/issue 1 --orchestrated"


def test_the_reset_time_is_read_in_its_own_time_zone(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    run_loop(h, monkeypatch)        # no issues: renders and imports the script, sets the clock
    mod = h.mod
    assert mod.until_reset("You've hit your 5-hour limit · resets 10:50am (UTC)") == 50 * 60 + 60
    assert mod.until_reset("You've hit your limit · resets 9am (UTC)") == 23 * 3600 + 60
    assert mod.until_reset("Usage limit reached.") == 3600


def test_a_rerun_continues_the_open_pr_and_never_opens_a_second_one(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.scenario_data = {"reviewer": {"1": ["noverdict", "noverdict", "merge"]}}
    assert run_loop(h, monkeypatch)[0] == 1
    assert "blocked" in h.labels(1) and len(prs_of(h, 1)) == 1
    state = h.github()                       # the owner reads the reason and lets it go again
    state["issues"]["1"]["labels"] = [l for l in state["issues"]["1"]["labels"] if l != "blocked"] + ["ready"]
    h.state.write_text(json.dumps(state))
    assert run_loop(h, monkeypatch)[0] == 0
    assert h.starts("worker") == 1, "the second run picks up the ready PR without a worker"
    assert h.starts("reviewer") == 3 and len(prs_of(h, 1)) == 1 and prs_of(h, 1)[0]["state"] == "MERGED"
    assert len(summaries(h)) == 2


def test_the_summary_lists_every_issue_once_with_its_numbers(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.issue(2, "site")
    h.issue(3, "data", blocked_by=(2,))
    h.scenario_data = {"reviewer": {"1": ["reject", "merge"], "2": ["reject", "reject"]}, "denials": {"1": 2}}
    assert run_loop(h, monkeypatch)[0] == 1
    [summary] = summaries(h)
    assert "**1 merged, 2 blocked.**" in summary
    assert "| Issue | Result | Minutes | Review rounds | CI runs | Permission denials |" in summary
    assert "| #1 Issue 1 | merged | 0 | 2 | 2 | 4 |" in summary        # two worker sessions, two denials each
    assert "| #2 Issue 2 | blocked: PR #" in summary and "| 0 | 2 | 2 | 0 |" in summary
    assert "| #3 Issue 3 | blocked: Blocked by #2, which is blocked. | 0 | 0 | 0 | 0 |" in summary


def test_generated_files_are_committed_and_affected_tests_run_before_the_review(tmp_path: Path, monkeypatch) -> None:
    affected = tmp_path / "affected.txt"
    h = Harness(tmp_path, build={"generated_check": "test -f gen.txt || { echo gen > gen.txt; exit 1; }",
                                 "verify_affected": f"sh -c 'echo \"$@\" >> {affected}' affected"})
    h.issue(1, "pipeline")
    h.gh["live_heads"] = True
    assert run_loop(h, monkeypatch)[0] == 0
    assert git("show", "origin/main:gen.txt", cwd=h.repo) == "gen\n"
    assert affected.read_text().split() == ["gen.txt", "work/issue-1.txt"]
    pr = prs_of(h, 1)[0]
    assert pr["merged_sha"] == pr["reviews"][-1]["commit_id"], "the merge is pinned to the approved head, regenerated file included"


def test_red_affected_tests_send_the_worker_back_with_the_output(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path, build={"verify_affected": "echo 'FAILED tests/test_x.py::test_y' && false"})
    h.issue(1, "pipeline")
    assert run_loop(h, monkeypatch)[0] == 1
    assert "build.verify_affected failed" in prompts(h, "worker", 1)[1] and "FAILED tests/test_x.py" in prompts(h, "worker", 1)[1]
    assert h.starts("reviewer") == 0 and any("build.verify_affected failed" in c for c in h.comments(1))


def test_a_session_over_its_time_limit_is_killed_and_retried_once(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.scenario_data = {"worker": {"1": "hang"}}
    assert run_loop(h, monkeypatch, config={"worker_timeout_min": 0.02})[0] == 1
    assert h.starts("worker") == 2 and h.starts("reviewer") == 0
    assert any("timed out after 0.02 min" in c for c in h.comments(1))


def test_a_rerun_after_the_last_send_back_gives_the_worker_the_findings(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    h.issue(1, "pipeline")
    h.scenario_data = {"reviewer": {"1": ["reject", "reject", "merge"]}}
    assert run_loop(h, monkeypatch)[0] == 1
    state = h.github()
    state["issues"]["1"]["labels"] = [l for l in state["issues"]["1"]["labels"] if l != "blocked"] + ["ready"]
    h.state.write_text(json.dumps(state))
    assert run_loop(h, monkeypatch)[0] == 0
    assert len(prompts(h, "worker", 1)) == 3 and "was sent back" in prompts(h, "worker", 1)[2]
    assert len(prs_of(h, 1)) == 1 and prs_of(h, 1)[0]["state"] == "MERGED"


def test_only_the_clis_own_failure_counts_as_a_usage_limit(tmp_path: Path, monkeypatch) -> None:
    h = Harness(tmp_path)
    run_loop(h, monkeypatch)                       # no issues: renders and imports the script
    mod = h.mod
    mod.WT.mkdir(parents=True, exist_ok=True)
    prose = json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "Added a rate limit; it resets at midnight."}]}})
    mod.claude_cmd = lambda prompt, model: ["sh", "-c", f"echo '{prose}'; echo '{{\"type\": \"result\", \"is_error\": false}}'; exit 1"]
    error, limit, tail, _ = mod.one_session("worker", 1, "/issue 1 --orchestrated")
    assert (error, limit) == ("exited with 1", "") and "Added a rate limit" in tail
    mod.claude_cmd = lambda prompt, model: ["sh", "-c", "echo 'Claude AI usage limit reached. Your limit will reset at 3pm (Europe/Berlin).'; exit 1"]
    error, limit, _, _ = mod.one_session("worker", 1, "/issue 1 --orchestrated")
    assert "usage limit reached" in limit and mod.until_reset(limit) == 4 * 3600 + 60


def test_the_clis_errors_list_is_the_sessions_error(tmp_path: Path, monkeypatch) -> None:
    """The result record of a session over --max-turns, as claude 2.1.327 writes it: no `result`, the text in `errors`."""
    h = Harness(tmp_path)
    run_loop(h, monkeypatch)
    mod = h.mod
    mod.WT.mkdir(parents=True, exist_ok=True)
    record = json.dumps({"type": "result", "subtype": "error_max_turns", "is_error": True, "result": None,
                         "num_turns": 201, "permission_denials": [{"tool_name": "Bash", "tool_input": {"command": "docker ps"}}],
                         "errors": ["Reached maximum number of turns (200)"]})
    mod.claude_cmd = lambda prompt, model: ["sh", "-c", f"echo '{record}'; exit 1"]
    error, limit, _, denials = mod.one_session("worker", 1, "/issue 1 --orchestrated")
    assert (error, limit, denials) == ("Reached maximum number of turns (200)", "", 1)
