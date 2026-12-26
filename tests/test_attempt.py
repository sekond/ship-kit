"""Verify the journal invocation, summary and tracking issue refer to one attempt."""
import importlib.util
import json
import re
import sys
from unittest.mock import Mock

from rendered import ROOT


def test_a_failed_retry_invalidates_the_old_summary(monkeypatch, tmp_path):
    spec = importlib.util.spec_from_file_location("loop", ROOT / "scripts/build_serial.py")
    loop = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "fcntl", Mock(LOCK_EX=2, LOCK_NB=4))
    monkeypatch.setenv("INVOCATION_ID", "b" * 32)
    spec.loader.exec_module(loop)
    loop.ROOT = tmp_path
    loop.sessions.OUTSIDE = ()                  # the test runs outside the build unit
    loop.LOG_DIR = tmp_path / ".build/logs"
    loop.CONFIG["required_checks"] = ["test"]
    loop.CONFIG["reviewer_provider"] = "claude"     # no Codex role: this is about the run's record
    loop.resolve_milestone = lambda _: {"title": "first", "number": 2}
    loop.full_listing = lambda _: [{"number": 1, "state": "CLOSED"}]
    loop.scope.Approval = lambda *_: Mock(tasks={1: {}})
    loop.tracking_issue = lambda _: 45
    loop.notify = lambda *a, **kw: None
    comments = []
    loop.comment = lambda *args: comments.append(args)
    path = tmp_path / ".build/current-run.json"
    assert loop.run("2") == 0
    before = json.loads(path.read_text())
    assert re.fullmatch("[0-9a-f]{32}", before["run_id"])
    assert before["tracking"] == comments[0][0] == 45 and before["milestone"] == "first"
    assert before["repo"] == loop.REPO and before["invocation_id"] == "b" * 32
    assert f"<!-- build-run: {before['run_id']} -->" in comments[0][1].splitlines()
    loop.resolve_milestone = lambda _: None
    monkeypatch.setenv("INVOCATION_ID", "c" * 32)
    assert loop.run("2") == 5
    after = json.loads(path.read_text())
    assert after["run_id"] != before["run_id"] and after["tracking"] is None
    assert after["invocation_id"] == "c" * 32 and len(comments) == 1
