"""Rehearse a kit upgrade and rollback on a disposable v2 approval. Run from ship-kit."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tests"))
import harness
import test_build_serial as serial

BASELINE = "a5b4a65858f29f973d4aae743e87d5ff977822d8"


def rehearse(work):
    with pytest.MonkeyPatch.context() as mp:
        for key in ("GH_TOKEN", "GITHUB_TOKEN", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "SSH_AUTH_SOCK"):
            mp.delenv(key, raising=False)
        mp.setenv("HOME", str(work))
        mp.setenv("GIT_CONFIG_NOSYSTEM", "1")
        mp.setenv("GIT_ALLOW_PROTOCOL", "file")
        old = work / "baseline"
        old.mkdir()
        archive = subprocess.check_output(["git", "archive", BASELINE], cwd=ROOT)
        subprocess.run(["tar", "-xf", "-", "-C", str(old)], input=archive, check=True)
        mp.setattr(harness, "KIT", old)
        h = harness.Harness(work, build={"max_budget_usd": 7, "max_turns": 61, "advisor_model": ""})
        h.issue(1, "pipeline", labels=("blocked",))
        serial.approve(h)

        def git(*args):
            return harness.git(*args, cwd=h.repo)

        ref = "refs/ship-kit/approved/1"
        before = git("rev-parse", ref)
        pin = h.repo / "docs/prd/milestone-1.scope.json"
        initial = pin.read_bytes()
        tree = git("rev-parse", "HEAD^{tree}")
        assert serial.run_loop(h, mp)[0] == 0
        mp.setattr(harness, "KIT", ROOT)
        subprocess.run([sys.executable, str(ROOT / "sync.py"), str(h.repo)], check=True)
        assert (h.repo / "scripts/build_contract.py").is_file()
        git("add", "-A")
        git("commit", "-qm", "upgrade kit")
        git("push", "-q", "origin", "main")
        assert serial.run_loop(h, mp)[0] == 0 and not serial.worker_order(h)
        assert pin.read_bytes() == initial and git("rev-parse", ref) == before
        git("revert", "--no-edit", "HEAD")
        git("push", "-q", "origin", "main")
        assert git("rev-parse", "HEAD^{tree}") == tree
        assert not (h.repo / "scripts/build_contract.py").exists()
        mp.setattr(harness, "KIT", old)
        serial.relabel_ready(h, 1)
        for _ in range(2):
            assert serial.run_loop(h, mp)[0] == 0
            assert pin.read_bytes() == initial and git("rev-parse", ref) == before
            assert serial.worker_order(h) == [1] and h.mod.CONFIG["max_budget_usd"] == 7
            assert len(serial.prs_of(h, 1)) == 1 and serial.prs_of(h, 1)[0]["state"] == "MERGED"
        print("PASS: original tree and approval restored, one worker and one PR after two restarts")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("enable assertions")
    with tempfile.TemporaryDirectory() as directory:
        rehearse(Path(directory))
