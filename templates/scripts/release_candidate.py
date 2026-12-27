#!/usr/bin/env python3
"""Prepare /ship's owner-visible candidate, recheck it at merge, and follow its exact push."""
import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

REPO = "@@REPO@@"
BRANCHES = json.loads(r'''@@PROMOTION_BRANCHES@@''')  # main, then integration and optional staging
PATH = BRANCHES[1:] + ["main"] + BRANCHES[1:2]  # final hop is the back-sync
REQUIRED = json.loads(r'''@@BUILD_JSON@@''').get("required_checks") or []
RELEASE = json.loads(r'''@@RELEASE_CONFIG@@''')    # what release.yml checks after the version commit
SECRET = "FIREBASE_SERVICE_ACCOUNT"    # the secret's name, no value (#424)  # pragma: allowlist secret


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def run(*args):
    return subprocess.check_output(args, text=True, encoding="utf-8").strip()


def gh(*args):
    return run("gh", *args)


def api(path):
    return json.loads(gh("api", f"repos/{REPO}/{path}"))


def probe(path):
    """One read of the repository's API that may fail: (exit code, output, error text)."""
    done = subprocess.run(["gh", "api", f"repos/{REPO}/{path}"], capture_output=True, text=True, encoding="utf-8")
    return done.returncode, done.stdout, done.stderr


def has_secret():
    """True or False when GitHub answers; None when it does not say (a login that cannot read secret names)."""
    code, _, error = probe(f"actions/secrets/{SECRET}")
    if code == 0:
        return True
    if "HTTP 404" not in error:
        return None
    # Not the repository's own: an organization's secret shared with it? A user's repository has none, and
    # GitHub answers that question with 422 there.
    code, out, error = probe("actions/organization-secrets?per_page=100")
    if "HTTP 422" in error:
        return False
    try:
        listed = json.loads(out)
        if code or any(row["name"] == SECRET for row in listed["secrets"]):
            return None if code else True
        return False if listed["total_count"] <= len(listed["secrets"]) else None    # more than this page shows
    except (ValueError, KeyError, TypeError):
        return None


def settings():
    """The release workflow's own rules, before a release branch or a version commit exists (#397)."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    written, sys.dont_write_bytecode = sys.dont_write_bytecode, True    # no scripts/__pycache__: prepare needs
    try:                                                                # a clean checkout right after this
        import release_deploy
    finally:
        sys.dont_write_bytecode = written
    known = True
    if RELEASE["firebase_project"].strip() and not RELEASE["publication_only"]:
        known = has_secret()
        if known is None:
            print(f"Not checked: whether the repository has the secret {SECRET} (GitHub did not say; a login "
                  "may lack the right to read secret names). The release workflow checks it after the merge.",
                  file=sys.stderr)
    try:
        release_deploy.validate(RELEASE, known is not False)
    except ValueError as exc:
        raise ValueError(f"release settings: {exc}. The release workflow would refuse them after the version "
                         "commit: correct .ship-kit.yml, sync, merge that, then start again") from exc


def change_range():
    ref = f"origin/{PATH[0]}"
    tags = run("git", "for-each-ref", "--merged", ref, "--format=%(refname)", "refs/tags/v[0-9]*")
    if not tags:
        return ref
    if RELEASE.get("release_on_merge"):
        # Merges tagged every change since as a patch (#403): a minor or major step describes what came after
        # the last release made here, which is the tag VERSION names.
        last = "refs/tags/v" + run("git", "show", f"{ref}:VERSION")
        if f"{last}\n" in tags + "\n":
            return f"{last}..{ref}"
    last = run("git", "describe", "--tags", "--match", "v[0-9]*", "--abbrev=0", ref)
    return f"refs/tags/{last}..{ref}"


def digest(candidate):
    return hashlib.sha256(json.dumps(candidate, sort_keys=True).encode()).hexdigest()


def pull(number, base, branch):
    pr = api(f"pulls/{number}")
    require(pr["number"] == number and pr["base"]["ref"] == base and pr["head"]["ref"] == branch
            and all(pr[side]["repo"]["full_name"].lower() == REPO.lower() for side in ("base", "head")),
            "unexpected repository, PR or branch")
    return pr


def event():
    """Catch a base race in Actions even if the caller has not yet verified the merge."""
    version = run("git", "show", "HEAD:VERSION")
    if version == "0.0.0":
        return
    sha = run("git", "log", "-1", "--first-parent", "--format=%H", "HEAD", "--", "VERSION")
    require(sha, "missing release commit")
    matches = [p for p in api(f"commits/{sha}/pulls?per_page=100")
               if p["merged_at"] and p["merge_commit_sha"] == sha and p["base"]["ref"] == "main"]
    require(len(matches) == 1, "expected one merged release PR for the version commit")
    branch = f"release-{version}" if PATH[0] == "main" else f"promote-{version}-main"
    pr = pull(matches[0]["number"], "main", branch)
    require(pr["merged"] and pr["merge_commit_sha"] == sha, "unexpected release PR merge")
    head = pr["head"]["sha"]
    base = run("git", "rev-parse", sha + "^1")
    tree = api(f"git/commits/{head}")["tree"]["sha"]
    require(tree == run("git", "rev-parse", sha + "^{tree}"), "merge changed the release tree")
    comparison = api(f"compare/{base}...{head}?per_page=1")
    require(comparison["merge_base_commit"]["sha"] == base, "release head did not contain main")


def head_checks(head):
    """Query both GitHub Checks and commit statuses by SHA. Reject truncated sets."""
    jobs = api(f"commits/{head}/check-runs?per_page=100")
    statuses = api(f"commits/{head}/status?per_page=100")
    require(len(jobs["check_runs"]) == jobs["total_count"]
            and len(statuses["statuses"]) == statuses["total_count"] and statuses["sha"] == head,
            "incomplete CI results or wrong SHA")
    checks = []
    metadata = [job for job in jobs["check_runs"] if job["name"] == "ship-kit-issue-link"]
    require(len(metadata) == 1 and metadata[0]["app"]["slug"] == "github-actions",
            "missing or ambiguous Issue link check")
    for job in jobs["check_runs"]:
        require(job["head_sha"] == head and job["status"] == "completed" and job["conclusion"] == "success",
                f"unsuccessful or unrelated check: {job['name']}")
        checks.append({"name": job["name"], "check_id": job["id"], "result": job["conclusion"]})
    for status in statuses["statuses"]:
        require(status["state"] == "success", f"unsuccessful status: {status['context']}")
        checks.append({"name": status["context"], "status_id": status["id"], "result": status["state"]})
    require(checks and set(REQUIRED) <= {c["name"] for c in checks}, "missing PR checks")
    return sorted(checks, key=lambda c: json.dumps(c, sort_keys=True))


def prepare(number, version, acceptance, step=0, source=None):
    require(re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", version) and version != "0.0.0", "invalid version")
    base = PATH[step]
    branch = f"promote-{version}-{base}" if step else f"release-{version}"
    if not step:
        settings()
        if RELEASE.get("release_on_merge"):
            # Merges release patches themselves here (#403), so the tags run ahead of VERSION.
            taken = [tuple(map(int, tag[1:].split("."))) for tag in run("git", "tag", "--list", "v[0-9]*").split()
                     if re.fullmatch(r"v\d+\.\d+\.\d+", tag)]
            require(not taken or tuple(map(int, version.split("."))) > max(taken),
                    f"version {version} is not above the newest tag: merges release the patches here, "
                    "so take the next minor or major step after `git tag --sort=-v:refname | head -1`")
    require(not run("git", "status", "--porcelain"), "dirty checkout")
    head = run("git", "rev-parse", "HEAD")
    tree = run("git", "rev-parse", head + "^{tree}")
    require(not step or head == source, "promotion must start at the verified merge")
    require(run("git", "show", f"{head}:VERSION") == version, "VERSION mismatch")
    require(acceptance["tree"] == tree, "accepted tree changed")
    critical = acceptance["critical"]
    require(isinstance(critical, list) and critical and all(
        item["result"] == "pass" and item["check"].strip() and item["evidence"].strip() for item in critical
    ), "missing or failed critical acceptance check")

    checks = head_checks(head)
    pr = pull(number, base, branch)
    require(pr["state"] == "open" and pr["draft"] is False and pr["head"]["sha"] == head,
            "expected an open, ready PR at the local head")
    tip = api("git/ref/heads/" + quote(base, safe="/"))["object"]["sha"]
    require(tip == pr["base"]["sha"] and run("git", "merge-base", tip, head) == tip,
            "PR must contain the current base")
    if base == "main" or step == 0:
        require(run("git", "show", f"{tip}:VERSION") != version, "VERSION would not change")
    elif step == len(PATH) - 1:
        require(run("git", "rev-parse", tip + "^{tree}") == tree, "back-sync would change files")
    return {"repo": REPO, "pr": number, "url": f"https://github.com/{REPO}/pull/{number}",
            "step": step, "base": base, "base_sha": tip, "branch": branch,
            "head": head, "tree": tree, "version": version, "acceptance": acceptance, "checks": checks}


def verify(candidate):
    pr = pull(candidate["pr"], candidate["base"], candidate["branch"])
    require(pr["merged"] is True and pr["head"]["sha"] == candidate["head"],
            "no verified merge of the approved head; check the PR before doing anything else")
    sha = pr["merge_commit_sha"]
    commit = api(f"git/commits/{sha}")
    parents = [candidate["base_sha"]] + ([candidate["head"]] if candidate["step"] else [])
    require(commit["sha"] == sha and commit["tree"]["sha"] == candidate["tree"]
            and [p["sha"] for p in commit["parents"]] == parents,
            f"unexpected merge tree or parents at {sha}; stop and inspect the release immediately")
    return sha


def merge(candidate, approved):
    require(digest(candidate) == approved, "candidate differs from owner approval")
    fresh = prepare(candidate["pr"], candidate["version"], candidate["acceptance"],
                    candidate["step"], candidate["head"])
    require(fresh == candidate, "candidate changed; repeat checks and owner approval")
    gh("pr", "merge", str(candidate["pr"]), "--repo", REPO, "--merge" if candidate["step"] else "--squash",
       "--match-head-commit", candidate["head"])
    return {"candidate": candidate, "approved": approved, "merge": verify(candidate)}


def verified_candidate(receipt):
    candidate = receipt["candidate"]
    require(candidate["repo"] == REPO and digest(candidate) == receipt["approved"]
            and verify(candidate) == receipt["merge"], "invalid merge receipt")
    return candidate


def promote(number, receipt):
    previous = verified_candidate(receipt)
    step = previous["step"] + 1
    require(step < len(PATH), "no further promotion")
    return prepare(number, previous["version"], previous["acceptance"], step, receipt["merge"])


def release_run(sha):
    runs = api(f"actions/workflows/release.yml/runs?branch=main&event=push&head_sha={sha}")
    require(runs["total_count"] == len(runs["workflow_runs"]) == 1,
            f"expected exactly one release.yml push run on main for {sha}")
    run = runs["workflow_runs"][0]
    require(run["head_sha"] == sha and run["event"] == "push" and run["head_branch"] == "main"
            and run["path"] == ".github/workflows/release.yml", "unexpected release run")
    return run


def watch(receipt):
    candidate = verified_candidate(receipt)
    require(candidate["base"] == "main", "release has not reached main")
    sha = receipt["merge"]
    run_id = str(release_run(sha)["id"])
    print(f"Watching https://github.com/{REPO}/actions/runs/{run_id} for {sha}", flush=True)
    gh("run", "watch", run_id, "--repo", REPO, "--exit-status")
    result = release_run(sha)
    require(str(result["id"]) == run_id and result["status"] == "completed"
            and result["conclusion"] == "success", "release run changed or failed")
    tag = "v" + candidate["version"]
    obj = api(f"git/ref/tags/{tag}")["object"]
    if obj["type"] == "tag":
        obj = api(f"git/tags/{obj['sha']}")["object"]
    require(obj["type"] == "commit" and obj["sha"] == sha, f"{tag} does not name {sha}")
    print(f"Verified {tag} at {sha}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("range")
    commands.add_parser("event")
    for action in ("prepare", "promote", "merge", "watch"):
        cmd = commands.add_parser(action)
        if action in ("prepare", "promote"):
            cmd.add_argument("pr", type=int)
        if action == "prepare":
            cmd.add_argument("version")
        cmd.add_argument("record", type=Path, help="acceptance, candidate or receipt JSON")
        if action == "merge":
            cmd.add_argument("approved", help="digest shown to and approved by the owner")
        if action != "watch":
            cmd.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.action == "event":
        return event()
    if args.action == "range":
        settings()                                 # /ship's first call: nothing of the release exists yet
        return print(change_range())
    record = json.loads(args.record.read_text(encoding="utf-8"))
    if args.action == "watch":
        return watch(record)
    require(not args.output.exists(), "choose a fresh output file")
    if args.action == "prepare":
        result = prepare(args.pr, args.version, record)
    elif args.action == "promote":
        result = promote(args.pr, record)
    else:
        result = merge(record, args.approved)
    text = json.dumps(result, indent=2)
    with args.output.open("x", encoding="utf-8") as out:
        out.write(text + "\n")
    print(text)
    if args.action != "merge":
        print("Candidate digest:", digest(result))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, AttributeError, IndexError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Release stopped: {exc}")
