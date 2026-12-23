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

from rendered import ROOT  # noqa: E402

STEP = "Create the tag if it is missing"

pytestmark = pytest.mark.skipif(shutil.which("bash") is None or shutil.which("git") is None,
                                reason="needs bash and git")


def _step_script(root: Path = ROOT) -> str:
    doc = yaml.safe_load((root / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8"))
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


def _run(clone: Path, tmp_path: Path, tag: str = "", root: Path = ROOT, *,
         event: str = "workflow_dispatch", sha: str | None = None) -> tuple[int, str, dict]:
    out = tmp_path / "github_output"
    out.write_text("", encoding="utf-8")
    script = tmp_path / "step.sh"
    script.write_text(_step_script(root), encoding="utf-8", newline="\n")
    (clone / "scripts").mkdir(exist_ok=True)
    shutil.copy(root / "scripts/release_deploy.py", clone / "scripts")
    steps = yaml.safe_load((root / ".github/workflows/release.yml").read_text())["jobs"]["tag"]["steps"]
    config = next(step for step in steps if step.get("id") == "t")["env"]["RELEASE_CONFIG"]
    env = {**os.environ, "INPUT_TAG": tag, "GITHUB_OUTPUT": str(out), "GITHUB_EVENT_NAME": event,
           "RELEASE_CONFIG": config, "HAS_SA": "false",
           "GITHUB_SHA": sha or _git(clone, "rev-parse", "HEAD"), "GITHUB_REF": "refs/heads/main"}
    proc = subprocess.run(["bash", str(script)], cwd=clone, env=env, capture_output=True, text=True, timeout=60)
    outputs = dict(line.split("=", 1) for line in out.read_text().splitlines() if "=" in line)
    return proc.returncode, proc.stdout + proc.stderr, outputs


def test_the_release_merge_is_tagged_and_pushed(repo, tmp_path: Path) -> None:
    origin, clone = repo
    release = _commit(clone, "VERSION", "2.1.0\n")
    code, out, outputs = _run(clone, tmp_path)
    assert code == 0, out
    assert outputs == {"tag": "v2.1.0", "version": "2.1.0", "sha": release}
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


def _refuse(origin: Path, sha: str) -> None:
    """Make the bare origin answer like GitHub does when GITHUB_TOKEN tags `sha` (#754)."""
    hook = origin / "hooks" / "pre-receive"
    hook.write_text(
        "#!/bin/bash\n"
        "while read old new ref; do\n"
        f'  if [ "$(git rev-parse "$new^{{commit}}")" = "{sha}" ]; then\n'
        "    echo 'refusing to allow a GitHub App to create or update workflow "
        "`.github/workflows/release.yml` without `workflows` permission' >&2; exit 1\n"
        "  fi\n"
        "done\n", encoding="utf-8", newline="\n")
    hook.chmod(0o755)


def test_a_refused_release_merge_never_falls_forward(repo, tmp_path: Path) -> None:
    # v2.1.0: a workflow changed after the release merge, so GitHub refused that commit.
    origin, clone = repo
    release = _commit(clone, "VERSION", "2.1.0\n")
    _commit(clone, "release.yml", "changed\n")
    _refuse(origin, release)
    code, out, _ = _run(clone, tmp_path, tag="v2.1.0")
    assert code != 0 and "workflows" in out
    assert _git(origin, "tag", "-l") == ""


def test_a_queued_push_uses_its_own_version_and_commit(repo, tmp_path):
    origin, clone = repo
    first = _commit(clone, "VERSION", "1.2.3\n")
    second = _commit(clone, "VERSION", "1.2.4\n")
    _git(clone, "checkout", "--detach", first)
    code, out, outputs = _run(clone, tmp_path, event="push", sha=first)
    assert code == 0 and outputs["sha"] == first, out
    assert _git(origin, "rev-list", "-n", "1", "v1.2.3") == first
    _git(clone, "checkout", "--detach", second)
    assert _run(clone, tmp_path, event="push", sha=first)[0] != 0
    assert _run(clone, tmp_path, event="push", sha=second)[2]["sha"] == second


def test_existing_tag_on_wrong_commit_blocks_publication(repo, tmp_path):
    origin, clone = repo
    _commit(clone, "VERSION", "1.0.0\n")
    other = _commit(clone, "README", "not the release")
    _git(clone, "push", "origin", "HEAD:refs/tags/v1.0.0")
    assert _run(clone, tmp_path)[0] != 0
    assert _git(origin, "rev-parse", "v1.0.0") == other


def test_placeholder_and_malformed_versions_never_create_tags(repo, tmp_path):
    origin, clone = repo
    _commit(clone, "VERSION", "0.0.0\n")
    code, out, outputs = _run(clone, tmp_path, event="push")
    assert code == 0 and outputs == {"placeholder": "true"}, out
    _commit(clone, "VERSION", "1.0.0\nextra=value\n")
    assert _run(clone, tmp_path)[0] != 0
    assert _git(origin, "tag", "-l") == ""


def test_jobs_use_the_verified_commit_and_skip_placeholders():
    jobs = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())["jobs"]
    assert jobs["publish"]["if"] == "needs.tag.outputs.placeholder != 'true'"
    assert jobs["tag"]["outputs"]["sha"] == "${{ steps.t.outputs.sha }}"
    for name in ("tag", "publish", "deploy", "smoke", "milestone"):
        checkout = next(s for s in jobs[name]["steps"] if s.get("uses", "").startswith("actions/checkout@"))
        assert checkout["with"]["ref"] == ("${{ github.sha }}" if name == "tag" else "${{ needs.tag.outputs.sha }}")


def test_any_other_refusal_fails(repo, tmp_path: Path) -> None:
    origin, clone = repo
    release = _commit(clone, "VERSION", "2.1.0\n")
    hook = origin / "hooks" / "pre-receive"
    hook.write_text("#!/bin/bash\necho 'protected ref' >&2\nexit 1\n", encoding="utf-8", newline="\n")
    hook.chmod(0o755)
    code, out, _ = _run(clone, tmp_path)
    assert code == 1 and "protected ref" in out
    assert _git(origin, "tag", "-l") == ""
