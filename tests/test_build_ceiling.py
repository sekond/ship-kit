"""build_ceiling.py: what one run may start and spend (#441). The module by itself, what the two stream
readers hand it, and where a repository's keys are checked (sync, the preflight). The loop's side is in
tests/test_run_ceiling.py."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

from harness import Harness, git
from rendered import ROOT


def script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ceiling, claude, provider = map(script, ("build_ceiling", "build_claude", "build_provider"))
NAN, INF = float("nan"), float("inf")


def test_without_the_keys_there_is_no_ceiling() -> None:
    for config in ({}, {"run_max_sessions": None, "run_max_usd": None}, {"run_max_sessions": "", "run_max_usd": ""}):
        tally = ceiling.Tally(config)
        for _ in range(500):
            tally.start()
        assert not tally.limited and tally.reached() == "" and tally.sessions == 500
        assert ceiling.describe(config) == "none (build.run_max_sessions and build.run_max_usd are empty)"
    assert ceiling.Tally({"max_budget_usd": "broken"}).reached() == ""        # a key nothing asks about is not read


@pytest.mark.parametrize("key, value", [
    ("run_max_sessions", 0), ("run_max_sessions", -1), ("run_max_sessions", 2.0), ("run_max_sessions", True),
    ("run_max_sessions", "3"), ("run_max_sessions", [3]), ("run_max_sessions", NAN),
    ("run_max_usd", 0), ("run_max_usd", 0.0), ("run_max_usd", -5), ("run_max_usd", True), ("run_max_usd", "50"),
    ("run_max_usd", NAN), ("run_max_usd", INF), ("run_max_usd", [50]), ("run_max_usd", False),
    ("run_max_sessions", False)])
def test_a_value_that_is_no_ceiling_is_refused_and_named(key: str, value) -> None:
    with pytest.raises(ValueError, match=rf"build\.{key} must be"):
        ceiling.limits({key: value, "max_budget_usd": 25})
    with pytest.raises(ValueError):
        ceiling.Tally({key: value, "max_budget_usd": 25})


@pytest.mark.parametrize("budget", [0, -1, "25", None, True, NAN, INF])
def test_a_cost_ceiling_needs_the_session_budget_a_session_without_a_figure_counts_with(budget) -> None:
    with pytest.raises(ValueError, match=r"build\.max_budget_usd must be a number above 0"):
        ceiling.limits({"run_max_usd": 50, "max_budget_usd": budget})
    assert ceiling.limits({"run_max_sessions": 3, "max_budget_usd": budget}) == (3, None)   # sessions alone need none


def test_the_ceiling_in_words() -> None:
    assert ceiling.describe({"run_max_sessions": 1}) == "1 session"
    assert ceiling.describe({"run_max_sessions": 12, "max_budget_usd": 25}) == "12 sessions"
    assert ceiling.describe({"run_max_usd": 50, "max_budget_usd": 25}) == (
        "50 USD (a session without a cost figure counts with 25 USD)")
    assert ceiling.describe({"run_max_sessions": 12, "run_max_usd": 7.5, "max_budget_usd": 2.25}) == (
        "12 sessions and 7.5 USD (a session without a cost figure counts with 2.25 USD)")
    assert ceiling.describe({"run_max_usd": 50}) == "50 USD (a session without a cost figure counts with 25 USD)"


def test_the_run_stops_before_the_session_that_would_pass_the_session_ceiling() -> None:
    tally = ceiling.Tally({"run_max_sessions": 3})
    for started in range(3):
        assert tally.reached() == "", started
        tally.start()
        tally.end(0.4)
    assert tally.reached() == "3 of 3 sessions started (build.run_max_sessions)"
    assert tally.limited and tally.line() == "3 of 3 sessions started, 1.2 USD counted"


def test_a_session_counts_from_its_start_whatever_becomes_of_it() -> None:
    tally = ceiling.Tally({"run_max_sessions": 1, "run_max_usd": 100, "max_budget_usd": 25})
    tally.start()                                  # it never ended: killed, or the loop failed on its output
    assert tally.reached() == "1 of 1 sessions started (build.run_max_sessions)" and tally.spent == 25


def test_reported_costs_add_up_to_the_cost_ceiling() -> None:
    tally = ceiling.Tally({"run_max_usd": 5, "max_budget_usd": 25})
    for cost in (1.5, 0, 3.25):
        assert tally.reached() == ""
        tally.start()
        tally.end(cost)
    assert tally.spent == 4.75 and tally.reached() == ""
    tally.start()
    tally.end(0.25)
    assert tally.reached() == "5 USD counted, the ceiling is 5 USD (build.run_max_usd)"
    tally.start()
    tally.end(2.004)                               # a session that ran anyway is counted as any other
    assert tally.reached() == "7 USD counted, the ceiling is 5 USD (build.run_max_usd)"
    assert tally.line() == "5 sessions started, 7 of 5 USD counted"


@pytest.mark.parametrize("cost", [None, NAN, INF, -INF, -0.01, True, False, "3.5", [1], {"usd": 1}])
def test_a_session_without_a_cost_figure_counts_with_the_session_budget(cost) -> None:
    tally = ceiling.Tally({"run_max_usd": 40, "max_budget_usd": 25})
    tally.start()
    tally.end(cost)
    assert tally.spent == 25 and tally.reached() == ""
    tally.start()
    tally.end(1.5)
    assert tally.spent == 26.5 and tally.reached() == ""
    tally.start()
    tally.end(cost)
    assert tally.reached() == ("51.5 USD counted, the ceiling is 40 USD (build.run_max_usd; 2 sessions without "
                               "a cost figure count with 25 USD each)")
    assert tally.line() == ("3 sessions started, 51.5 of 40 USD counted; 2 sessions without a cost figure count "
                            "with 25 USD each")


def test_while_a_session_runs_it_holds_its_whole_budget() -> None:
    tally = ceiling.Tally({"run_max_usd": 30, "max_budget_usd": 25})
    tally.start()
    assert tally.spent == 25
    tally.end(2)
    assert tally.spent == 2
    tally.end(2)                                   # one figure per session: a second one is not another session's
    assert tally.spent == 2 and tally.sessions == 1
    assert tally.line() == "1 session started, 2 of 30 USD counted"


def test_the_session_ceiling_is_named_first_when_both_are_reached() -> None:
    tally = ceiling.Tally({"run_max_sessions": 1, "run_max_usd": 1, "max_budget_usd": 25})
    tally.start()
    tally.end(3)
    assert tally.reached().startswith("1 of 1 sessions started")
    assert tally.line() == "1 of 1 sessions started, 3 of 1 USD counted"


@pytest.mark.parametrize("budget", ["25", None, True, -1, float("nan")])
def test_whatever_session_budget_the_limits_accept_the_summary_can_print(budget) -> None:
    config = {"run_max_sessions": 10, "max_budget_usd": budget}       # no run_max_usd: the budget is not judged
    assert ceiling.limits(config) == (10, None) and ceiling.describe(config) == "10 sessions"
    tally = ceiling.Tally(config)
    tally.start()
    tally.end(0.5)
    assert tally.line() == "1 of 10 sessions started, 0.5 USD counted"
    tally.start()
    tally.end(None)                                # a Codex session: no figure, and none to count it with
    assert tally.spent == 0.5 and not tally.reached()
    assert tally.line() == ("2 of 10 sessions started, 0.5 USD counted; 1 session without a cost figure is not "
                            "in the sum (build.max_budget_usd is no number)")
    tally.start()
    assert tally.line().endswith("; 2 sessions without a cost figure are not in the sum (build.max_budget_usd is no number)")


# ---- what the two providers' streams hand over

def result(**fields) -> str:
    return json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "done", **fields})


def test_claude_codes_result_record_gives_the_cost() -> None:
    assert claude.Stream(result(total_cost_usd=0.2163)).cost == 0.2163
    assert claude.Stream(result(total_cost_usd=0)).cost == 0
    assert claude.Stream(result()).cost is None                              # no figure in the record
    assert claude.Stream("").cost is None                                    # a timeout: no record at all
    assert claude.Stream('{"type": "assistant", "message": {"content": []}}').cost is None
    assert claude.Stream("not json\n" + result(total_cost_usd=1.5)).cost == 1.5
    assert claude.Stream(result(total_cost_usd=1.0) + "\n" + result(total_cost_usd=2.5)).cost == 2.5   # the last record's
    tally = ceiling.Tally({"run_max_usd": 30, "max_budget_usd": 25})
    for raw, spent in ((result(total_cost_usd="1.5"), 25), (result(total_cost_usd=None), 50),
                       (result(total_cost_usd=-1), 75), (result(total_cost_usd=0.5), 75.5)):
        tally.start()
        tally.end(claude.Stream(raw).cost)
        assert tally.spent == spent, raw


def test_a_codex_session_has_no_cost_figure() -> None:
    raw = "\n".join(json.dumps(e) for e in (
        {"type": "thread.started", "thread_id": "t-1"}, {"type": "turn.started"},
        {"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": "done"}},
        {"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 5, "total_cost_usd": 0.01}}))
    stream = provider.Stream(raw)
    assert stream.cost is None and provider.Stream("").cost is None
    tally = ceiling.Tally({"run_max_usd": 30, "max_budget_usd": 25})
    tally.start()
    tally.end(stream.cost)
    assert tally.spent == 25


# ---- a repository's keys: sync and the preflight

def preflight(h: Harness) -> tuple[int, str]:
    (h.repo / "issues.json").write_text(json.dumps([{"number": 1, "title": "Issue 1", "body": "Files: src/app.py\n"}]))
    out = subprocess.run([sys.executable, "scripts/build_preflight.py", "issues.json"], cwd=h.repo,
                         capture_output=True, text=True)
    return out.returncode, out.stdout + out.stderr


@pytest.mark.parametrize("build, line", [
    ({}, "run ceiling: none (build.run_max_sessions and build.run_max_usd are empty)"),
    ({"run_max_sessions": 12}, "run ceiling: 12 sessions"),
    ({"run_max_sessions": 12, "run_max_usd": 60},
     "run ceiling: 12 sessions and 60 USD (a session without a cost figure counts with 25 USD)")])
def test_the_preflight_prints_the_ceiling_the_owner_approves_with_the_scope(tmp_path: Path, build: dict, line: str) -> None:
    h = Harness(tmp_path, build={"required_checks": ["tests"], **build})
    code, out = preflight(h)
    assert code == 0 and line in out.splitlines() and "preflight: ok" in out, out
    rendered = json.loads((h.repo / "scripts/build_serial.py").read_text().split("CONFIG = json.loads(r'''")[1].split("'''")[0])
    assert rendered["run_max_sessions"] == build.get("run_max_sessions")
    assert rendered["run_max_usd"] == build.get("run_max_usd")


def test_the_preflight_names_a_ceiling_the_loop_would_refuse(tmp_path: Path) -> None:
    h = Harness(tmp_path, build={"required_checks": ["tests"], "run_max_sessions": 4})
    path = h.repo / "scripts/build_serial.py"                 # changed by hand after the sync
    path.write_text(path.read_text().replace('"run_max_sessions": 4', '"run_max_sessions": 0'))
    code, out = preflight(h)
    assert code == 1 and "build.run_max_sessions must be a whole number from 1 (empty: no ceiling): the loop refuses to start" in out
    assert "run ceiling:" not in out and "preflight: ok" not in out


@pytest.mark.parametrize("build, said", [
    ({"run_max_sessions": 0}, "build.run_max_sessions must be a whole number from 1"),
    ({"run_max_sessions": "ten"}, "build.run_max_sessions must be a whole number from 1"),
    ({"run_max_usd": -1}, "build.run_max_usd must be a number above 0"),
    ({"run_max_usd": 50, "max_budget_usd": 0}, "build.max_budget_usd must be a number above 0")])
def test_sync_refuses_what_the_loop_would_refuse(tmp_path: Path, build: dict, said: str) -> None:
    import yaml
    h = Harness(tmp_path, build={"required_checks": ["tests"]})
    kit = Path(__file__).resolve().parent.parent
    cfg = yaml.safe_load((h.repo / ".ship-kit.yml").read_text())
    cfg["build"] = {**cfg["build"], **build}
    (h.repo / ".ship-kit.yml").write_text(yaml.safe_dump(cfg))
    before = git("status", "--porcelain", "--", "scripts", cwd=h.repo)
    proc = subprocess.run([sys.executable, str(kit / "sync.py"), str(h.repo)], capture_output=True, text=True)
    assert proc.returncode != 0 and said in proc.stdout + proc.stderr, proc.stdout + proc.stderr
    assert git("status", "--porcelain", "--", "scripts", cwd=h.repo) == before      # nothing rendered
