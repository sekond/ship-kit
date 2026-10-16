"""The Release workflow creates the release tag itself (#749).

A Claude Code session on the web cannot push tags, so v2.1.0 merged and never tagged. The
tag job now tags the commit that last changed VERSION and pushes it. This runs the step's
own shell in a scratch clone with a local bare origin: no network, no GitHub.
release.yml is rendered from the ship-kit, so a re-sync that drops the step fails here.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent / "templates"

STEP = "Create the tag if it is missing"

pytestmark = pytest.mark.skipif(shutil.which("bash") is None or shutil.which("git") is None,
                                reason="needs bash and git")


def _step_script() -> str:
    doc = yaml.safe_load((ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8"))
    for step in doc["jobs"]["tag"]["steps"]:
        if step.get("name") == STEP:
            return step["run"]
    raise AssertionError(f"release.yml has no step named {STEP!r}")


def _git(cwd: Path, *args: str) -> str:
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True,
                          capture_output=True, text=True).stdout.strip()


def _commit(clone: Path, name: str, text: str) -> str:
    (clone / name).write_text(text, encoding="utf-8")
    _git(clone, "add", name)
    _git(clone, "commit", "-qm", name)
    _git(clone, "push", "-q", "origin", "HEAD:main")
    return _git(clone, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> tuple[Path, Path]:
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    clone = tmp_path / "clone"
    _git(tmp_path, "clone", "-q", str(origin), str(clone))
    _git(clone, "checkout", "-q", "-b", "main")
    return origin, clone


def _run(clone: Path, tmp_path: Path, tag: str = "") -> tuple[int, str, dict]:
    out = tmp_path / "github_output"
    out.write_text("", encoding="utf-8")
    script = tmp_path / "step.sh"
    script.write_text(_step_script(), encoding="utf-8", newline="\n")
    env = {**os.environ, "INPUT_TAG": tag, "GITHUB_OUTPUT": str(out)}
    proc = subprocess.run(["bash", str(script)], cwd=clone, env=env, capture_output=True, text=True, timeout=60)
    outputs = dict(line.split("=", 1) for line in out.read_text().splitlines() if "=" in line)
    return proc.returncode, proc.stdout + proc.stderr, outputs


def test_the_release_merge_is_tagged_and_pushed(repo, tmp_path: Path) -> None:
    origin, clone = repo
    release = _commit(clone, "VERSION", "2.1.0\n")
    code, out, outputs = _run(clone, tmp_path)
    assert code == 0, out
    assert outputs == {"tag": "v2.1.0", "version": "2.1.0"}
    assert _git(origin, "rev-list", "-n", "1", "v2.1.0") == release
    assert _git(origin, "cat-file", "-t", "v2.1.0") == "tag"   # annotated


def test_a_later_commit_does_not_move_the_tag(repo, tmp_path: Path) -> None:
    # A dispatch after more merges must still tag the release merge, not main's head.
    origin, clone = repo
    release = _commit(clone, "VERSION", "2.1.0\n")
    _commit(clone, "README.md", "later\n")
    code, out, _ = _run(clone, tmp_path, tag="v2.1.0")
    assert code == 0, out
    assert _git(origin, "rev-list", "-n", "1", "v2.1.0") == release


def test_an_existing_tag_is_left_as_it_is(repo, tmp_path: Path) -> None:
    origin, clone = repo
    first = _commit(clone, "VERSION", "2.1.0\n")
    assert _run(clone, tmp_path)[0] == 0
    _commit(clone, "README.md", "later\n")
    code, out, outputs = _run(clone, tmp_path)
    assert code == 0, out
    assert "exists" in out and outputs["tag"] == "v2.1.0"
    assert _git(origin, "rev-list", "-n", "1", "v2.1.0") == first


def test_a_tag_for_another_version_is_refused(repo, tmp_path: Path) -> None:
    origin, clone = repo
    _commit(clone, "VERSION", "2.1.0\n")
    code, out, _ = _run(clone, tmp_path, tag="v9.9.9")
    assert code == 1
    assert "VERSION on main says 2.1.0" in out
    assert _git(origin, "tag", "-l") == ""
