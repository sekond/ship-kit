"""Exercise the rendered /ship guard with real Git trees and a fake GitHub."""
import importlib.util
import json
import os
import shutil
import subprocess
import sys

import pytest

from rendered import PROMOTING, ROOT, render
from test_release_deploy_check import SETTINGS


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


class GitHub:
    def __init__(self, repo, base, head, tree):
        self.repo, self.base, self.tree = repo, base, tree
        self.merges, self.watched, self.runs = [], [], []
        self.prs, self.commits = {}, {}
        self.open(7, "main", "release-1.0.0", head)

    def open(self, number, base, branch, head):
        def ref(name, sha):
            return {"ref": name, "sha": sha, "repo": {"full_name": self.repo}}
        self.pr = self.prs[number] = {
            "number": number, "state": "open", "draft": False, "merged": False,
            "base": ref(base, self.base), "head": ref(branch, head),
        }
        self.tip, self.local_head = self.base, head
        self.checks = [{"name": "tests", "id": 1, "head_sha": head, "status": "completed", "conclusion": "success"}]
        self.checks.append(dict(self.checks[0], id=101, name="ship-kit-issue-link", app={"slug": "github-actions"}))
        self.statuses = []
        self.parents = [self.tip] + ([head] if branch.startswith("promote-") else [])
        self.merged = git("commit-tree", self.tree, "-p", self.tip, "-m", f"merge {number}")
        self.tag = self.merged

    def gh(self, *args):
        if args[:2] == ("pr", "merge"):
            self.merges.append(args)
            self.pr.update(merged=True, state="closed", merge_commit_sha=self.merged)
            self.commits[self.merged] = {"sha": self.merged, "tree": {"sha": self.tree},
                                         "parents": [{"sha": p} for p in self.parents]}
            return ""
        if args[:2] == ("run", "watch"):
            assert "--exit-status" in args and self.repo in args
            self.watched.append(args[2])
            self.runs[0].update(status="completed", conclusion="success")
            return ""
        assert args[0] == "api"
        prefix = f"repos/{self.repo}/"
        assert args[1].startswith(prefix)
        path = args[1][len(prefix):]
        if path.startswith("commits/"):
            head = self.local_head
            if path == f"commits/{head}/check-runs?per_page=100":
                return json.dumps({"total_count": len(self.checks), "check_runs": self.checks})
            if path == f"commits/{head}/status?per_page=100":
                return json.dumps({"total_count": len(self.statuses), "sha": head, "statuses": self.statuses})
        if path.startswith("pulls/"):
            return json.dumps(self.prs[int(path.split("/")[-1])])
        if path.startswith("git/ref/heads/"):
            assert path.endswith("/" + self.pr["base"]["ref"])
            return json.dumps({"object": {"sha": self.tip}})
        if path.startswith("git/commits/"):
            return json.dumps(self.commits[path.split("/")[-1]])
        if path == "git/ref/tags/v1.0.0":
            if self.tag == "annotated":
                return json.dumps({"object": {"type": "tag", "sha": "a" * 40}})
            return json.dumps({"object": {"type": "commit", "sha": self.tag}})
        if path == "git/tags/" + "a" * 40:
            return json.dumps({"object": {"type": "commit", "sha": self.merged}})
        if path.startswith("actions/workflows/release.yml/runs?"):
            assert "event=push" in path and "branch=main" in path and f"head_sha={self.merged}" in path
            matches = [r for r in self.runs if r["head_sha"] == self.merged]
            return json.dumps({"workflow_runs": matches, "total_count": len(matches)})
        pytest.fail(path)


def load(root):
    spec = importlib.util.spec_from_file_location("candidate", root / "scripts/release_candidate.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def release(tmp_path, monkeypatch):
    return prepared(load(ROOT), tmp_path, monkeypatch)


def prepared(mod, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    git("init", "-q", "-b", "main")
    git("config", "user.email", "test@example.com")
    git("config", "user.name", "Test")
    version = tmp_path / "VERSION"
    version.write_text("0.9.0\n")
    git("add", "VERSION")
    git("commit", "-qm", "base")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    git("switch", "-qc", "release-1.0.0")
    version.write_text("1.0.0\n")
    git("commit", "-qam", "release")
    tree = git("rev-parse", "HEAD^{tree}")
    hub = GitHub(mod.REPO, git("rev-parse", "HEAD^"), git("rev-parse", "HEAD"), tree)
    mod.gh = hub.gh
    acceptance = {"tree": tree, "critical": [{"check": "export", "result": "pass", "evidence": "30 rows"}]}
    return mod, hub, acceptance


def secret(exists, owner="user", readable=True, more=0):
    """GitHub's answers about the repository's secret names, as `probe` passes them on. A user's repository
    answers the organization question with 422 (read on sekond/ship-kit, 2026-12-26), exit code 1."""
    def probe(path):
        if not readable:
            return 1, "", "gh: Resource not accessible by personal access token (HTTP 403)"
        if path == "actions/secrets/FIREBASE_SERVICE_ACCOUNT":
            return (0, "{}", "") if exists and owner == "user" else (1, "", "gh: Not Found (HTTP 404)")
        assert path == "actions/organization-secrets?per_page=100"
        if owner == "user":
            return 1, '{"message":"Validation Failed","status":"422"}', "gh: Validation Failed (HTTP 422)"
        names = ["OTHER", "FIREBASE_SERVICE_ACCOUNT"] if exists else ["OTHER"]
        return 0, json.dumps({"total_count": len(names) + more, "secrets": [{"name": n} for n in names]}), ""
    return probe


@pytest.mark.parametrize("config,has_sa,expected", SETTINGS)
def test_candidate_refuses_what_the_release_workflow_would_refuse(config, has_sa, expected, tmp_path, monkeypatch, capsys):
    """sekond 2.25.0, 26 December: the settings failed in release.yml, after the version commit was on main."""
    root = render({"deploy_workflow": "", "smoke_command": "", "live_version_url": "", **config})
    mod, hub, acceptance = prepared(load(root), tmp_path, monkeypatch)
    mod.probe = secret(has_sa)
    refs = git("for-each-ref"), git("status", "--porcelain")
    workflow = subprocess.run([sys.executable, "scripts/release_deploy.py", "validate"], cwd=root, capture_output=True,
                              text=True, env={**os.environ, "HAS_SA": str(has_sa).lower(),
                                              "RELEASE_CONFIG": json.dumps(mod.RELEASE)})
    assert workflow.returncode == expected
    output = tmp_path / ".git" / "candidate.json"
    evidence = tmp_path / ".git" / "evidence.json"
    evidence.write_text(json.dumps(acceptance))
    for argv in (["guard", "range"], ["guard", "prepare", "7", "1.0.0", str(evidence), str(output)]):
        monkeypatch.setattr(sys, "argv", argv)
        if not expected:
            mod.main()
            continue
        with pytest.raises(ValueError, match="^release settings: ") as stopped:
            mod.main()
        reason = workflow.stdout.split("Release verification failed: ")[1].strip()
        assert str(stopped.value).startswith(f"release settings: {reason}. ")       # the workflow's own words
        assert not output.exists()
    assert (git("for-each-ref"), git("status", "--porcelain")) == refs and not hub.merges
    assert output.exists() != bool(expected)


NOT_CHECKED = "Not checked: whether the repository has the secret"


@pytest.mark.parametrize("how,answers,refused,said", [
    ("a user's repository has it", dict(exists=True), False, ""),
    ("a user's repository lacks it: 404, then 422 for the organization", dict(exists=False), True, ""),
    ("the organization shares it", dict(exists=True, owner="organization"), False, ""),
    ("the organization lists everything and it is not there", dict(exists=False, owner="organization"), True, ""),
    ("the organization has more secrets than one page", dict(exists=False, owner="organization", more=1), False, NOT_CHECKED),
    ("this login cannot read secret names", dict(exists=True, readable=False), False, NOT_CHECKED),
])
def test_candidate_asks_github_for_the_firebase_secret(how, answers, refused, said, tmp_path, monkeypatch, capsys):
    root = render({"deploy_workflow": "", "smoke_command": "", "firebase_project": "demo"})
    mod, hub, acceptance = prepared(load(root), tmp_path, monkeypatch)
    mod.probe = secret(**answers)
    if refused:
        with pytest.raises(ValueError, match="release settings: Firebase needs a project and FIREBASE_SERVICE_ACCOUNT"):
            mod.prepare(7, "1.0.0", acceptance)
    else:
        assert mod.prepare(7, "1.0.0", acceptance)["version"] == "1.0.0"
    assert (said in capsys.readouterr().err) if said else not capsys.readouterr().err


def test_the_check_leaves_the_scripts_own_checkout_clean(tmp_path):
    """`prepare` requires a clean checkout in its next line, and the kit renders no .gitignore: importing the
    rules must not leave scripts/__pycache__ in a repository that does not ignore it."""
    root = tmp_path / "repo"
    shutil.copytree(ROOT, root, ignore=shutil.ignore_patterns("__pycache__"))    # other tests import from ROOT

    def at(*args):
        return subprocess.run(args, cwd=root, capture_output=True, text=True, check=True,
                              env={k: v for k, v in os.environ.items() if k != "PYTHONDONTWRITEBYTECODE"}).stdout
    at("git", "init", "-q", "-b", "main")
    at("git", "-c", "user.email=t@example.org", "-c", "user.name=t", "add", "-A")
    at("git", "-c", "user.email=t@example.org", "-c", "user.name=t", "commit", "-qm", "kit")
    at("git", "update-ref", "refs/remotes/origin/main", "HEAD")
    assert at(sys.executable, "scripts/release_candidate.py", "range").strip() == "origin/main"
    assert at("git", "status", "--porcelain") == "" and not (root / "scripts/__pycache__").exists()


def test_a_promotion_hop_does_not_ask_again(tmp_path, monkeypatch):
    mod, hub, acceptance = prepared(load(render(PROMOTING)), tmp_path, monkeypatch)
    mod.settings = lambda: pytest.fail("the settings were checked when the release was prepared")
    with pytest.raises(ValueError, match="promotion must start"):
        mod.prepare(7, "1.0.0", acceptance, step=1, source="0" * 40)


def test_first_release_range_includes_the_root(release):
    mod, hub, _ = release
    assert git("rev-list", mod.change_range()) == hub.base
    git("tag", "v0.9.0", hub.base)
    assert not git("rev-list", mod.change_range())


def test_cli_round_trip_binds_owner_digest_to_receipt(release, tmp_path, monkeypatch, capsys):
    mod, hub, acceptance = release
    records = tmp_path / ".git"
    evidence = records / "evidence.json"
    evidence.write_text(json.dumps(acceptance))
    candidate, receipt = records / "proposal.json", records / "receipt.json"
    monkeypatch.setattr(sys, "argv", ["guard", "prepare", "7", "1.0.0", str(evidence), str(candidate)])
    mod.main()
    display = capsys.readouterr().out
    approved = display.split("Candidate digest: ")[-1].strip()
    assert hub.repo in display and hub.tree in display and "30 rows" in display
    assert approved == mod.digest(json.loads(candidate.read_text()))
    monkeypatch.setattr(sys, "argv", ["guard", "merge", str(candidate), approved, str(receipt)])
    mod.main()
    result = json.loads(receipt.read_text())
    assert result["approved"] == approved and result["merge"] == hub.merged


@pytest.mark.parametrize("drift", ["head", "base", "target", "remote", "fork", "checks", "rerun",
                                   "empty", "dirty", "evidence", "digest", "wrong head", "failed status"])
def test_no_merge_after_drift(release, drift):
    mod, hub, acceptance = release
    candidate = mod.prepare(7, "1.0.0", acceptance)
    digest = mod.digest(candidate)
    if drift == "head":
        hub.pr["head"]["sha"] = hub.base
    elif drift == "base":
        hub.tip = hub.pr["base"]["sha"] = hub.merged
    elif drift == "target":
        hub.pr["base"]["ref"] = "elsewhere"
    elif drift == "remote":
        hub.tip = hub.merged
    elif drift == "fork":
        hub.pr["head"]["repo"]["full_name"] = "another/repo"
    elif drift == "checks":
        hub.checks[0]["status"] = "in_progress"
    elif drift == "rerun":
        hub.checks[0]["id"] = 2
    elif drift == "wrong head":
        hub.checks[0]["head_sha"] = hub.base
    elif drift == "failed status":
        hub.statuses = [{"context": "external", "state": "failure", "id": 2}]
    elif drift == "empty":
        hub.checks.clear()
    elif drift == "dirty":
        with open("VERSION", "a") as out:
            out.write("changed")
    elif drift == "evidence":
        candidate["acceptance"]["critical"][0]["evidence"] = "different"
    else:
        digest = "f" * 64
    with pytest.raises(ValueError):
        mod.merge(candidate, digest)
    assert not hub.merges


@pytest.mark.parametrize("bad", ["no checks", "failure", "tree", "version", "required", "behind", "no metadata"])
def test_no_proposal_without_verified_inputs(release, bad):
    mod, hub, acceptance = release
    if bad == "no checks":
        acceptance["critical"] = []
    elif bad == "failure":
        acceptance["critical"][0]["result"] = "failed"
    elif bad == "tree":
        acceptance["tree"] = hub.base
    elif bad == "required":
        mod.REQUIRED = ["missing"]
    elif bad == "no metadata":
        hub.checks = [row for row in hub.checks if row["name"] != "ship-kit-issue-link"]
    elif bad == "behind":
        hub.tip = hub.pr["base"]["sha"] = hub.merged
    with pytest.raises(ValueError):
        mod.prepare(7, "2.0.0" if bad == "version" else "1.0.0", acceptance)


@pytest.mark.parametrize("drift", ["tree", "parent", "queued"])
def test_verify_the_actual_merge(release, drift):
    mod, hub, acceptance = release
    candidate = mod.prepare(7, "1.0.0", acceptance)
    if drift == "parent":
        hub.parents = [hub.merged]
    elif drift == "tree":
        hub.tree = git("rev-parse", "HEAD^^{tree}")
    else:
        command = hub.gh
        mod.gh = lambda *a: "" if a[:2] == ("pr", "merge") else command(*a)
    with pytest.raises(ValueError):
        mod.merge(candidate, mod.digest(candidate))


def test_promotions_require_the_previous_merge_and_same_tree(release):
    _, hub, acceptance = release
    mod = load(render(PROMOTING))
    mod.gh = hub.gh
    hub.pr["base"]["ref"] = "develop"
    candidate = mod.prepare(7, "1.0.0", acceptance)
    receipt = mod.merge(candidate, mod.digest(candidate))
    for pr, base in [(8, "staging"), (9, "main")]:
        previous = receipt["merge"]
        hub.open(pr, base, "promote-1.0.0-" + base, git("rev-parse", "HEAD"))
        with pytest.raises(ValueError):
            mod.promote(pr, receipt)
        git("switch", "-q", "--detach", previous)
        hub.open(pr, base, "promote-1.0.0-" + base, previous)
        with pytest.raises(ValueError):
            mod.promote(pr, dict(receipt, merge=hub.base))
        hop = mod.promote(pr, receipt)
        assert hop["acceptance"] == acceptance
        with pytest.raises(ValueError):
            mod.merge(hop, mod.digest(candidate))
        receipt = mod.merge(hop, mod.digest(hop))
        assert "--merge" in hub.merges[-1] and previous in hub.merges[-1]


@pytest.mark.parametrize("case", ["queued", "missing", "ambiguous", "dispatch", "wrong tag", "annotated"])
def test_watch_only_the_exact_merge_and_tag(release, case):
    mod, hub, acceptance = release
    candidate = mod.prepare(7, "1.0.0", acceptance)
    receipt = mod.merge(candidate, mod.digest(candidate))
    assert receipt["merge"] == hub.merged
    command, = hub.merges
    assert command[2] == "7" and "--squash" in command and hub.repo in command
    assert command[command.index("--match-head-commit") + 1] == git("rev-parse", "HEAD")
    run = {"id": 41, "head_sha": hub.merged, "head_branch": "main", "event": "push",
           "path": ".github/workflows/release.yml", "status": "queued"}
    hub.runs = [run, dict(run, id=42, head_sha="a" * 40)]
    if case in ("queued", "annotated"):
        if case == "annotated":
            hub.tag = "annotated"
        mod.watch(receipt)
        assert hub.watched == ["41"]
        return
    if case == "missing":
        hub.runs.pop(0)
    elif case == "ambiguous":
        hub.runs.append(dict(run, id=43))
    elif case == "dispatch":
        run["event"] = "workflow_dispatch"
    else:
        hub.tag = hub.base
    with pytest.raises(ValueError):
        mod.watch(receipt)
    assert hub.watched == (["41"] if case == "wrong tag" else [])


def test_gate_follows_final_pr_and_never_uses_latest():
    ship = (ROOT / ".claude/skills/ship/SKILL.md").read_text()
    assert ship.index("gh pr create") < ship.index("release_candidate.py prepare") < ship.index("## Gate")
    assert ship.index("## Gate") < ship.index("release_candidate.py merge")
    assert "release_candidate.py watch" in ship
    assert "gh pr merge" not in ship and "--limit 1" not in ship and "gh workflow run release.yml" not in ship


@pytest.mark.parametrize("drift", ["none", "tree", "base", "identity", "missing"])
def test_workflow_rechecks_merge_before_tagging(release, monkeypatch, drift):
    mod, hub, _ = release
    head = hub.local_head
    git("checkout", "-q", "--detach", hub.merged)
    hub.pr.update(merged=True, merged_at="today", merge_commit_sha=hub.merged)
    if drift == "identity":
        hub.pr["head"]["ref"] = "unrelated"

    def api(path):
        if path == f"commits/{hub.merged}/pulls?per_page=100":
            return [] if drift == "missing" else [hub.pr]
        if path == "pulls/7":
            return hub.pr
        if path == f"git/commits/{head}":
            return {"tree": {"sha": hub.tree if drift != "tree" else "0" * 40}}
        assert path == f"compare/{hub.base}...{head}?per_page=1"
        return {"merge_base_commit": {"sha": hub.base if drift != "base" else head}}

    monkeypatch.setattr(mod, "api", api)
    if drift == "none":
        mod.event()
    else:
        with pytest.raises(ValueError):
            mod.event()
    workflow = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    assert workflow.index("release_candidate.py event") < workflow.index("git push --no-follow-tags")


def test_starter_event_needs_no_pr(release, tmp_path):
    mod, _, _ = release
    (tmp_path / "VERSION").write_text("0.0.0\n")
    git("commit", "-qam", "starter")
    mod.event()


def test_invalid_version_rejected_before_proposal(release):
    mod, _, acceptance = release
    with pytest.raises(ValueError, match="invalid version"):
        mod.prepare(7, "01.2.3", acceptance)


def test_proposal_shows_configured_targets_and_verification():
    def plan(config):
        text = (render(config) / ".claude/skills/ship/SKILL.md").read_text(encoding="utf-8")
        return text.split("### A9.")[1].split("## Gate")[0]

    defaults = dict(deploy_line="", smoke_line="", smoke_command="", deploy_workflow="")
    live = plan({**defaults, "firebase_project": "demo", "live_version_url": "https://example.org/build"})
    assert "Firebase Hosting" in live and "demo" in live and "https://example.org/build" in live
    staged = plan(PROMOTING)
    assert all(w in staged for w in PROMOTING["deploy_workflow"])
    assert PROMOTING["live_version_url"] in staged and PROMOTING["smoke_command"].strip() in staged
    published = plan({**defaults, "publication_only": True, "live_version_url": ""})
    assert "Publication only" in published and "no production deployment" in published
