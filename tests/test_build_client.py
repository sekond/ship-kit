"""Both clients use the same rendered controller and owner gate."""
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest
import yaml

from harness import EXAMPLE, KIT
from rendered import ROOT
from test_routing import route, evidence, observed, NOW

spec = importlib.util.spec_from_file_location("build_client", ROOT / "scripts/build_client.py")
client = importlib.util.module_from_spec(spec)
spec.loader.exec_module(client)


def test_preview_is_read_only_and_client_neutral(monkeypatch, tmp_path):
    loop = client.load("build_serial")
    loop.ROOT = tmp_path
    loop.CONFIG["required_checks"] = ["tests"]
    rows = [dict(number=1, title="CSS", body="change color", reopened=False)]
    labels = []
    loop.gh = lambda *a, **k: dict(rows[0], labels=labels, state="open", milestone={"number": 7})
    loop.scope.snapshot = lambda *a: ({"number": 7}, rows)
    loop.sh = lambda args: SimpleNamespace(stdout="a"*40)
    policy = dict(enabled=True, repo=loop.REPO, defaults={"prefer": "claude"}, repository={},
                  owner=["claude", "codex"], allowed=["claude", "codex"], approvals={},
                  tasks={"1": dict(files=["app.css"], writes=["app.css"], evidence=None,
                                  routes=[dict(route(p), inputs=["issue", "app.css"]) for p in ("claude", "codex")])},
                  proofs=[evidence("claude"), evidence("codex")])
    monkeypatch.setattr(client, "policy", lambda loop: policy)
    monkeypatch.setattr(client, "now", lambda: NOW)
    monkeypatch.setattr(client, "observe", observed)
    opts = ["preview", "7", "--prefer", "codex"]
    left, right = [client.request(loop, [name, *opts]) for name in ("claude", "codex")]
    assert left == right
    assert left["plan"]["tasks"][0]["routes"]["implementation"][0]["provider"] == "codex"
    assert left["plan"]["extra_cents"] == 0
    assert not list(tmp_path.iterdir())
    labels.append({"name": "risk:critical"})
    with pytest.raises(ValueError):
        client.request(loop, ["claude", *opts])
    policy["enabled"] = False
    with pytest.raises(ValueError):
        client.request(loop, ["codex", *opts])


@pytest.mark.parametrize("args", [["unknown", "status", "1"], ["codex", "start", "7"],
                                  ["claude", "preview", "1", "--only", "codex", "--prefer", "claude"],
                                  ["claude", "recover", "1", "--approval", "a"*64],
                                  ["codex", "status", "0"], ["claude", "plan", "2", "--pay"]])
def test_bad_flags_are_refused_before_any_io(args):
    with pytest.raises(ValueError):
        client.request(None, args)


def test_render_guidance_preserves_project_content(tmp_path):
    cfg = yaml.safe_load(EXAMPLE.read_text())
    path = tmp_path / ".ship-kit.yml"
    path.write_text(yaml.safe_dump(cfg))
    agents = tmp_path / "AGENTS.md"
    claude = tmp_path / "CLAUDE.md"
    agents.write_text("# Project rules\n")
    claude.write_text("# Local Claude rules\n")
    nested = tmp_path / "src/AGENTS.md"
    nested.parent.mkdir()
    nested.write_text("custom")
    def sync():
        return subprocess.run([sys.executable, str(KIT/"sync.py"), str(tmp_path)], capture_output=True)
    assert sync().returncode == 0
    assert agents.read_text() == "# Project rules\n"
    cfg["build_clients"] = ["claude", "codex"]
    path.write_text(yaml.safe_dump(cfg))
    assert sync().returncode == 0
    texts = [p.read_text() for p in (agents, claude)]
    assert all("build_client.py" in s for s in texts)
    assert texts[0].startswith("# Project rules") and texts[1].startswith("# Local Claude rules")
    assert sync().returncode == 0 and texts == [p.read_text() for p in (agents, claude)]
    assert nested.read_text() == "custom"
    broken = texts[0].split("<!-- <<< ship-kit")[0]
    agents.write_text(broken)
    assert sync().returncode and agents.read_text() == broken


def test_clients_cannot_schedule_two_controllers(monkeypatch, tmp_path):
    # Exercise the legacy route independent of the test runner's migration state.
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    import contextlib
    calls = []
    pin = dict(tasks=[])
    loop = SimpleNamespace(ROOT=tmp_path, REPO="example/app", sh=lambda args: SimpleNamespace(stdout=""),
                           isolation=SimpleNamespace(
        locked=lambda folder: contextlib.nullcontext(True), prepare=lambda title: calls.append(title),
        UNIT="owner.service"))
    (tmp_path / ".build").mkdir()
    monkeypatch.setattr(client, "approved", lambda *args: (pin, "a"*40, {}))
    monkeypatch.setattr(client.subprocess, "run", lambda args, **kw: calls.append(args))
    args = ["start", "7", "--approval", "a"*64]
    reply = client.request(loop, ["claude", *args])
    assert reply["phase"] == "starting"
    assert (tmp_path / ".build/.gitignore").read_text() == "*\n"
    with pytest.raises(ValueError):
        client.request(loop, ["codex", *args])
    assert len(calls) == 2 and calls[-1][-1] == "owner.service"


def test_private_state_is_ignored_before_launch(tmp_path):
    def sh(args):
        return subprocess.run(args, cwd=tmp_path, check=True, text=True, capture_output=True)

    sh(["git", "init"])
    folder = tmp_path / ".build"
    folder.mkdir()
    loop = SimpleNamespace(ROOT=tmp_path, sh=sh)
    client.protect_state(loop)
    client.protect_state(loop)
    (folder / "routed-7.json").write_text("private")
    sh(["git", "add", "-A"])
    assert not sh(["git", "ls-files"]).stdout
    (folder / ".gitignore").write_text("logs/\n")
    with pytest.raises(ValueError):
        client.protect_state(loop)
    assert (folder / ".gitignore").read_text() == "logs/\n"
    (folder / ".gitignore").write_text("*\n")
    sh(["git", "add", "-f", ".build/routed-7.json"])
    with pytest.raises(ValueError):
        client.protect_state(loop)


def test_invalid_marker_preserves_claude(tmp_path):
    shutil.copy(EXAMPLE, tmp_path / ".ship-kit.yml")
    guidance = tmp_path / "CLAUDE.md"
    content = "<!-- <<< ship-kit -->\n# Keep me\n"
    guidance.write_text(content)
    proc = subprocess.run([sys.executable, str(KIT/"sync.py"), str(tmp_path)], capture_output=True)
    assert proc.returncode and guidance.read_text() == content


def test_comparison_only_uses_trusted_tree():
    refs = []
    def sh(args, **kw):
        refs.append(args[-1])
        return SimpleNamespace(stdout="base text", returncode=0)
    host = SimpleNamespace(loop=SimpleNamespace(sh=sh), role=client.load("build_role"))
    req = dict(role="review", base="a"*40, head="b"*40)
    view = client.comparison(host, req, ["issue", "app.py", "guide:AGENTS.md"])
    assert view == {"before": {"app.py": "base text"}, "guidance": {"AGENTS.md": "base text"}}
    assert all("b"*40 not in arg for arg in refs)
    assert "a"*40 + ":AGENTS.md" in refs
    with pytest.raises(ValueError):
        client.comparison(host, req, ["guide:../other"])
