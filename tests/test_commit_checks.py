"""Exercise the shipped hook and the actual rendered Actions step on real Git objects."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from rendered import ROOT

SCRIPT = "scripts/check_commit.py"
TOKEN = "ghp_" + "Z" * 36


def git(repo, *args, check=True):
    return subprocess.run(["git", *args], cwd=repo, text=True, capture_output=True, check=check)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.name", "Test")
    git(tmp_path, "config", "user.email", "test@example.invalid")
    git(tmp_path, "config", "core.autocrlf", "false")
    return tmp_path


def check(repo, *args):
    return subprocess.run([sys.executable, "-I", ROOT / SCRIPT, *args], cwd=repo,
                          capture_output=True, text=True)


def stage(repo, value, name="some file"):
    path = repo / name
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(value.encode())
    git(repo, "add", "--", name)
    return path


@pytest.mark.parametrize("value", [TOKEN, "AKIA" + "X" * 16, "-----BEGIN " + "RSA PRIVATE KEY-----",
                                   "api_key = '" + "fake9" * 6 + "'", "sk-live-" + "P" * 40],
                         ids=["github", "aws", "private-key", "api-key", "service-key"])
def test_staged_not_worktree_including_initial_commit(repo, value):
    path = stage(repo, "prefix\0" + value + "\n")
    path.write_text("clean\n")
    result = check(repo)
    assert result.returncode == 1 and "some file" in result.stderr
    assert value not in result.stderr + result.stdout
    stage(repo, "api_key = os.environ['API_KEY']\ntask-run-integration-tests-on-linux\n")
    path.write_text(value)
    assert check(repo).returncode == 0


def test_install_and_real_commit(repo):
    stage(repo, (ROOT / SCRIPT).read_text(), SCRIPT)
    assert check(repo, "--install").returncode == 0
    assert (repo / ".git/hooks/pre-commit").is_file()
    stage(repo, "<<<<<<< ours\n")
    blocked = git(repo, "commit", "-m", "unresolved", check=False)
    assert blocked.returncode and "conflict" in blocked.stderr
    stage(repo, TOKEN)
    blocked = git(repo, "commit", "-m", "unsafe", check=False)
    assert blocked.returncode and "credential" in blocked.stderr and TOKEN not in blocked.stderr
    stage(repo, "safe\n")
    git(repo, "commit", "-m", "safe")
    git(repo, "rm", "some file")
    git(repo, "commit", "-m", "delete")


def test_install_preserves_existing_hooks(repo):
    existing = repo / ".git/hooks/pre-commit"
    existing.parent.mkdir(exist_ok=True)
    existing.write_text("custom")
    assert check(repo, "--install").returncode != 0
    assert existing.read_text() == "custom"
    git(repo, "config", "core.hooksPath", "custom")
    assert check(repo, "--install").returncode != 0
    assert git(repo, "config", "core.hooksPath").stdout.strip() == "custom"
    assert not (repo / "custom/pre-commit").exists()


def run_ci(repo, base):
    workflow = yaml.safe_load((ROOT / ".github/workflows/issue-link.yml").read_text())
    checkout, scan = workflow["jobs"]["check"]["steps"][-2:]
    assert checkout["with"]["persist-credentials"] is False
    assert checkout["with"]["fetch-depth"] == 0
    assert scan["env"]["BASE"] == "${{ github.event.pull_request.base.sha }}"
    assert scan["env"]["HEAD"] == "${{ github.event.pull_request.head.sha }}"
    bash = "bash" if os.name != "nt" else Path(shutil.which("git")).parents[1] / "bin/bash.exe"
    env = dict(os.environ, BASE=base, HEAD=git(repo, "rev-parse", "HEAD").stdout.strip(),
               RUNNER_TEMP=str(repo / ".git"))
    return subprocess.run([bash, "-e", "-c", scan["run"]], cwd=repo, env=env,
                          capture_output=True, text=True)


def test_pr_bootstrap_and_tampered_scanner(repo):
    git(repo, "commit", "--allow-empty", "-m", "base")
    base = git(repo, "rev-parse", "HEAD").stdout.strip()
    shutil.copytree(ROOT, repo, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
    # Git stores the scanner with LF as mandated by sync.py's managed .gitattributes.
    stage(repo, (ROOT / SCRIPT).read_text(), SCRIPT)
    git(repo, "add", ".")
    git(repo, "commit", "-m", "adopt")
    clean = run_ci(repo, base)
    assert clean.returncode == 0, clean.stderr
    adopted = git(repo, "rev-parse", "HEAD").stdout.strip()
    stage(repo, "raise SystemExit(0)\n", SCRIPT)
    git(repo, "commit", "-m", "stale hash")
    assert run_ci(repo, adopted).returncode != 0
    stage(repo, TOKEN)
    git(repo, "commit", "-m", "unsafe")
    git(repo, "rm", "some file")
    git(repo, "commit", "-m", "removed but still in PR history")
    assert run_ci(repo, base).returncode != 0
    result = run_ci(repo, adopted)
    assert result.returncode == 1 and "credential" in result.stderr
    assert TOKEN not in result.stdout + result.stderr
    assert check(repo, "--range", "0" * 40, adopted).returncode != 0
