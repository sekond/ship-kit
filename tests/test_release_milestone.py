"""The milestone job must file and close issues on repos that integrate on a non-default branch (#11).

GitHub fills closingIssuesReferences, and closes the issue, only for PRs into the default
branch. StockScore merges into develop, so v1.17.16 and v1.17.17 got empty milestones and
their issues stayed open. This runs the rendered step against stubbed `gh` and `git`.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
import yaml

from rendered import PROMOTING, ROOT, render
from test_release_deploy_check import BASH

STEP = "File the closed issues under the milestone"

STUBS = {
    "git": """#!/bin/bash
case "$1" in
  describe) echo v0.9.0 ;;
  log) printf '%s\\n' "[#7] Fix the thing (#40)" "[#8] Another (#41)" "Merge develop" ;;
esac
""",
    "gh": """#!/bin/bash
echo "$*" >> "$DRY/calls"
case "$*" in
  "api repos/o/r/milestones?state=all&per_page=100 --jq"*) echo 5 ;;
  "api repos/o/r/pulls/40 --jq"*) printf 'Does a thing.\\r\\n\\nCloses #7, fixes #9\\nSee #12, not `closes #13`\\n```\\nCloses #14\\n```\\n' ;;
  "api repos/o/r/pulls/41 --jq"*) printf 'Resolves: #8\\n' ;;
  "pr view 40"*) echo 7 ;;
esac
""",
}


def _script(root: Path) -> str:
    job = yaml.safe_load((root / ".github" / "workflows" / "release.yml").read_text())["jobs"]["milestone"]
    return next(s["run"] for s in job["steps"] if s.get("name") == STEP)


def _run(tmp_path: Path, root: Path) -> list[str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in STUBS.items():
        (bin_dir / name).write_text(body, newline="\n")
        (bin_dir / name).chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "DRY": str(tmp_path),
           "TAG": "v1.0.0", "GITHUB_REPOSITORY": "o/r"}
    subprocess.run([BASH, "-c", _script(root)], env=env, check=True, capture_output=True, text=True)
    return (tmp_path / "calls").read_text().splitlines()


@pytest.mark.skipif(BASH is None, reason="needs bash")
def test_integration_branch_reads_the_body_and_closes(tmp_path: Path) -> None:
    calls = _run(tmp_path, render(PROMOTING))
    patched = sorted(c for c in calls if c.startswith("api -X PATCH repos/o/r/issues/"))
    assert [c.split()[3].rsplit("/", 1)[1] for c in patched] == ["7", "8", "9"]
    assert all("milestone=5" in c and "state=closed" in c and "state_reason=completed" in c for c in patched)
    assert not any(c.startswith("pr view") for c in calls)


@pytest.mark.skipif(BASH is None, reason="needs bash")
def test_default_branch_keeps_closing_references(tmp_path: Path) -> None:
    calls = _run(tmp_path, ROOT)
    patched = [c for c in calls if c.startswith("api -X PATCH repos/o/r/issues/")]
    assert patched == ["api -X PATCH repos/o/r/issues/7 -F milestone=5"]
