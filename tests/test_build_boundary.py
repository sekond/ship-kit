"""The build boundary (templates/scripts/build_boundary.py) and the sessions' GitHub filter
(build_broker.py): what a session can reach, by doing it."""
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "templates/scripts"


def load(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


boundary, broker = load("build_boundary"), load("build_broker")
needs_landlock = pytest.mark.skipif(boundary.abi() < boundary.MIN_ABI, reason="this kernel has no Landlock ABI 3")


@pytest.fixture
def place(tmp_path):
    """A home with a GitHub login, a second repository and Claude Code's files; a checkout with a worktree."""
    home, root = tmp_path / "home", tmp_path / "home/repos/app"
    for folder in (".config/gh", ".claude/projects", ".codex", ".cache", "repos/other", "repos/app/scripts"):
        (home / folder).mkdir(parents=True)
    (home / ".config/gh/hosts.yml").write_text("oauth_token: canary-github\n")
    (home / ".claude/settings.json").write_text("{}")
    (home / ".claude/.credentials.json").write_text("claude-login")
    (home / ".codex/auth.json").write_text("codex-login")
    (home / "repos/other/.env").write_text("OTHER=canary\n")
    (home / ".bashrc").write_text("# start-up\n")
    (root / ".env").write_text("APP_SECRET=canary\n")
    (root / "scripts/build_serial.py").write_text("# the engine\n")
    run = lambda *args, cwd=root: subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)  # noqa: E731
    run("init", "-q", "-b", "main")
    run("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "init")
    wt = root / ".claude/worktrees/build"
    run("worktree", "add", "-q", "--detach", str(wt))
    return home, root, wt


def inside(place, code, state=(), config=None):
    """Run Python `code` inside the boundary; what it printed."""
    home, root, wt = place
    env = {"PATH": os.environ["PATH"], "HOME": str(home)}
    rows = boundary.plan(root, wt, home, config or {}, state, env)
    out = subprocess.run(boundary.command(rows, [sys.executable, "-c", code]), cwd=wt, env=env,
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return out.stdout


PROBE = """
import json, sys
def can(path, mode):
    try:
        open(path, mode).close()
        return True
    except OSError:
        return False
found = {name: can(path, "a") for name, path in json.loads(sys.argv[1]).items()}      # creates it where it may
print(json.dumps({name: [can(path, "r"), found[name]] for name, path in json.loads(sys.argv[1]).items()}))
"""


def probe(place, paths, state=(), config=None):
    home, root, wt = place
    env = {"PATH": os.environ["PATH"], "HOME": str(home)}
    rows = boundary.plan(root, wt, home, config or {}, state, env)
    out = subprocess.run(boundary.command(rows, [sys.executable, "-c", PROBE, json.dumps(paths)]), cwd=wt,
                         env=env, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return {name: tuple(value) for name, value in json.loads(out.stdout).items()}


@needs_landlock
def test_a_session_cannot_read_logins_secrets_or_other_repositories(place):
    home, root, wt = place
    got = probe(place, {"github": str(home / ".config/gh/hosts.yml"), "other": str(home / "repos/other/.env"),
                        "env": str(root / ".env"), "engine": str(root / "scripts/build_serial.py"),
                        "startup": str(home / ".bashrc"), "codex": str(home / ".codex/auth.json"),
                        "claude": str(home / ".claude/.credentials.json")}, state=("claude",))
    assert got == {"github": (False, False), "other": (False, False), "env": (False, False),
                   "engine": (False, False), "startup": (False, False), "codex": (False, False),
                   "claude": (True, True)}             # its own provider's login, and only that one
    assert probe(place, {"claude": str(home / ".claude/.credentials.json")}) == {"claude": (False, False)}
    assert probe(place, {"codex": str(home / ".codex/auth.json")}, state=("codex",)) == {"codex": (True, True)}


@needs_landlock
def test_a_session_writes_the_worktree_and_git_objects_but_not_config_hooks_or_settings(place):
    home, root, wt = place
    got = probe(place, {"file": str(wt / "new.txt"), "config": str(root / ".git/config"),
                        "hook": str(root / ".git/hooks/pre-push"), "settings": str(home / ".claude/settings.json"),
                        "new in claude": str(home / ".claude/hooks.json"),
                        "transcript": str(home / ".claude/projects/session.jsonl")}, state=("claude",))
    assert got["file"] == (True, True) and got["transcript"] == (True, True)
    assert got["config"] == (True, False) and got["settings"] == (True, False)
    assert got["hook"] == (False, False) and got["new in claude"] == (False, False)
    # git itself still works in the worktree: a commit writes objects, refs and the worktree's own index
    out = inside(place, "import subprocess; print(subprocess.run(['git','-c','user.name=t','-c','user.email=t@e.com',"
                        "'commit','-q','--allow-empty','-m','x'],capture_output=True,text=True).returncode)")
    assert out.strip() == "0"


@needs_landlock
def test_extra_paths_come_from_the_build_block_only(place, tmp_path):
    home, root, wt = place
    data = tmp_path / "data"
    data.mkdir()
    (data / "a.csv").write_text("1\n")
    assert probe(place, {"data": str(data / "a.csv")}) == {"data": (False, False)}
    assert probe(place, {"data": str(data / "a.csv")}, config={"boundary_read": [str(data)]}) == {"data": (True, False)}
    assert probe(place, {"data": str(data / "a.csv")}, config={"boundary_write": [str(data)]}) == {"data": (True, True)}
    with pytest.raises(ValueError, match="absolute"):
        boundary.plan(root, wt, home, {"boundary_read": ["relative/path"]})


@needs_landlock
def test_a_session_cannot_signal_the_loop(place):
    out = inside(place, f"""
import os
try:
    os.kill({os.getpid()}, 0)
    print("reached")
except PermissionError:
    print("refused")
""")
    assert out.strip() == ("refused" if boundary.abi() >= 6 else "reached")


def test_the_worktree_directory_is_named_by_git_not_by_the_worktree(place):
    home, root, wt = place
    assert boundary._admin(root, wt) == root / ".git/worktrees/build"
    (wt / ".git").write_text(f"gitdir: {home}/elsewhere\n")       # what a session could write
    assert boundary._admin(root, wt) == root / ".git/worktrees/build"
    rows = dict(boundary.plan(root, wt, home, {}))
    assert rows[str(root / ".git")] == "ro" and str(home / "elsewhere") not in rows


# ---- the GitHub filter

REPO = "sekond/app"


def policy(role, pr=None, protected=(7, 8)):
    return broker.Policy(REPO, "main", 7, role, pr=pr, protected=protected, pr_number=lambda: 31)


@pytest.mark.parametrize("role", ["worker", "reviewer", "advisor"])
@pytest.mark.parametrize("call", [
    "issue view 7 --json body,comments", "issue list --state open --search x --json number",
    "pr view --json headRefOid", "pr view 31 --comments", "pr diff", "pr checks 31", "pr list --head issue-7",
    "pr checks issue-7 --watch --fail-fast",
    "run view 123 --log-failed", "run list --branch issue-7 --limit 5", "label list",
    f"api repos/{REPO}/milestones?state=all --paginate -q .[].title", f"api /repos/{REPO}/pulls/31/reviews",
    "api repos/{owner}/{repo}/commits/abc/check-runs", "issue view 7 -R sekond/app",
])
def test_every_session_reads_its_repository(role, call):
    argv = policy(role).gh(call.split())
    assert argv[0] in ("issue", "pr", "run", "label", "api")
    if argv[0] != "api":
        assert argv[-2:] == ["--repo", REPO]


def test_a_pull_request_is_always_named_explicitly():
    assert policy("worker").gh(["pr", "view"])[:3] == ["pr", "view", "31"]
    unknown = broker.Policy(REPO, "main", 7, "worker", pr_number=lambda: None)
    assert unknown.gh(["pr", "view"])[:3] == ["pr", "view", "issue-7"]


WORKER_OK = ["issue comment 7 --body plan", "issue edit 7 --add-label blocked --remove-label in-progress",
             "pr create --base main --head issue-7 --draft --title T --body-file body.md",
             "pr ready issue-7", "pr ready", "pr edit 31 --add-label feature", "pr comment 31 --body done"]
REVIEWER_OK = [f"api -X POST repos/{REPO}/pulls/31/reviews -f event=COMMENT -f commit_id=abc -F body=@b.md --jq .id",
               f"api -X PATCH repos/{REPO}/issues/31 -F milestone=4", "pr edit 31 --add-label design",
               f"api repos/{REPO}/milestones -f title=polish -f description=later",
               "issue create --milestone polish --title Follow --body-file -", "issue edit 12 --body-file -"]
NEVER = ["pr merge 31 --squash", "pr close 31", "issue close 7", "issue delete 7", "auth token", "auth status",
         "secret list", "secret set X", "workflow run ci.yml", "repo delete", "repo edit --visibility public",
         "release create v1", "ssh-key add k", "gist create f", "variable set X", "extension install x",
         f"api -X PUT repos/{REPO}/pulls/31/merge", f"api -X DELETE repos/{REPO}/git/refs/heads/main",
         f"api repos/{REPO}/actions/secrets -f name=x", "api user/repos", "api repos/sekond/other/issues",
         f"api repos/{REPO}/../other/issues", "api graphql -f query=x", "issue view 7 -R sekond/other",
         "issue view 7 --web", f"api repos/{REPO}/issues -H Authorization:x",
         f"api -X POST repos/{REPO}/pulls/31/reviews --input r.json",
         f"api -X POST repos/{REPO}/pulls/31/reviews -f event=APPROVE -f body=x"]


@pytest.mark.parametrize("call", WORKER_OK)
def test_the_worker_writes_only_its_issue_and_its_pull_request(call):
    assert policy("worker").gh(call.split())
    for other in ("reviewer", "advisor"):
        if not (call.startswith(("pr edit", "pr comment")) and other == "reviewer") \
                and not (call.startswith("issue comment") and other == "advisor"):
            with pytest.raises(broker.Denied):
                policy(other).gh(call.split())


@pytest.mark.parametrize("call", ["issue comment 8 --body x", "issue edit 7 --body new", "issue edit 8 --add-label x",
                                  "pr create --base main --head other --title T --body b",
                                  "pr create --base release --head issue-7 --title T --body b",
                                  "pr create --title T --body b", "pr ready 99", "pr edit 99 --title x",
                                  "pr edit issue-8 --title x", "issue create --title x --body y"])
def test_the_worker_reaches_no_other_issue_or_pull_request(call):
    with pytest.raises(broker.Denied):
        policy("worker").gh(call.split())


@pytest.mark.parametrize("call", REVIEWER_OK)
def test_the_reviewer_posts_its_review_and_files_follow_ups(call):
    assert policy("reviewer", pr=31).gh(call.split())
    if not call.startswith("pr edit"):                  # labels on the PR are the worker's too
        with pytest.raises(broker.Denied):
            policy("worker").gh(call.split())


@pytest.mark.parametrize("call", ["issue edit 7 --body x", "issue edit 8 --title x",
                                  f"api -X POST repos/{REPO}/pulls/32/reviews -f event=COMMENT -f body=x",
                                  f"api -X PATCH repos/{REPO}/issues/31 -F state=closed",
                                  f"api -X PATCH repos/{REPO}/issues/7 -F milestone=1", "issue comment 7 --body x"])
def test_the_reviewer_changes_no_approved_issue_and_no_other_review(call):
    with pytest.raises(broker.Denied):
        policy("reviewer", pr=31).gh(call.split())


@pytest.mark.parametrize("role", ["worker", "reviewer", "advisor"])
@pytest.mark.parametrize("call", NEVER)
def test_nobody_merges_closes_or_administers(role, call):
    with pytest.raises(broker.Denied):
        policy(role, pr=31).gh(call.split())


def test_only_the_worker_pushes_and_only_its_branch():
    worker = policy("worker")
    for args in ([], ["origin", "issue-7"], ["-u", "origin", "issue-7"], ["-q", "origin", "HEAD:refs/heads/issue-7"],
                 ["origin", "HEAD"]):
        assert worker.git("push", args) == ("push", 7)
    for args in (["--force"], ["-f", "origin", "issue-7"], ["origin", "main"], ["origin", "HEAD:main"],
                 ["origin", "issue-7", "main"], ["--force-with-lease"], ["--delete", "origin", "issue-7"],
                 ["origin", ":issue-7"], ["--mirror"], ["--tags"], ["upstream", "issue-7"]):
        with pytest.raises(broker.Denied):
            worker.git("push", args)
    for role in ("reviewer", "advisor"):
        with pytest.raises(broker.Denied):
            policy(role).git("push", ["origin", "issue-7"])
        assert policy(role).git("fetch", ["origin"]) == ("fetch",)
    with pytest.raises(broker.Denied):
        worker.git("pull", [])


def test_the_session_side_finds_gits_subcommand_behind_its_options():
    assert broker.git_subcommand(["-C", "x", "-c", "a=b", "push", "-u", "origin", "issue-7"]) == \
        ("push", ["-u", "origin", "issue-7"])
    assert broker.git_subcommand(["--no-pager", "log", "-1"]) == ("log", ["-1"])
    assert broker.git_subcommand(["--version"]) == (None, [])


def test_a_call_travels_from_the_session_to_the_loop_and_back(tmp_path):
    """The installed gh and git, a real socket: files and stdin arrive as text, never as paths the loop opens."""
    seen = []

    def run_gh(argv, stdin):
        body = Path(argv[argv.index("--body-file") + 1]) if "--body-file" in argv else None
        seen.append((argv[:3], body.read_text() if body and str(body) != "-" else None, stdin))
        return 0, "ran\n", ""

    shim = broker.install(tmp_path / "deep" / ("x" * 60) / ("y" * 60) / "shim")     # longer than a socket path
    address = shim / "broker.sock"
    secret = tmp_path / "hosts.yml"
    secret.write_text("the loop must never read this for a session")
    (tmp_path / "body.md").write_text("the plan")
    env = {"PATH": f"{shim}:{os.environ['PATH']}", "SHIP_KIT_BROKER": str(address)}
    with broker.Broker(address, policy("worker"), run_gh, lambda n: (0, "", f"pushed {n}\n"),
                       lambda: (0, "", ""), tmp_path / "scratch") as served:
        def call(*argv, stdin=None):
            return subprocess.run(list(argv), cwd=tmp_path, env=env, input=stdin, capture_output=True, text=True,
                                  timeout=30)
        ok = call("gh", "issue", "comment", "7", "--body-file", "body.md")
        piped = call("gh", "issue", "comment", "7", "--body-file", "-", stdin="from stdin")
        refused = call("gh", "pr", "merge", "31", "--squash")
        pushed = call("git", "push", "-u", "origin", "issue-7")
        forced = call("git", "push", "--force", "origin", "issue-7")
        local = call("git", "--version")
    assert (ok.returncode, ok.stdout) == (0, "ran\n") and seen[0] == (["issue", "comment", "7"], "the plan", None)
    assert seen[1] == (["issue", "comment", "7"], None, "from stdin")
    assert refused.returncode == 1 and "not available in a build session" in refused.stderr
    assert pushed.returncode == 0 and "pushed 7" in pushed.stderr
    assert forced.returncode == 1 and "--force" in forced.stderr
    assert local.returncode == 0 and local.stdout.startswith("git version")
    assert [result for _, _, result in served.calls] == [0, 0, "denied", 0, "denied"]
    assert not list((tmp_path / "scratch").iterdir())           # the loop's copies are gone
