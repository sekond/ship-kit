#!/usr/bin/env python3
"""Reconcile one verified release with its GitHub milestone. Safe to rerun after partial writes."""
import json
import os
import re
import subprocess
import sys
import time
from collections import defaultdict

INTEGRATION = "@@INTEGRATION_BRANCH@@"
VERSION_TAG = re.compile(r"v\d+\.\d+\.\d+")
# GitHub lists an issue under its milestone some seconds after the write that files it (two releases of
# 2026-12-26 failed here and passed unchanged on the second attempt): read again for this long before giving up.
MEMBERSHIP_WAIT, MEMBERSHIP_STEP = 60, 5
CLOSING = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?):?\s+#(\d+)\b", re.I)
REFERENCES = """
query($owner: String!, $repo: String!, $number: Int!, $endCursor: String) {
  repository(owner: $owner, name: $repo) {
    pullRequest(number: $number) {
      merged
      closingIssuesReferences(first: 100, after: $endCursor) {
        nodes { number repository { nameWithOwner } }
        pageInfo { hasNextPage endCursor }
      }
    }
  }
}
"""


def command(*args):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE, text=True, timeout=180).stdout


def git(*args):
    return command("git", *args).strip()


def api(path, *args):
    return json.loads(command("gh", "api", path, *args))


def pages(data):
    if not isinstance(data, list) or not data or not all(isinstance(p, list) for p in data):
        raise ValueError("Missing or malformed GitHub pages")
    return [row for page in data for row in page]


MERGED = """
query($owner: String!, $repo: String!, $endCursor: String) {
  repository(owner: $owner, name: $repo) {
    pullRequests(states: MERGED, first: 100, after: $endCursor, orderBy: {field: CREATED_AT, direction: ASC}) {
      totalCount
      nodes { number mergeCommit { oid } }
      pageInfo { hasNextPage endCursor }
    }
  }
}
"""


def pull_requests(repo, sha, gh=api):
    """Use main's previous version tag, including all promoted commits in the range."""
    tags = set()
    for line in git("for-each-ref", "--format=%(refname:strip=2) %(objectname) %(*objectname)", "refs/tags").splitlines():
        fields = line.split()
        if VERSION_TAG.fullmatch(fields[0]) and fields[0] != "v0.0.0":
            tags.add(fields[-1])
    history = git("rev-list", "--first-parent", sha).splitlines()
    previous = next((rev for rev in history[1:] if rev in tags), None)
    span = f"{previous}..{sha}" if previous else sha
    commits = set(git("rev-list", span).splitlines())
    # Subjects are editable. A promoted integration PR can be absent from the
    # default branch's commit-to-PR endpoint, so join all merged PRs by SHA.
    owner, name = repo.split("/")
    data = gh("graphql", "--paginate", "--slurp", "-f", f"query={MERGED}",
              "-f", f"owner={owner}", "-f", f"repo={name}")
    if not isinstance(data, list) or not data:
        raise ValueError("Missing merged PR listing")
    merged = {}
    total = data[0]["data"]["repository"]["pullRequests"]["totalCount"]
    for index, page in enumerate(data):
        result = page["data"]["repository"]["pullRequests"]
        if (page.get("errors") or result["totalCount"] != total or
                result["pageInfo"]["hasNextPage"] is not (index + 1 < len(data))):
            raise ValueError("Incomplete merged PR listing")
        for pr in result["nodes"]:
            number, oid = pr["number"], pr["mergeCommit"]["oid"]
            if number in merged or not re.fullmatch("[0-9a-f]{40}", oid):
                raise ValueError("Missing or repeated PR identity")
            merged[number] = oid
    if len(merged) != total or sha not in merged.values():
        raise ValueError("Missing merged PRs or release commit")
    return sorted(n for n, oid in merged.items() if oid in commits)


def issues_for(repo, pr, gh):
    if INTEGRATION != "main":
        # GitHub only resolves closing references on the default branch. The integration
        # branch uses local references in the PR body, excluding fenced and inline code.
        item = gh(f"repos/{repo}/pulls/{pr}")
        if item["merged"] is not True:
            raise ValueError(f"PR #{pr} is not merged")
        fenced = False
        for line in (item["body"] or "").splitlines():
            if line.lstrip().startswith(("```", "~~~")):
                fenced = not fenced
            elif not fenced:
                for n in CLOSING.findall(re.sub(r"`[^`]*`", "", line)):
                    yield int(n)
        return
    owner, name = repo.split("/")
    data = gh("graphql", "--paginate", "--slurp", "-f", f"query={REFERENCES}", "-f", f"owner={owner}",
              "-f", f"repo={name}", "-F", f"number={pr}")
    if not isinstance(data, list) or not data:
        raise ValueError(f"No response for PR #{pr}")
    for index, page in enumerate(data):
        pull = page["data"]["repository"]["pullRequest"]
        refs = pull["closingIssuesReferences"]
        if (page.get("errors") or pull["merged"] is not True or
                refs["pageInfo"]["hasNextPage"] is not (index + 1 < len(data))):
            raise ValueError(f"Incomplete references for PR #{pr}")
        for issue in refs["nodes"]:
            if issue["repository"]["nameWithOwner"].casefold() == repo.casefold():
                yield int(issue["number"])


def file_issues(repo, tag, prs, gh=api, sleep=time.sleep):
    """Finish every lookup before mutating anything. Never close a partial milestone."""
    expected = defaultdict(set)
    for pr in prs:
        for n in issues_for(repo, pr, gh):
            expected[n].add(pr)
    root = f"repos/{repo}"
    def listing(path):
        return pages(gh(f"{root}/{path}&per_page=100", "--paginate", "--slurp"))

    matches = [m for m in listing("milestones?state=all") if m["title"] == tag]
    if len(matches) > 1:
        raise ValueError(f"Ambiguous milestone {tag}")
    milestone = matches[0] if matches else gh(f"{root}/milestones", "-X", "POST", "-f", f"title={tag}")
    number = int(milestone["number"])

    def members():
        result = set()
        for row in listing(f"issues?milestone={number}&state=all"):
            n = row["number"]
            if ("pull_request" in row or n in result or n not in expected or
                    row["state"] != "closed" or row["state_reason"] != "completed"):
                raise ValueError(f"Unexpected or incomplete item #{n} in {tag}")
            result.add(n)
        return result

    current = members()
    if milestone["state"] == "closed":
        if current != set(expected):
            raise ValueError(f"Closed milestone {tag} differs from the release. Reconcile manually.")
        print(f"{tag} already reconciled")
        return
    for n in sorted(set(expected) - current):
        path = f"{root}/issues/{n}"
        item = gh(path)
        if ("pull_request" in item or item["number"] != n or
                not ((item["state"] == "closed" and item["state_reason"] == "completed") or
                     (INTEGRATION != "main" and item["state"] == "open" and item.get("state_reason") != "reopened"))):
            raise ValueError(f"Cannot file #{n} as completed")
        fields = ["-f", "state=closed", "-f", "state_reason=completed"] if INTEGRATION != "main" else []
        gh(path, "-X", "PATCH", "-F", f"milestone={number}", *fields)
        print(f"#{n} via {sorted(expected[n])} filed under {tag}")
    found, waited = members(), 0
    while found != set(expected) and waited < MEMBERSHIP_WAIT:
        sleep(MEMBERSHIP_STEP)
        waited += MEMBERSHIP_STEP
        found = members()
    if found != set(expected):
        raise ValueError(f"Incomplete membership for {tag}. Retry after verifying the issue updates. Expected "
                         f"{sorted(expected)}, listed after {waited} s: {sorted(found)}.")
    result = gh(f"{root}/milestones/{number}", "-X", "PATCH", "-f", "state=closed")
    if result["number"] != number or result["state"] != "closed":
        raise ValueError(f"Could not confirm closure of {tag}")


def main():
    tag, sha = os.environ["TAG"], os.environ["RELEASE_SHA"]
    if (not VERSION_TAG.fullmatch(tag) or git("rev-parse", "HEAD") != sha
            or git("rev-parse", f"refs/tags/{tag}^{{commit}}") != sha):
        raise ValueError("Release tag or checkout differs from the verified commit")
    repo = os.environ["GITHUB_REPOSITORY"]
    file_issues(repo, tag, pull_requests(repo, sha))


if __name__ == "__main__":
    try:
        main()
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"Release milestone reconciliation failed. {error}")
