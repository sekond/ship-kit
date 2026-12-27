#!/usr/bin/env python3
"""Check release settings before tagging, then verify every configured deployment."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import time
from urllib.parse import urlsplit


def validate(config, has_sa=None):
    """The one set of rules for release settings: the release workflow reads the secret's presence from HAS_SA,
    /ship's candidate step and bin/kit-status pass what they know (#397)."""
    if has_sa is None:
        has_sa = os.environ.get("HAS_SA", "").lower() == "true"
    workflows = config["deploy_workflow"]
    project = config["firebase_project"]
    paths = config["deploy_paths"]
    marker = config["live_version_url"]
    on_merge = config.get("release_on_merge")
    if config["publication_only"]:
        if workflows or project or config["has_smoke"] or marker or paths or on_merge:
            raise ValueError("publication_only conflicts with deployment, smoke or release_on_merge settings")
        return
    if on_merge:
        # The release workflow deploys each merge itself and, when a check fails, the previous tag again (#403).
        if workflows or not project.strip():
            raise ValueError("release_on_merge needs firebase_project and no deploy_workflow: only a deployment the "
                             "release workflow makes itself can be made again for the previous release")
        if not config.get("version_file"):
            raise ValueError("release_on_merge needs version_file: the workflow writes each release's version there "
                             "at deployment, and live_version_url serves it")
        if not config.get("releases_from_main"):
            raise ValueError("release_on_merge needs main as the integration branch")
    if not (workflows or project or config["has_smoke"]):
        raise ValueError("configure a deployment or external smoke_command, or set publication_only: true")
    if workflows and project:
        raise ValueError("choose either deploy_workflow or firebase_project")
    if project and (not project.strip() or not has_sa):
        raise ValueError("Firebase needs a project and FIREBASE_SERVICE_ACCOUNT")
    url = urlsplit(marker)
    if (url.scheme != "https" or not url.hostname or url.username is not None
            or url.fragment or any(c.isspace() for c in marker)):
        raise ValueError("production requires an absolute HTTPS live_version_url")
    if any(not re.fullmatch(r"[\w.-]+\.ya?ml", name) for name in workflows):
        raise ValueError("deploy_workflow entries must be workflow filenames")
    if not isinstance(paths, dict) or set(paths) - set(workflows):
        raise ValueError("deploy_paths must map configured workflow filenames to input lists")
    for inputs in paths.values():
        if not isinstance(inputs, list) or not inputs:
            raise ValueError("deploy_paths entries need nonempty lists of files or directories")
        for path in inputs:
            if (not isinstance(path, str) or not path.strip() or re.search(r"[:*?\\\[\]]", path)
                    or set(path.split("/")) & {"", ".", ".."}):
                raise ValueError("deploy_paths must contain literal repository-relative paths")


def gh(endpoint):
    return json.loads(subprocess.check_output(["gh", "api", endpoint], timeout=60))


def equivalent(previous, release, workflow, paths):
    if previous == release:
        return True
    if not paths:
        return False
    if not re.fullmatch("[0-9a-f]{40}", previous):
        raise ValueError("invalid deployment commit")
    subprocess.run(["git", "merge-base", "--is-ancestor", previous, release], check=True)

    # Compare complete tree entries, including mode and object ID. A typo or a missing
    # file must never count as two identical empty diffs.
    def entry(commit, path):
        return subprocess.check_output(["git", "--literal-pathspecs", "ls-tree", "-z", commit, "--", path])

    for path in [*paths, f".github/workflows/{workflow}"]:
        current = entry(release, path)
        if not current:
            raise ValueError(f"{workflow}: missing deploy input {path}")
        if current != entry(previous, path):
            return False
    return True


def confirm(workflow, release, paths):
    endpoint = f"repos/{os.environ['GITHUB_REPOSITORY']}/actions/workflows/{workflow}"
    mismatch = None
    for attempt in range(21):
        if attempt:
            time.sleep(30)
        state = gh(endpoint)["state"]
        if state != "active":
            raise ValueError(f"{workflow} is {state}")
        runs = gh(f"{endpoint}/runs?branch=main&per_page=20")["workflow_runs"]
        for run in runs:
            result = run["conclusion"]
            # The workflow_run companion to a push can be an intentional no-op (#647).
            if run["event"] == "workflow_run" and result == "skipped":
                continue
            if run["status"] != "completed":
                break
            if result != "success":
                raise ValueError(f"{workflow} at {run['head_sha']} ended {result}")
            if run["event"] != "push":
                raise ValueError(f"{workflow}: cannot confirm a deployment from {run['event']}")
            previous = run["head_sha"]
            if previous != mismatch and equivalent(previous, release, workflow, paths):
                print(f"{workflow}: confirmed {run['head_sha']} for {release}")
                return
            # A matching push may still be starting. Never search behind a newer run.
            mismatch = previous
            break
    raise ValueError(f"{workflow}: no confirmed deployment for {release} after 10 minutes")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["validate", "confirm"])
    parser.add_argument("sha", nargs="?")
    args = parser.parse_args(argv)
    try:
        config = json.loads(os.environ["RELEASE_CONFIG"])
        validate(config)
        if args.action == "confirm":
            if subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip() != args.sha:
                raise ValueError("checkout does not match the verified release SHA")
            for workflow in config["deploy_workflow"]:
                confirm(workflow, args.sha, config["deploy_paths"].get(workflow))
        return 0
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as exc:
        print(f"::error::Release verification failed: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
