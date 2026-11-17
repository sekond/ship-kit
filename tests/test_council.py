"""scripts/council.py against a fake llm-council HTTP API."""
from __future__ import annotations

import http.server
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from rendered import render


class FakeCouncil(http.server.BaseHTTPRequestHandler):
    reply: dict = {}
    prompts: list[str] = []

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
        if self.path == "/api/conversations":
            out = {"id": "c1", "messages": []}
        else:
            FakeCouncil.prompts.append(body["content"])
            out = FakeCouncil.reply
        data = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


@pytest.fixture()
def council():
    srv = http.server.HTTPServer(("127.0.0.1", 0), FakeCouncil)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    FakeCouncil.prompts = []
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def reply(chair: str, members: dict[str, str]) -> dict:
    return {"stage1": [{"model": m, "response": r} for m, r in members.items()],
            "stage2": [],
            "stage3": {"model": "chair/x", "response": chair},
            "metadata": {"aggregate_rankings": [{"model": m, "average_rank": i + 1.0, "rankings_count": 3}
                                                for i, m in enumerate(members)]}}


def run(url: str | None, *args: str, cwd: Path) -> subprocess.CompletedProcess:
    script = render() / "scripts" / "council.py"
    # setup-python's interpreter finds libpython through LD_LIBRARY_PATH; without it the child
    # exits 127 on any runner whose system Python is not the same minor version (#58).
    keep = {k: os.environ[k] for k in ("LD_LIBRARY_PATH",) if k in os.environ}
    env = {"PATH": "/usr/bin:/bin"} | keep | ({"LLM_COUNCIL_URL": url} if url else {})
    return subprocess.run([sys.executable, str(script), *args], capture_output=True, text=True, cwd=cwd, env=env, timeout=60)


def test_spec_verdict_dissent_and_files(council: str, tmp_path: Path) -> None:
    (tmp_path / "prd.md").write_text("# PRD\nDone when: it works.\n")
    FakeCouncil.reply = reply("Two gaps.\nVERDICT: REVISE",
                              {"a/one": "gap\nVERDICT: REVISE", "b/two": "gap\nVERDICT: REVISE", "c/three": "fine\nVERDICT: SOUND"})
    r = run(council, "--purpose", "spec", "--file", "prd.md", "--out", "out/council.md", cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith("**Council: REVISE**") and "2 of 3 members agree" in r.stdout
    assert "**Dissent**" in r.stdout and "*c/three* (SOUND)" in r.stdout and "*a/one*" not in r.stdout.split("**Dissent**")[1]
    assert "===== prd.md =====" in FakeCouncil.prompts[0] and "VERDICT: SOUND` or `VERDICT: REVISE" in FakeCouncil.prompts[0]
    assert (tmp_path / "out" / "council.md").read_text() == r.stdout


def test_majority_decides_when_the_chairman_omits_the_line(council: str, tmp_path: Path) -> None:
    FakeCouncil.reply = reply("Looks risky.", {"a/1": "VERDICT: BLOCK", "b/2": "VERDICT: BLOCK", "c/3": "VERDICT: APPROVE"})
    r = run(council, "--purpose", "merge", cwd=tmp_path)
    assert r.returncode == 0 and r.stdout.startswith("**Council: BLOCK**")


def test_unreachable_council_exits_2(tmp_path: Path) -> None:
    r = run("http://127.0.0.1:9", "--purpose", "spec", cwd=tmp_path)
    assert r.returncode == 2 and "unreachable" in r.stderr


def test_unconfigured_council_exits_2(tmp_path: Path) -> None:
    r = run(None, "--purpose", "spec", cwd=tmp_path)
    assert r.returncode == 2 and "not configured" in r.stderr


def test_large_files_are_cut(council: str, tmp_path: Path) -> None:
    (tmp_path / "big.diff").write_text("x" * 200_000)
    FakeCouncil.reply = reply("VERDICT: APPROVE", {"a/1": "VERDICT: APPROVE"})
    r = run(council, "--purpose", "merge", "--file", "big.diff", cwd=tmp_path)
    assert r.returncode == 0 and "[… cut: 50000 more characters]" in FakeCouncil.prompts[0]


def test_switches_render_into_the_skills() -> None:
    root = render({"build": {"council": {"spec": True, "risky_merge": True, "risky_paths": ["**/migrations/**"]}}})
    build = (root / ".claude" / "skills" / "build" / "SKILL.md").read_text()
    review = (root / ".claude" / "skills" / "review" / "SKILL.md").read_text()
    assert "`build.council.spec`: on" in build and "scripts/council.py --purpose spec" in build
    assert "`build.council.risky_merge`: on" in review and "`**/migrations/**`" in review
    off = (render() / ".claude" / "skills" / "build" / "SKILL.md").read_text()
    assert "`build.council.spec`: off" in off


def test_unknown_council_key_is_rejected() -> None:
    with pytest.raises(ValueError, match="build.council: unknown keys"):
        render({"build": {"council": {"specs": True}}})


def test_a_claude_member_is_pointed_out_and_the_call_is_recorded(council: str, tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    FakeCouncil.reply = reply("fine\nVERDICT: SOUND", {"anthropic/claude-x": "VERDICT: SOUND", "b/two": "VERDICT: SOUND"})
    r = run(council, "--purpose", "spec", cwd=tmp_path)
    assert r.returncode == 0 and "anthropic/claude-x is a Claude model" in r.stdout
    rec = json.loads((tmp_path / ".build" / "council.jsonl").read_text().splitlines()[-1])
    assert rec["purpose"] == "spec" and rec["verdict"] == "SOUND" and rec["agree"] == 2 and rec["members"] == 2


def test_the_report_file_is_written_to_a_temp_file_and_renamed(council: str, tmp_path: Path, monkeypatch) -> None:
    import importlib.util
    spec = importlib.util.spec_from_file_location("council_under_test", render() / "scripts" / "council.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    FakeCouncil.reply = reply("VERDICT: APPROVE", {"a/1": "VERDICT: APPROVE"})
    monkeypatch.setenv("LLM_COUNCIL_URL", council)
    out = tmp_path / "sub" / "council.md"
    out.parent.mkdir()
    out.write_text("old complete report")
    renames: list = []
    real = os.replace

    def spy(src, dst):
        renames.append((Path(src), Path(dst), Path(src).read_text()))
        real(src, dst)
    monkeypatch.setattr(mod.os, "replace", spy)
    assert mod.main(["--purpose", "merge", "--out", str(out)]) == 0
    assert len(renames) == 1
    src, dst, written = renames[0]
    assert dst == out and src != out and src.parent == out.parent, "a temp file beside the target"
    assert written.startswith("**Council: APPROVE**"), "complete before it replaces the target"
    assert out.read_text() == written
    assert [p.name for p in out.parent.iterdir()] == ["council.md"], "no temp file left behind"


def test_a_failed_write_leaves_the_old_report_and_no_temp_file(council: str, tmp_path: Path, monkeypatch) -> None:
    import importlib.util
    spec = importlib.util.spec_from_file_location("council_under_test2", render() / "scripts" / "council.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    FakeCouncil.reply = reply("VERDICT: APPROVE", {"a/1": "VERDICT: APPROVE"})
    monkeypatch.setenv("LLM_COUNCIL_URL", council)
    out = tmp_path / "council.md"
    out.write_text("old complete report")

    def boom(src, dst):
        raise OSError("disk gone")
    monkeypatch.setattr(mod.os, "replace", boom)
    with pytest.raises(OSError):
        mod.main(["--purpose", "merge", "--out", str(out)])
    assert out.read_text() == "old complete report"
    assert [p.name for p in tmp_path.iterdir()] == ["council.md"]


def test_the_merge_brief_keeps_settled_and_older_behaviour_out_of_a_block() -> None:
    import importlib.util, json as _json
    src = (Path(__file__).resolve().parents[1] / "templates" / "scripts" / "council.py").read_text()
    brief = src[src.index('"merge": {'):src.index('"ask": {')]
    assert "already exists on the base branch" in brief and "never a reason for BLOCK" in brief
