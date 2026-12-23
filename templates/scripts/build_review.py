"""Bind a build review to one CLI result, one GitHub review and one prepared tree."""
import re
import secrets


def reviews(gh, repo, pr):
    return gh("api", f"repos/{repo}/pulls/{pr['number']}/reviews", "--paginate", js=True, read=True)


def actor(gh):
    account = gh("api", "user", js=True, read=True)
    if not isinstance(account, dict) or type(account.get("id")) is not int or account["id"] <= 0:
        raise ValueError("Cannot identify the build account for review")
    return account["id"]


def verdict(row, head, account):
    if (row.get("state") != "COMMENTED" or not row.get("submitted_at") or row.get("commit_id") != head
            or (row.get("user") or {}).get("id") != account or type(row.get("id")) is not int):
        return None
    line = (row.get("body") or "").replace("\r\n", "\n").partition("\n")[0]
    return {"**Approved.**": "approve", "**Changes requested.**": "send_back"}.get(line)


def previous_findings(gh, repo, pr):
    """On restart, carry over the latest findings for the worker. Never resume an approval."""
    account = actor(gh)
    for row in reversed(reviews(gh, repo, pr)):
        decision = verdict(row, pr["headRefOid"], account)
        if decision:
            return row["body"] if decision == "send_back" else ""
    return ""


class Review:
    def __init__(self, pr, gh, git, repo):
        self.target, self.gh, self.git, self.repo = pr.copy(), gh, git, repo
        self.head, self.base = pr["headRefOid"], pr["baseRefOid"]
        self.account = actor(gh)

    def unchanged(self, current):
        return (current == self.target and current["state"] == "OPEN" and current["isDraft"] is False
                and self.git("rev-parse", "HEAD").stdout.strip() == self.head
                and not self.git("status", "--porcelain").stdout
                and self.base and not self.git("merge-base", "--is-ancestor", self.base, self.head, check=False).returncode)

    def prompt(self):
        """A usage-limit retry gets its own marker and baseline too."""
        self.seen = {row.get("id") for row in reviews(self.gh, self.repo, self.target)}
        self.marker = f"<!-- build-review: {secrets.token_hex(16)} -->"
        self.receipt = None
        return (f"Review depth: full for PR #{self.target['number']}. Checks passed on {self.head}. "
                f"Base: {self.target['baseRefName']} at {self.base}. Verify both before testing and posting. "
                f"Use commit_id={self.head} and append this exact final line to the review body:\n{self.marker}\n"
                "Return only Review ID: <id> from the successful POST response.")

    def record(self, results):
        if len(results) != 1:
            return
        result = results[0]
        if result.get("is_error") is False and result.get("subtype") == "success" and not result.get("errors"):
            match = re.fullmatch(r"Review ID: ([1-9][0-9]{0,19})", str(result.get("result")).strip())
            if match:
                self.receipt = int(match[1])

    def submitted(self):
        """Match exactly one fresh record. Read it again after waiting for checks."""
        if self.receipt is None or self.receipt in self.seen:
            return None, ""
        rows = [r for r in reviews(self.gh, self.repo, self.target) if r.get("id") not in self.seen]
        if len(rows) != 1 or rows[0].get("id") != self.receipt:
            return None, ""
        row = rows[0]
        body = row.get("body") or ""
        if not body.splitlines() or body.splitlines()[-1] != self.marker:
            return None, ""
        return verdict(row, self.head, self.account), body
