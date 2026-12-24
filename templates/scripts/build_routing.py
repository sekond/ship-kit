"""Policy v1. A v3 approval is a frozen launch and fallback list, never a cache of quota."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import re

_spec = importlib.util.spec_from_file_location("build_access", Path(__file__).with_name("build_access.py"))
access = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(access)

ROLES = ("implementation", "review", "planning", "advice")
PROVIDERS = ("claude", "codex")
LINK = "ship-kit-issue-link"


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _check_launch(launch):
    if (launch.keys() != {"version", "milestone", "mode", "provider", "challenge"}
            or type(launch["version"]) is not int or launch["version"] != 1
            or type(launch["milestone"]) is not int or launch["milestone"] < 1
            or type(launch["challenge"]) is not bool
            or launch["mode"] not in ("auto", "prefer", "only")
            or (launch["provider"] is not None if launch["mode"] == "auto" else launch["provider"] not in PROVIDERS)):
        raise ValueError("invalid launch")


def _check_route(r):
    if (r.keys() != {"provider", "model", "effort", "inputs", "ranks"}
            or r["provider"] not in PROVIDERS
            or not re.fullmatch(r"claude-[a-z]+-\d+-\d+(?:-\d+)?"
                                if r["provider"] == "claude" else r"gpt-\d+\.\d+(?:-[a-z0-9.-]+)?", r["model"])
            or "latest" in r["model"] or r["effort"] not in ("low", "medium", "high")
            or not isinstance(r["inputs"], list) or not all(isinstance(s, str) and s for s in r["inputs"])
            or not isinstance(r["ranks"], dict) or set(r["ranks"]) - set(ROLES)
            or any(type(v) is not int or v < 1 for v in r["ranks"].values())):
        raise ValueError("invalid model, mode or capability")


def _status(r, observations, proofs, now):
    matches = [p for p in proofs if all(p.get(k) == r[k] for k in access.TARGET)]
    if len(matches) != 1 or r["provider"] not in observations:
        return {"state": "unverified"}
    return access.assess(r, observations[r["provider"]], matches[0], now)


def resolve(launch, routes, owner, repository, inputs, observations, proofs, now):
    """Call per task. Exclude unknown capacity before ranking, never compare raw quota percentages."""
    _check_launch(launch)
    eligible = []
    for r in routes:
        _check_route(r)
        p = r["provider"]
        if (p not in owner or p not in repository or not set(inputs).issubset(r["inputs"])
                or (launch["mode"] == "only" and p != launch["provider"])):
            continue
        if _status(r, observations, proofs, now)["state"] == "included":
            eligible.append(dict(r, inputs=sorted(set(inputs))))
    result = {}
    for role in ROLES:
        def key(r):
            prefer = role == "implementation" and launch["mode"] == "prefer"
            same = role == "review" and r["provider"] == result["implementation"][0]["provider"]
            return (prefer and launch["provider"] != r["provider"], same,
                    -r["ranks"][role], r["provider"], r["model"], r["effort"])
        result[role] = sorted((r for r in eligible if role in r["ranks"]), key=key)
        if role in ("implementation", "review") and not result[role]:
            raise ValueError("no verified included route for " + role)
    return result


def seal(repo, base, launch, tasks, checks, *, rounds=2):
    pin = copy.deepcopy(dict(version=3, policy=1, repo=repo, base=base, launch=launch, tasks=tasks,
                             checks=sorted(set(checks) | {LINK}), rounds=rounds, extra_cents=0))
    verify(pin, digest(pin))
    return pin


def verify(pin, expected):
    """expected must come from the trusted owner approval, never from a client or the worktree."""
    if (digest(pin) != expected or pin.keys() != {"version", "policy", "repo", "base", "launch", "tasks",
                                                "checks", "rounds", "extra_cents"}
            or any(type(pin[k]) is not int for k in ("version", "policy", "rounds", "extra_cents"))
            or (pin["version"], pin["policy"], pin["extra_cents"]) != (3, 1, 0)
            or not 1 <= pin["rounds"] <= 10 or not re.fullmatch("[0-9a-f]{40}", pin["base"])
            or not re.fullmatch(r"[\w.-]+/[\w.-]+", pin["repo"])
            or not isinstance(pin["checks"], list) or LINK not in pin["checks"] or len(set(pin["checks"])) < 2
            or not all(isinstance(s, str) and s.strip() for s in pin["checks"])
            or not isinstance(pin["tasks"], list) or not pin["tasks"]):
        raise ValueError("approval changed or invalid")
    launch = pin["launch"]
    _check_launch(launch)
    seen = set()
    for task in pin["tasks"]:
        if (task.keys() not in ({"issue", "task", "risk", "routes"},
                                {"issue", "task", "risk", "routes", "writes", "challenge"})
                or type(task["issue"]) is not int or task["issue"] < 1 or task["issue"] in seen
                or task["risk"] not in ("standard", "high", "critical")
                or not re.fullmatch("[0-9a-f]{64}", task["task"]) or set(task["routes"]) != set(ROLES)):
            raise ValueError("invalid task")
        seen.add(task["issue"])
        if "writes" in task and (not isinstance(task["writes"], list)
                                 or not all(isinstance(s, str) and s for s in task["writes"])
                                 or task["challenge"] is not None and not re.fullmatch("[0-9a-f]{64}", task["challenge"])):
            raise ValueError("invalid write or challenge evidence")
        for role, routes in task["routes"].items():
            if not isinstance(routes, list) or (not routes and role in ("implementation", "review")):
                raise ValueError("missing required route")
            for r in routes:
                _check_route(r)
                if role not in r["ranks"] or (launch["mode"] == "only" and r["provider"] != launch["provider"]):
                    raise ValueError("unauthorized role")


def choose(pin, expected, issue, role, cache, proofs, now, *, excluded=(), worker=None):
    """Check current coverage immediately before each call. Never append a discovered fallback."""
    verify(pin, expected)
    tasks = {t["issue"]: t for t in pin["tasks"]}
    routes = tasks[issue]["routes"][role]
    if role == "implementation":
        # A reviewer may have lost capacity since the owner saw the proposal.
        choose(pin, expected, issue, "review", cache, proofs, now)
    if role == "review":
        routes = sorted(routes, key=lambda r: r["provider"] == worker)
    observations = {}
    for i, r in enumerate(routes):
        p = r["provider"]
        if r["model"] in excluded:
            continue
        if p not in observations:
            observations[p] = cache.get(p, "dispatch", now)
        status = _status(r, observations, proofs, now() if callable(now) else now)
        if status["state"] == "included":
            reason = "fallback" if i else "rank"
            if role == "review":
                reason = "same_provider_fresh" if p == worker else "cross_provider"
            elif not i and pin["launch"]["mode"] == "prefer" and role == "implementation":
                reason = "preferred" if pin["launch"]["provider"] == p else "fallback"
            return dict(r, reason=reason, reset=status["reset"])
    raise ValueError("no approved included route remains")


def check_live(pin, issue, current):
    task = {t["issue"]: t for t in pin["tasks"]}[issue]
    row = dict(number=current["number"], title=current["title"], body=current["body"] or "",
               reopened=current.get("state_reason") == "reopened")
    if (current["state"] != "open" or "pull_request" in current
            or current["milestone"]["number"] != pin["launch"]["milestone"]
            or digest(row) != task["task"]):
        raise ValueError("issue no longer matches approved snapshot")


def dispatch_route(loop, number, expected, issue, role, cache, proofs, now, **options):
    data, _ = read_pin(loop, number, expected)
    check_live(data, issue, loop.gh("api", f"repos/{loop.REPO}/issues/{issue}", js=True))
    return choose(data, expected, issue, role, cache, proofs, now, **options)


def _path(number):
    if type(number) is not int or number < 1:
        raise ValueError("invalid milestone")
    return f"docs/prd/milestone-{number}.scope.json"


def _committed(loop, number, sha, expected):
    if not re.fullmatch("[0-9a-f]{40}", sha):
        raise ValueError("invalid approval commit")
    data = json.loads(loop.sh(["git", "show", f"{sha}:{_path(number)}"]).stdout)
    verify(data, expected)
    if data["repo"] != loop.REPO or data["launch"]["milestone"] != number:
        raise ValueError("wrong repository or milestone")
    if loop.sh(["git", "diff", "--name-only", data["base"], sha]).stdout.strip() != _path(number):
        raise ValueError("unexpected changes since approved base")
    return data


def pin(loop, data, expected, head, pr, rows, *, prior="0"*40):
    """Call only at the owner gate with the complete, freshly verified issue snapshot."""
    verify(data, expected)
    number = data["launch"]["milestone"]
    if {t["issue"]: t["task"] for t in data["tasks"]} != {r["number"]: digest(r) for r in rows}:
        raise ValueError("tasks changed since proposal")
    result = loop.gh("api", f"repos/{loop.REPO}/pulls/{int(pr)}", js=True)
    if (result["merged"] is not True or result["head"]["sha"] != head
            or result["base"]["ref"] != loop.INTEGRATION):
        raise ValueError("wrong approval PR")
    merged = result["merge_commit_sha"]
    for sha in (head, merged):
        _committed(loop, number, sha, expected)
    loop.sh(["git", "merge-base", "--is-ancestor", merged, f"origin/{loop.INTEGRATION}"])
    if not re.fullmatch("[0-9a-f]{40}", prior):
        raise ValueError("expected prior approval commit")
    loop.sh(["git", "update-ref", f"refs/ship-kit/approved/{number}", merged, prior])


def read_pin(loop, number, expected):
    """Recovery always reads the original plan. Never regenerate from remaining open issues."""
    path = _path(number)
    sha = loop.sh(["git", "rev-parse", "--verify", f"refs/ship-kit/approved/{number}"]).stdout.strip()
    data = _committed(loop, number, sha, expected)
    ref = f"origin/{loop.INTEGRATION}"
    loop.sh(["git", "merge-base", "--is-ancestor", sha, ref])
    loop.sh(["git", "diff", "--quiet", sha, ref, "--", path])
    return data, sha
