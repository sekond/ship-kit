#!/usr/bin/env python3
"""Release on merge (#403): a merge to main is deployed, checked live, and only then tagged.

For a repository with `release_on_merge: true` in .ship-kit.yml. release.yml runs both commands:

    route   the path this event takes: `candidate` only for the release PR of /ship while it is the release
            that should be live (VERSION above every tag, or this very commit holding the newest tag, and no
            tagged commit containing it), handled as before; `merge` for everything else, also a revert of
            such a release
    run     the on-merge release of $GITHUB_SHA
    guard   in the candidate's jobs, before the tag is made and again before the deployment: refuse when a
            newer version tag exists than this release, or when a later release already contains its commit

A run depends only on its own commit and on the version tags it finds when it starts, so it gives the
same answer whether GitHub ran it first, late, twice or in place of a run it cancelled:

  - the version is the newest version tag plus one patch step, never the VERSION file, which stays at
    the last candidate release;
  - the tag is made last, after the live check and the smoke command passed, so a failed run uses no
    number and the next merge takes the same one;
  - a commit that is already tagged, or that a newer tag already contains, is done: nothing to do;
  - a VERSION ahead of the newest tag is a candidate release that did not finish: refused.

The deployment is one routine for both directions: write the version into the tree, deploy, read the
live version. When the new tree fails, the previous tag is deployed again by the same routine with its
own version, and the run ends red either way.
"""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

VERSION = re.compile(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)")
WAIT, TRIES = 30, 4                # seconds before each read of the live version, and how many reads
DEPLOY_TIMEOUT, SMOKE_TIMEOUT = 1200, 900
# Kept out of the environment of the repository's own smoke command, which checks the public site. Not out of
# its reach: the credentials file and the checkout's token are on the runner while the step runs.
WITHHELD = ("SERVICE_ACCOUNT", "GOOGLE_APPLICATION_CREDENTIALS", "GH_TOKEN", "GITHUB_TOKEN")
BOT = ("-c", "user.name=github-actions[bot]", "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com")


class Done(Exception):
    """Nothing to release, and that is in order. `tag`: this commit's own, when a merge released it (a /ship
    release has the version VERSION names, and its notes come from the notes file, in its own jobs)."""

    def __init__(self, why, tag=""):
        super().__init__(why)
        self.tag = tag


class Taken(ValueError):
    """The version's tag sits on another commit: a run released that version while this one deployed."""


def helper(name):
    """A sibling script, loaded without leaving scripts/__pycache__ in the tree that is deployed."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    written, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        return __import__(name)
    finally:
        sys.dont_write_bytecode = written


def git(*args, check=True):
    out = subprocess.run(["git", *args], check=check, capture_output=True, text=True, timeout=300)
    return out.stdout.strip() if check else out


def ancestor(older, newer) -> bool:
    return git("merge-base", "--is-ancestor", older, newer, check=False).returncode == 0


def name(version) -> str:
    return "v" + ".".join(map(str, version))


def remote_tags() -> dict:
    """The version tags on origin as {(x, y, z): commit}, read without fetching (the route job's checkout is shallow)."""
    found = {}
    for line in git("ls-remote", "--tags", "origin", "v[0-9]*").splitlines():      # a tag, then its commit as ^{}
        commit, ref = line.split()
        version = VERSION.fullmatch(ref.removeprefix("refs/tags/v").removesuffix("^{}"))
        if version and version.groups() != ("0", "0", "0"):
            found[tuple(map(int, version.groups()))] = commit
    return found


def released_since(sha, found):
    """The newest version whose tag sits on another commit that already contains `sha`, or None (#431). Such a
    release went out after this commit, whatever the numbers say: a /ship release whose tag was never made
    and whose revert was then released on merge has a VERSION above every tag. The history is fetched
    for it where the checkout is shallow: the route job's is, and a runner that keeps its workspace can hold
    the cut of an earlier job above `sha`, which hides that a later tag contains it."""
    others = {version: commit for version, commit in found.items() if commit != sha}
    if not others:
        return None
    shallow = git("rev-parse", "--is-shallow-repository") == "true"
    git("fetch", "-q", "--tags", *(["--unshallow"] if shallow else []), "origin")
    return max((version for version, commit in others.items() if ancestor(sha, commit)), default=None)


def route(sha, event) -> str:
    """`candidate` or `merge`. The candidate's jobs deploy the commit that set VERSION, so they run only while
    that commit is the release that should be live: its version is above every tag (the release PR of /ship
    just merged) or it holds the newest tag itself (a retry), and no tagged commit contains it. Everything
    else is released as main is: a plain merge, a revert of a /ship release (VERSION goes down, and the revert
    has to go live), a run by hand after merges. `run` then does nothing for a commit a tag already contains."""
    if event == "push":
        parents = git("rev-list", "--parents", "-n", "1", sha).split()[1:]
        if parents and not git("diff", "--quiet", parents[0], sha, "--", "VERSION", check=False).returncode:
            return "merge"
    written, found = VERSION.fullmatch(git("show", f"{sha}:VERSION")), remote_tags()
    current, newest = written and tuple(map(int, written.groups())), max(found, default=None)
    if not current or not newest or current > newest or (current == newest and found[newest] == sha):
        return "merge" if released_since(sha, found) else "candidate"
    return "merge"


def guard(sha) -> None:
    """The candidate's jobs ask twice (#403, #431): the tag job before it makes the tag, the deploy job before
    it deploys. "Re-run failed jobs" on an old /ship run keeps that run's route, and would tag its commit as
    the newest release and put it over what merges released since."""
    written = VERSION.fullmatch(git("show", f"{sha}:VERSION"))
    if not written:
        raise ValueError(f"VERSION of {sha[:12]} does not hold X.Y.Z, so this release cannot be told from a newer "
                         "one. This job made no tag and deployed nothing")
    current, found = tuple(map(int, written.groups())), remote_tags()
    newer = [version for version in found if version > current]
    after = None if newer else released_since(sha, found)
    if newer or after:
        why = (f"{name(max(newer))} is newer than this release ({name(current)})" if newer else
               f"{name(after)} was released after this commit and contains it")
        stuck = ("" if newer else f" When that run stops here as well, VERSION on main is still this unfinished "
                 f"release and {name(after)} was tagged by hand on a later commit: delete that tag, then start "
                 "the workflow again")
        raise ValueError(f"{why}: releasing it again would put an older commit over what is live. This job made "
                         "no tag and deployed nothing. To release main as it is now, start the Release workflow "
                         f"by hand.{stuck}")


def tags() -> dict:
    """The version tags as {(x, y, z): commit}. v0.0.0 is the placeholder, no release."""
    found = {}
    listing = git("for-each-ref", "--format=%(refname:strip=2) %(objectname) %(*objectname)", "refs/tags")
    for line in listing.splitlines():
        tag, *ids = line.split()
        version = VERSION.fullmatch(tag[1:]) if tag.startswith("v") else None
        if version and tag != "v0.0.0":
            found[tuple(map(int, version.groups()))] = ids[-1]
    return found


def plan(sha):
    """(the version to release, the previous version, the previous release's commit) for `sha`.
    Done when there is nothing to release, ValueError when this commit must not be released."""
    git("fetch", "-q", "--tags", "origin", "+refs/heads/main:refs/remotes/origin/main")
    if not ancestor(sha, "refs/remotes/origin/main"):
        raise ValueError("this commit is not on main")
    written = VERSION.fullmatch(git("show", f"{sha}:VERSION"))
    if not written:
        raise ValueError("VERSION does not hold X.Y.Z")
    current, found = tuple(map(int, written.groups())), tags()
    if not found:
        if current == (0, 0, 0):
            raise Done("no release yet. The first release is made with /ship")
        raise ValueError(f"VERSION says {name(current)[1:]} and no version tag exists: that release did not finish. "
                         "Run the Release workflow by hand for it, then run this one again")
    for version, commit in found.items():
        if commit == sha:                         # its notes are completed only for a release made on merge:
            raise Done(f"this commit is released as {name(version)}", name(version) if version != current else "")
    newest = max(found)
    if not ancestor(found[newest], sha):
        if ancestor(sha, found[newest]):
            raise Done(f"{name(newest)} is newer and contains this commit")
        raise ValueError(f"{name(newest)} is not in this commit's history")
    if current > newest:
        raise ValueError(f"VERSION says {name(current)[1:]} and the newest tag is {name(newest)}: that release did "
                         "not finish. Run the Release workflow by hand for it, then run this one again")
    return (*newest[:2], newest[2] + 1), newest, found[newest]


def stamp(version: str) -> None:
    """The version in the working tree, as /ship commits it for a candidate release. Not committed here.
    `version_file` is where the deployed site says its version; the key is refused without it."""
    Path("VERSION").write_text(version + "\n", encoding="utf-8")
    target = Path(json.loads(os.environ["RELEASE_CONFIG"])["version_file"])
    if target.suffix == ".json":
        data = json.loads(target.read_text(encoding="utf-8"))
        data["version"] = version
        target.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    else:
        target.write_text(version + "\n", encoding="utf-8")


def shell(command, timeout, without=(), **extra) -> int:
    """The command's exit code, 124 after `timeout`. It runs in a process group of its own and the whole
    group is ended with it: a deployment that hangs must not finish after the previous release is back."""
    env = {k: v for k, v in os.environ.items() if k not in without} | extra
    proc = subprocess.Popen(["bash", "-c", command], env=env, start_new_session=True)
    try:
        return proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124
    finally:
        try:
            os.killpg(proc.pid, signal.SIGKILL)       # also what the command left running in the background
        except ProcessLookupError:
            pass
        proc.wait()


def deploy(commit, version: str, smoke: bool, live) -> str:
    """Make `commit` live as `version`. Returns why it is not, or "". The one routine for a release and for
    putting the previous one back: its tree with this version written in, the deploy command, the live version."""
    try:
        git("checkout", "-q", "--force", "--detach", commit)
        stamp(version)
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:   # no place for the version
        return f"version {version} could not be written into the tree of {commit[:12]} ({exc})"
    code = shell(os.environ["DEPLOY_COMMAND"], DEPLOY_TIMEOUT, without=("GH_TOKEN", "GITHUB_TOKEN"), VERSION=version)
    if code:
        return f"the deploy command ended with exit {code}"
    for _ in range(TRIES):
        time.sleep(WAIT)
        if live.main(["--live-version-url", os.environ["LIVE_VERSION_URL"], "--expect-version", version]) == 0:
            break
    else:
        return f"the site does not serve version {version} at {os.environ['LIVE_VERSION_URL']}"
    command = os.environ.get("SMOKE_COMMAND", "").strip()
    if smoke and command:
        code = shell(command, SMOKE_TIMEOUT, without=WITHHELD, VERSION=version)
        if code:
            return f"the smoke command ended with exit {code}"
    return ""


def gh(*args, check=True):
    out = subprocess.run(["gh", *args], check=check, capture_output=True, text=True, timeout=180)
    return out.stdout if check else out.returncode == 0


def notes(repo, sha) -> str:
    """The merged pull requests since the previous release, by title. Read before anything is deployed:
    a commit that no merged pull request brought to main starts no release (the next merge releases it)."""
    numbers = helper("release_milestone").pull_requests(repo, sha)
    lines = [f"- {json.loads(gh('api', f'repos/{repo}/pulls/{n}'))['title'].strip()} (#{n})" for n in numbers]
    return "Released on merge.\n\n" + "\n".join(lines) + "\n"


def publish(tag, sha, text) -> None:
    git("fetch", "-q", "--tags", "origin")
    there = git("rev-parse", "-q", "--verify", f"refs/tags/{tag}^{{commit}}", check=False).stdout.strip()
    if there and there != sha:
        raise Taken(f"{tag} exists at {there}")
    if not there:
        git(*BOT, "tag", "-a", tag, "-m", tag, sha)
        git("push", "-q", "--no-follow-tags", "origin", f"refs/tags/{tag}")
    path = Path(os.environ.get("RUNNER_TEMP") or ".") / f"notes-{tag}.md"
    path.write_text(text, encoding="utf-8")
    exists = gh("release", "view", tag, check=False)
    gh("release", *(("edit", tag) if exists else ("create", tag, "--verify-tag")), "--title", tag, "--notes-file", str(path))


def said(exc) -> str:
    """The error with what the failed command wrote, which a command that ran out of time gives as bytes."""
    detail = getattr(exc, "stderr", "") or ""
    detail = (detail.decode("utf-8", "replace") if isinstance(detail, bytes) else str(detail)).strip()
    return f"{exc}{': ' + detail if detail else ''}"


def run() -> int:
    config = json.loads(os.environ["RELEASE_CONFIG"])
    helper("release_deploy").validate(config)
    if not config.get("release_on_merge"):
        raise ValueError("this repository does not release on merge")
    sha, repo, live = os.environ["GITHUB_SHA"], os.environ["GITHUB_REPOSITORY"], helper("smoke_check")
    if git("rev-parse", "HEAD") != sha or git("status", "--porcelain", "--untracked-files=no"):
        raise ValueError("the checkout is not the event's clean commit")
    try:
        version, previous, before = plan(sha)
    except Done as why:
        if why.tag and not gh("release", "view", why.tag, check=False):
            publish(why.tag, sha, notes(repo, sha))        # tagged by a run that ended before its notes
            print(f"::notice::{why.tag} was tagged without its notes: published now.")
        print(f"::notice::Release on merge: nothing to do, {why}.")
        return 0
    tag, text = name(version), notes(repo, sha)
    failed = deploy(sha, tag[1:], True, live)
    if failed:
        print(f"::error::{tag} is not released: {failed}.")
        back = deploy(before, name(previous)[1:], False, live)
        git("checkout", "-q", "--force", "--detach", sha)
        if back:
            print(f"::error::{name(previous)} could not be put back: {back}. What production serves is unknown: "
                  "look at the site before the next merge.")
        else:
            print(f"::error::{name(previous)} is live again. Nothing was tagged, so the next merge takes {tag} again.")
        return 1
    git("checkout", "-q", "--force", "--detach", sha)
    try:
        publish(tag, sha, text)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        again = ("it finds that tag, and releases this tree as the next version unless the tagged commit already "
                 "contains it" if isinstance(exc, Taken) else
                 "without the tag it deploys the same tree as the same version and tags it, with the tag it only "
                 "writes the notes")
        print(f"::error::{tag} is live, but its tag or its notes could not be written ({said(exc)}). "
              f"Run this run again: {again}.")
        return 1
    print(f"::notice::{tag} is live and tagged at {sha}.")
    return 0


def main(argv) -> int:
    try:
        if argv[1:] == ["route"]:
            path = route(os.environ["GITHUB_SHA"], os.environ["GITHUB_EVENT_NAME"])
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
                out.write(f"path={path}\n")
            print(f"path: {path}")
            return 0
        if argv[1:] == ["run"]:
            return run()
        if argv[1:2] == ["guard"] and len(argv) == 3:
            guard(argv[2])
            return 0
        raise ValueError("usage: release_merge.py route | run | guard <sha>")
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as exc:
        print(f"::error::Release on merge failed: {said(exc)}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
