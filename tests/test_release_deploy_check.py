"""Run the rendered checker over local Git trees and simulated GitHub responses."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from rendered import ROOT, render

WORKFLOW = "deploy-firebase.yml"


def _bash() -> str | None:
    # On Windows, System32\\bash.exe is the WSL launcher, which cannot see these paths.
    if sys.platform == "win32":
        git = shutil.which("git")
        # git.exe sits in Git\cmd or Git\mingw64\bin; Git Bash is Git\bin\bash.exe.
        for root in Path(git).resolve().parents if git else ():
            if (root / "bin" / "bash.exe").exists() and (root / "usr" / "bin").is_dir():
                return str(root / "bin" / "bash.exe")
        return None
    return shutil.which("bash")


BASH = _bash()


def _jobs(root):
    return yaml.safe_load((root / ".github/workflows/release.yml").read_text(encoding="utf-8"))["jobs"]


def _load(root, script):
    spec = importlib.util.spec_from_file_location(script, root / f"scripts/{script}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(tmp_path, *run_lists, root=ROOT, states=None, changed="frontend/app.js", error=None):
    """The release normally changes only the frontend. The latest response repeats on polling."""
    check = _load(root, "release_deploy")
    job = _jobs(root)["deploy"]
    env = {**job["env"], "GITHUB_REPOSITORY": "a/b", "HAS_SA": "false"}
    workflows = json.loads(env["RELEASE_CONFIG"])["deploy_workflow"]
    assert 'python3 scripts/release_deploy.py confirm "$RELEASE_SHA"' in [s.get("run") for s in job["steps"]]
    assert env["RELEASE_SHA"] == "${{ needs.tag.outputs.sha }}"
    assert job["steps"][0]["with"]["ref"] == env["RELEASE_SHA"]

    def git(*args):
        return subprocess.check_output(["git", "-c", "user.name=test", "-c", "user.email=t@example.org",
                                        *args], cwd=tmp_path, text=True).strip()

    git("init", "-q", "-b", "main")
    for path in ["backend/index.py", "frontend/app.js", "shared.lock",
                 *(f".github/workflows/{name}" for name in workflows)]:
        file = tmp_path / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("before\n")
    git("add", ".")
    git("commit", "-qm", "deployed")
    old = git("rev-parse", "HEAD")
    (tmp_path / changed).write_text("after\n")
    git("commit", "-qam", "release")
    sha = git("rev-parse", "HEAD")
    shas = {"old": old, "tagsha": sha, "missing": "f" * 40}
    responses = iter(run_lists)

    def fake_gh(endpoint):
        if error and ("/runs?" in endpoint) == (error == "runs"):
            raise subprocess.CalledProcessError(1, ["gh", "api", endpoint])
        workflow, _, query = endpoint.removeprefix("repos/a/b/actions/workflows/").partition("/runs?")
        assert workflow in workflows, endpoint
        if not query:
            return {"state": (states or {}).get(workflow, "active")}
        assert "branch=main" in query
        rows = next(responses, run_lists[-1])
        return {"workflow_runs": [{"head_sha": shas[name], "conclusion": None if result == "pending" else result,
                                   "status": "in_progress" if result == "pending" else "completed",
                                   "event": event[0] if event else "push"}
                                  for name, result, *event in rows]}

    output = io.StringIO()
    with contextlib.chdir(tmp_path), pytest.MonkeyPatch.context() as mp, patch.object(check, "gh", fake_gh), \
            patch.object(check.time, "sleep") as sleep, contextlib.redirect_stdout(output):
        for key, value in env.items():
            mp.setenv(key, value)
        code = check.main(["confirm", sha])
    return code, sleep.call_count, output.getvalue()


def test_skipped_workflow_run_does_not_hide_successful_push(tmp_path):
    code, sleeps, out = _run(tmp_path, [("tagsha", "skipped", "workflow_run"), ("tagsha", "success")])
    assert (code, sleeps) == (0, 0), out


@pytest.mark.parametrize("conclusion", ["cancelled", "skipped", "failure", "timed_out", "startup_failure", "neutral", "stale"])
def test_newer_unsuccessful_run_blocks_older_success_even_with_equal_inputs(tmp_path, conclusion):
    root = render({"deploy_paths": {WORKFLOW: ["backend"]}})
    code, sleeps, out = _run(tmp_path, [("tagsha", conclusion), ("old", "success")], root=root)
    assert (code, sleeps) == (1, 0), out
    assert f"ended {conclusion}" in out


def test_pending_release_waits_for_exact_success(tmp_path):
    code, sleeps, out = _run(tmp_path, [("tagsha", "pending"), ("old", "success")], [("tagsha", "success")])
    assert (code, sleeps) == (0, 1), out


def test_cancelled_release_does_not_confirm_changed_frontend(tmp_path):
    root = render({"deploy_paths": {WORKFLOW: ["frontend"]}})
    code, sleeps, out = _run(tmp_path, [("tagsha", "cancelled"), ("old", "success")], root=root)
    assert (code, sleeps) == (1, 0) and "cancelled" in out


@pytest.mark.parametrize("runs", [[], [("tagsha", "skipped", "workflow_run")], [("old", "success")]])
def test_missing_exact_deployment_times_out_without_paths(tmp_path, runs):
    code, sleeps, out = _run(tmp_path, runs)
    assert code == 1 and sleeps > 0, out


@pytest.mark.parametrize("changed", ["backend/index.py", "shared.lock", f".github/workflows/{WORKFLOW}"])
def test_ancestor_must_match_every_deploy_input(tmp_path, changed):
    root = render({"deploy_paths": {WORKFLOW: ["backend", "shared.lock"]}})
    code, _, out = _run(tmp_path, [("old", "success")], root=root, changed=changed)
    assert code == 1, out


@pytest.mark.parametrize("paths", [["missing"], ["backend/**"], [":!frontend"], ["../other"]])
def test_unprovable_path_equivalence_fails(tmp_path, paths):
    root = render({"deploy_paths": {WORKFLOW: paths}})
    code, _, out = _run(tmp_path, [("old", "success")], root=root)
    assert code == 1, out


def test_unknown_commit_is_not_proof(tmp_path):
    root = render({"deploy_paths": {WORKFLOW: ["backend"]}})
    code, _, out = _run(tmp_path, [("missing", "success"), ("old", "success")], root=root)
    assert code == 1, out


@pytest.mark.parametrize("error", ["state", "runs"])
def test_gh_errors_fail_immediately(tmp_path, error):
    code, sleeps, out = _run(tmp_path, [("tagsha", "success")], error=error)
    assert (code, sleeps) == (1, 0), out


def test_a_disabled_deploy_workflow_fails_at_once(tmp_path):
    code, sleeps, out = _run(tmp_path, [("tagsha", "success")], states={WORKFLOW: "disabled_manually"})
    assert (code, sleeps) == (1, 0), out
    assert f"{WORKFLOW} is disabled_manually" in out


URL = "https://example.org/version"


SETTINGS = [                                     # release settings, whether the Firebase secret exists, validate's exit
    ({}, False, 1),
    ({"publication_only": True}, False, 0),
    ({"publication_only": True, "deploy_workflow": WORKFLOW}, False, 1),
    ({"publication_only": True, "smoke_command": "true"}, False, 1),
    ({"publication_only": True, "live_version_url": URL}, False, 1),
    ({"smoke_command": "true"}, False, 1),
    ({"deploy_workflow": WORKFLOW}, False, 1),
    ({"deploy_workflow": WORKFLOW, "live_version_url": "http://example.org/version"}, False, 1),
    ({"deploy_workflow": WORKFLOW, "live_version_url": URL}, False, 0),
    ({"smoke_command": "true", "live_version_url": URL}, False, 0),
    ({"firebase_project": "demo", "live_version_url": URL}, False, 1),
    ({"firebase_project": "demo", "live_version_url": URL}, True, 0),
    ({"firebase_project": "demo"}, True, 1),      # sekond 2.25.0: project and secret, no live_version_url
    ({"firebase_project": "demo", "deploy_workflow": WORKFLOW, "live_version_url": URL}, True, 1),
]


@pytest.mark.parametrize("config,has_sa,expected", SETTINGS)
def test_validate_release_config(config, has_sa, expected):
    root = render({"deploy_workflow": "", "smoke_command": "", "live_version_url": "", **config})
    jobs = _jobs(root)
    env = jobs["deploy"]["env"]
    tag_step = next(step for step in jobs["tag"]["steps"] if step.get("id") == "t")
    assert tag_step["env"]["RELEASE_CONFIG"] == env["RELEASE_CONFIG"]
    assert tag_step["env"]["HAS_SA"] == env["HAS_SA"] == "${{ secrets.FIREBASE_SERVICE_ACCOUNT != '' }}"
    assert tag_step["run"].index("release_deploy.py validate") < tag_step["run"].index("git tag -a")
    command = [sys.executable, "scripts/release_deploy.py", "validate"]
    result = subprocess.run(command, cwd=root, env={**os.environ, **env, "HAS_SA": str(has_sa).lower()},
                            capture_output=True, text=True)
    assert result.returncode == expected, result.stdout + result.stderr
    if config.get("firebase_project") and not has_sa:
        assert "FIREBASE_SERVICE_ACCOUNT" in result.stdout
