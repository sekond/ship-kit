"""The build boundary (templates/scripts/build_boundary.py) and the sessions' GitHub filter
(build_broker.py): what a session can reach, by doing it."""
import importlib.util
import json
import os
import re
import shlex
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


boundary, broker, homes, sessions = map(load, ("build_boundary", "build_broker", "build_home", "build_session"))
needs_landlock = pytest.mark.skipif(boundary.abi() < boundary.MIN_ABI, reason="this kernel has no Landlock ABI 3")


def run_git(*args, cwd):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=cwd, check=True,
                          capture_output=True, text=True).stdout


@pytest.fixture
def place(tmp_path):
    """A home with a GitHub login, a second repository, caches and Claude Code's files; a main checkout and
    the build checkout made from it the way the loop makes it."""
    home, root = tmp_path / "home", tmp_path / "home/repos/app"
    for folder in (".config/gh", ".claude/projects", ".claude/shell-snapshots", ".claude/session-env", ".claude/skills",
                   ".codex", ".cache/tmp", ".cache/uv", ".npm", "repos/other", "repos/app/scripts",
                   "claude-config/home", "claude-config/data/memory", ".config/git", ".cargo/bin"):
        (home / folder).mkdir(parents=True)
    (home / ".config/git/credentials").write_text("https://owner:canary@github.com\n")
    (home / ".config/git/config").write_text("[user]\n\tname = Owner\n")
    (home / ".cargo/credentials.toml").write_text("token = 'canary'\n")
    (home / ".config/gh/hosts.yml").write_text("oauth_token: canary-github\n")
    (home / ".claude/settings.json").write_text(json.dumps({
        "autoMemoryDirectory": str(home / "claude-config/data/memory"), "model": "opus",
        "env": {"CLAUDE_CODE_TMPDIR": str(home / ".cache/claude-tmp"), "OTHER": "kept"}}))
    (home / ".claude/.credentials.json").write_text(json.dumps({
        "claudeAiOauth": {"accessToken": "a1", "refreshToken": "r1", "expiresAt": 1},
        "mcpOAuth": {"server": {"accessToken": "another login"}}}))
    (home / ".claude/shell-snapshots/snapshot-bash-1.sh").write_text("# sourced by the owner's next command\n")
    (home / ".claude/skills/note.md").write_text("a skill\n")
    (home / ".claude/CLAUDE.md").write_text("instructions\n")
    (home / "claude-config/data/memory/MEMORY.md").write_text("the owner's notes\n")
    (home / ".codex/auth.json").write_text("codex-login")
    (home / "repos/other/.env").write_text("OTHER=canary\n")
    (home / ".bashrc").write_text("# start-up\n")
    (home / ".cache/uv/tool.py").write_text("# the owner runs this later\n")
    (root / ".env").write_text("APP_SECRET=canary\n")
    (root / "scripts/build_serial.py").write_text("# the engine\n")
    run_git("init", "-q", "-b", "main", cwd=root)
    run_git("commit", "-q", "--allow-empty", "-m", "init", cwd=root)
    run_git("update-ref", "refs/remotes/origin/main", "HEAD", cwd=root)
    wt = root / ".claude/worktrees/build"
    wt.mkdir(parents=True)
    (boundary.space(home, root) / "tmp").mkdir(parents=True)
    confined((home, root, wt), ["/bin/sh", "-c", sessions.CLONE, "clone", str(root)])
    confined((home, root, wt), ["git", "checkout", "-q", "-B", "issue-7", "origin/main"])
    return home, root, wt


def confined(place, argv, rows=(), config=None, check=True):
    home, root, wt = place
    env = {"PATH": os.environ["PATH"], "HOME": str(home), "TMPDIR": str(boundary.space(home, root) / "tmp"),
           "GIT_CONFIG_GLOBAL": "/dev/null"}
    out = subprocess.run(boundary.command(boundary.plan(root, wt, home, config or {}, rows), argv), cwd=wt, env=env,
                         capture_output=True, text=True, timeout=60)
    assert not check or out.returncode == 0, out.stderr
    return out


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


def probe(place, paths, rows=(), config=None):
    out = confined(place, [sys.executable, "-c", PROBE, json.dumps(paths)], rows, config)
    return {name: tuple(value) for name, value in json.loads(out.stdout).items()}


NOTHING = (False, False)


@needs_landlock
def test_a_session_reaches_no_login_no_secret_and_nothing_the_owner_runs_or_reads_later(place):
    home, root, wt = place
    got = probe(place, {
        "github": str(home / ".config/gh/hosts.yml"), "other": str(home / "repos/other/.env"),
        "env": str(root / ".env"), "engine": str(root / "scripts/build_serial.py"),
        "startup": str(home / ".bashrc"), "codex": str(home / ".codex/auth.json"),
        "claude login": str(home / ".claude/.credentials.json"), "settings": str(home / ".claude/settings.json"),
        "snapshot": str(home / ".claude/shell-snapshots/snapshot-bash-1.sh"),
        "session env": str(home / ".claude/session-env/new.sh"), "transcripts": str(home / ".claude/projects/x.jsonl"),
        "memory": str(home / "claude-config/data/memory/MEMORY.md"), "cache": str(home / ".cache/uv/tool.py"),
        "temp": str(home / ".cache/tmp/x"), "npm": str(home / ".npm/x"),
        "git store": str(home / ".config/git/credentials"), "cargo": str(home / ".cargo/credentials.toml")})
    assert got == dict.fromkeys(got, NOTHING)
    assert probe(place, {"git settings": str(home / ".config/git/config")}) == {"git settings": (True, False)}


@needs_landlock
def test_a_session_writes_its_checkout_and_the_builds_own_caches_and_nothing_in_the_main_checkout(place):
    home, root, wt = place
    mine = boundary.space(home, root)
    got = probe(place, {"file": str(wt / "new.txt"), "own config": str(wt / ".git/config"),
                        "own temp": str(mine / "tmp/x"), "config": str(root / ".git/config"),
                        "hook": str(root / ".git/hooks/pre-push"), "ref": str(root / ".git/refs/heads/planted"),
                        "log": str(root / ".git/logs/HEAD"), "object": str(root / ".git/objects/planted"),
                        "packed": str(root / ".git/packed-refs")})
    assert got["file"] == got["own config"] == got["own temp"] == (True, True)
    assert got["config"] == got["log"] == (True, False)             # readable, as git needs, never writable
    assert got["hook"] == got["ref"] == got["object"] == got["packed"] == NOTHING    # could not be created
    confined(place, ["git", "-c", "user.name=t", "-c", "user.email=t@e.com", "commit", "-q", "--allow-empty", "-m", "x"])
    assert run_git("log", "--oneline", cwd=root).count("\n") == 1   # the commit is the checkout's alone


@needs_landlock
def test_no_rule_follows_a_link_a_session_left_behind(place):
    """A session replaces its own temp folder and cache with links to the home folder and to the main
    checkout's .git. The next command inside the boundary reaches exactly what the first one did."""
    home, root, wt = place
    mine = boundary.space(home, root)
    confined(place, ["/bin/sh", "-c", f"mv {mine}/tmp {mine}/old && ln -s {home} {mine}/tmp && "
                                      f"ln -s {root}/.git {mine}/cache && ln -s {home}/.config {wt}/config"])
    got = probe(place, {"login": str(mine / "tmp/.config/gh/hosts.yml"), "again": str(wt / "config/gh/hosts.yml"),
                        "git config": str(mine / "cache/config"), "startup": str(mine / "tmp/.bashrc")})
    assert got == {"login": NOTHING, "again": NOTHING, "git config": (True, False), "startup": NOTHING}
    assert "canary" in (home / ".config/gh/hosts.yml").read_text() and (home / ".bashrc").read_text() == "# start-up\n"


def test_a_rule_below_a_writable_folder_is_left_out():
    rows = [("/usr", "ro"), ("/home/o/.cache/build", "rw"), ("/home/o/.cache/build/tmp", "rw"),
            ("/home/o/.cache/build/tools", "ro"), ("/home/o/repo/wt", "rw"), ("/home/o/repo/wt-data", "ro"),
            ("/usr", "ro")]
    assert boundary.settle(rows) == [("/usr", "ro"), ("/home/o/.cache/build", "rw"), ("/home/o/repo/wt", "rw"),
                                     ("/home/o/repo/wt-data", "ro")]
    home, root = Path("/home/o"), Path("/home/o/repos/app")
    planned = dict(boundary.plan(root, root / ".claude/worktrees/build", home,
                                 {"boundary_write": [str(root / ".claude/worktrees/build/data"), "/srv/data"],
                                  "boundary_read": [str(home / ".cache/claude-build/app/tools")]}))
    assert planned["/srv/data"] == "rw" and planned[str(root / ".git")] == "ro"
    assert not [path for path in planned if path.endswith(("/data", "/tools")) and path != "/srv/data"]
    assert str(home / ".cache") not in planned and str(home / ".npm") not in planned and str(home / ".claude") not in planned


@needs_landlock
def test_extra_paths_come_from_the_build_block_only(place, tmp_path):
    home, root, wt = place
    data = tmp_path / "data"
    data.mkdir()
    (data / "a.csv").write_text("1\n")
    assert probe(place, {"data": str(data / "a.csv")}) == {"data": NOTHING}
    assert probe(place, {"data": str(data / "a.csv")}, config={"boundary_read": [str(data)]}) == {"data": (True, False)}
    assert probe(place, {"data": str(data / "a.csv")}, config={"boundary_write": [str(data)]}) == {"data": (True, True)}
    with pytest.raises(ValueError, match="absolute"):
        boundary.plan(root, wt, home, {"boundary_read": ["relative/path"]})


@needs_landlock
def test_a_session_cannot_signal_the_loop(place):
    out = confined(place, [sys.executable, "-c", f"""
import os
try:
    os.kill({os.getpid()}, 0)
    print("reached")
except PermissionError:
    print("refused")
"""])
    assert out.stdout.strip() == ("refused" if boundary.abi() >= 6 else "reached")


# ---- the provider's folder of one session

def test_a_session_gets_a_folder_of_its_own_with_the_owners_instructions_and_only_its_providers_token(place):
    home, root, wt = place
    temp = boundary.space(home, root) / "claude-tmp"
    with homes.Home(root / ".build/home", home, temp=temp) as mine:
        names = {entry.name: entry for entry in mine.path.iterdir()}
        assert set(names) == {"CLAUDE.md", "skills", "settings.json", ".credentials.json"}
        assert names["skills"].is_symlink() and (names["skills"] / "note.md").read_text() == "a skill\n"
        settings = json.loads(names["settings.json"].read_text())
        assert settings == {"model": "opus", "env": {"CLAUDE_CODE_TMPDIR": str(temp), "OTHER": "kept"}}
        assert json.loads(names[".credentials.json"].read_text()) == {
            "claudeAiOauth": {"accessToken": "a1", "refreshToken": "r1", "expiresAt": 1}}
        assert mine.env() == {"CLAUDE_CONFIG_DIR": str(mine.path)}
        rows = dict(mine.rows())
        assert rows[str(mine.path)] == "rw" and rows[str(home / ".claude/skills")] == "ro"
        assert not {str(home / ".claude"), str(home / ".claude/settings.json"),
                    str(home / ".claude/.credentials.json")} & set(rows)
        kept = mine.path
    assert not kept.exists() and not list((root / ".build/home").iterdir())


def test_a_renewed_login_is_carried_over_in_both_directions_and_never_through_a_link(place):
    home, root, wt = place
    owner = home / ".claude/.credentials.json"
    with homes.Home(root / ".build/home", home, interval=3600) as mine:
        session = mine.path / ".credentials.json"
        renewed = {"claudeAiOauth": {"accessToken": "a2", "refreshToken": "r2", "expiresAt": 2}, "extra": "ignored"}
        session.unlink()                                         # Claude Code replaces the file
        session.write_text(json.dumps(renewed))
        mine.sync()
        now = json.loads(owner.read_text())
        assert now["claudeAiOauth"]["refreshToken"] == "r2" and "extra" not in now
        assert now["mcpOAuth"] == {"server": {"accessToken": "another login"}}      # the owner's other logins stay
        now["claudeAiOauth"] = {"accessToken": "a3", "refreshToken": "r3", "expiresAt": 3}
        owner.write_text(json.dumps(now))                         # the owner's own session renewed it
        mine.sync()
        assert json.loads(session.read_text()) == {"claudeAiOauth": now["claudeAiOauth"]}
        session.unlink()                                         # what a session might try: a link to another login
        session.symlink_to(home / ".config/gh/hosts.yml")
        mine.sync()
        session.unlink()
        session.symlink_to(home / "elsewhere.json")
        (home / "elsewhere.json").write_text(json.dumps({"claudeAiOauth": {"accessToken": "planted"}}))
        mine.sync()
        session.unlink()
        session.write_text("not json")
        mine.sync()
        assert json.loads(owner.read_text())["claudeAiOauth"]["refreshToken"] == "r3"
        assert "canary" in (home / ".config/gh/hosts.yml").read_text()
    assert json.loads(owner.read_text())["claudeAiOauth"]["refreshToken"] == "r3"


@needs_landlock
def test_inside_its_folder_a_session_runs_and_the_owners_claude_folder_stays_as_it_was(place):
    home, root, wt = place
    with homes.Home(root / ".build/home", home) as mine:
        got = probe(place, {"state": str(mine.path / "shell-snapshots.sh"), "own settings": str(mine.path / "settings.json"),
                            "skill": str(home / ".claude/skills/note.md"), "through link": str(mine.path / "skills/new.md"),
                            "owner settings": str(home / ".claude/settings.json"),
                            "snapshot": str(home / ".claude/shell-snapshots/snapshot-bash-1.sh")}, rows=mine.rows())
    assert got["state"] == got["own settings"] == (True, True)
    assert got["skill"] == (True, False) and got["through link"] == NOTHING
    assert got["owner settings"] == got["snapshot"] == NOTHING
    assert (home / ".claude/shell-snapshots/snapshot-bash-1.sh").read_text() == "# sourced by the owner's next command\n"


# ---- the GitHub filter

REPO = "sekond/app"


def policy(role, pr=None, protected=(7, 8)):
    return broker.Policy(REPO, "main", 7, role, pr=pr, protected=protected, pr_number=lambda: 31)


def copy(path):
    """What the loop does with a file whose text came along: its own copy, never the session's path."""
    return f"/loop/copy-of-{Path(path).name}"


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
               "issue comment 12 --body-file -",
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
         f"api -X POST repos/{REPO}/pulls/31/reviews -f event=APPROVE -f body=x",
         f"api -X POST repos/{REPO}/pulls/31/reviews?event=APPROVE -f body=x",
         f"api -X PATCH repos/{REPO}/issues/31?state=closed -F milestone=4"]


@pytest.mark.parametrize("call", WORKER_OK)
def test_the_worker_writes_only_its_issue_and_its_pull_request(call):
    assert policy("worker").gh(call.split(), copy)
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
    assert policy("reviewer", pr=31).gh(call.split(), copy)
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


LOGIN = "/home/o/.config/gh/hosts.yml"


@pytest.mark.parametrize("role, call", [
    ("worker", f"issue comment 7 --body-file {LOGIN}"), ("worker", f"issue comment 7 --body-file={LOGIN}"),
    ("worker", f"issue comment 7 -F {LOGIN}"), ("worker", f"pr edit 31 --body-file={LOGIN}"),
    ("worker", f"pr create --base main --head issue-7 --title T -F {LOGIN}"),
    ("worker", f"pr comment 31 --body-file {LOGIN}"),
    ("reviewer", f"issue create --title x --body-file={LOGIN}"), ("reviewer", f"issue edit 12 -F {LOGIN}"),
    ("reviewer", f"api -X POST repos/{REPO}/pulls/31/reviews -f event=COMMENT --field=body=@{LOGIN}"),
    ("reviewer", f"api -X POST repos/{REPO}/pulls/31/reviews -f event=COMMENT -F body=@{LOGIN}"),
    ("reviewer", f"api -X GET repos/{REPO}/issues -F q=@{LOGIN}"),
])
def test_no_spelling_of_a_file_argument_makes_the_loop_open_a_sessions_path(role, call):
    """Finding 1 of the review of #381: a path that the session's side did not replace with text reached
    the loop's gh as it was. Now the loop refuses a file without text, and with text passes only its copy."""
    with pytest.raises(broker.Denied, match="file"):
        policy(role, pr=31).gh(call.split())
    argv = policy(role, pr=31).gh(call.split(), copy)
    assert LOGIN not in " ".join(argv) and "copy-of-hosts.yml" in " ".join(argv)
    assert not [word for word in argv if word.startswith("--") and "=" in word]     # one spelling: `--name value`
    raw = f"api -X POST repos/{REPO}/pulls/31/reviews -f body=@{LOGIN}".split()     # a raw field is text, not a file
    assert f"body=@{LOGIN}" in policy("reviewer", pr=31).gh(raw)


# The commands the skills and the advisor's prompt tell a session to run, as written there (N=7, its PR 31, a
# follow-up 12). A refusal here would first show in a real build, as a session that cannot do its job.
SKILLS = Path(__file__).resolve().parents[1] / "templates"
JQ_LABELS = '[.labels[].name] | map(select(. as $l | ["bug","feature"] | index($l))) | join(",")'
AS_WRITTEN = {
    "worker": [
        "gh issue view 7 --comments", "gh issue comment 7 --body 'the plan'", "gh issue comment 7 --body-file plan.md",
        "gh issue edit 7 --add-label blocked --remove-label in-progress", "gh issue edit 7 --add-label no-changelog",
        f"gh issue view 7 --json labels -q '{JQ_LABELS}'",
        "gh pr create --base main --head issue-7 --draft --title 'Add x' --body-file .git/pr-body.md --label feature",
        "gh pr create --base main --head issue-7 --title 'Add x' --body-file .git/pr-body.md",
        "gh pr ready issue-7", "gh pr checks issue-7 --watch --fail-fast",
        "git push -u origin issue-7", "git fetch origin",
    ],
    "reviewer": [
        "gh pr view 31 --json number,title,body,headRefName,headRefOid,baseRefName,baseRefOid,isDraft,labels",
        "gh pr view 31 --json body -q .body", "gh issue view 7 --json title,body,labels,milestone,comments",
        "gh issue view 7 --json milestone -q .milestone.title",
        f"""gh api repos/{REPO}/milestones?state=all --paginate -q '.[] | select(.title=="M1") | .number'""",
        f"gh api -X PATCH repos/{REPO}/issues/31 -F milestone=4",
        "gh pr view 31 --json number,baseRefName,baseRefOid,headRefOid,state,isDraft "
        "-q '[.number,.baseRefName,.baseRefOid,.headRefOid,.state,.isDraft] | @tsv'",
        "gh pr checks 31 --watch --fail-fast", "gh pr diff 31", "gh pr edit 31 --add-label design",
        """gh issue list --state open --search '"From the review of PR #31" in:body' --json number,title,labels""",
        "gh issue view 12 --json labels -q '.labels[].name'", "gh issue edit 12 --body-file -",
        "gh issue comment 12 --body 'one more point'", "gh pr view 31 --json milestone -q .milestone.title",
        f"gh api repos/{REPO}/milestones -q '.[].title' --paginate",
        f"gh api repos/{REPO}/milestones -f title=polish -f description='Non-blocking review findings, built after.'",
        "gh issue create --milestone polish --title 'Tidy x' --label bug,P3,area,ready --body 'From the review of PR #31'",
        f"gh api -X POST repos/{REPO}/pulls/31/reviews -f event=COMMENT -f commit_id=abc -F body=@review.md --jq .id",
        "git fetch origin",
    ],
    "advisor": ["gh issue view 7 --comments", "gh issue comment 7 --body '[answer] CSV'"],
}


@pytest.mark.parametrize("role, line", [(role, line) for role, lines in AS_WRITTEN.items() for line in lines])
def test_what_the_skills_tell_a_session_to_run_is_on_its_list(role, line):
    tool, *args = shlex.split(line)
    mine = policy(role, pr=31 if role == "reviewer" else None)
    assert mine.gh(args, copy) if tool == "gh" else mine.git(args[0], args[1:])


def test_every_gh_command_a_skill_names_is_in_that_table():
    """A new command in a skill fails here until it is added above, where the list is asked about it."""
    def kinds(text):
        return set(re.findall(r"\bgh (issue|pr|run|label|release|workflow|repo|secret) ([a-z]+)", text)) \
            | {("api", verb or "GET") for verb in re.findall(r"\bgh api (?:-X ([A-Z]+))?", text)}
    for role, source in (("worker", ".claude/skills/issue/SKILL.md"), ("reviewer", ".claude/skills/review/SKILL.md"),
                         ("advisor", "scripts/build_advisor.py")):
        named = kinds((SKILLS / source).read_text())
        assert named and named <= kinds("\n".join(AS_WRITTEN[role])), (role, named - kinds("\n".join(AS_WRITTEN[role])))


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
        assert policy(role).git("fetch", ["origin"]) == policy(role).git("fetch", ["-q", "--prune"]) == ("fetch",)
        assert policy(role).git("fetch", ["origin", "main", "issue-7"]) == ("fetch", "main", "issue-7")
        for args in (["upstream"], ["origin", "+refs/heads/*:refs/x/*"], ["--all"], ["origin", "../x"],
                     ["--upload-pack=sh", "origin"]):
            with pytest.raises(broker.Denied):
                policy(role).git("fetch", args)
    with pytest.raises(broker.Denied):
        worker.git("pull", [])


def test_the_session_side_finds_gits_subcommand_behind_its_options():
    assert broker.git_subcommand(["-C", "x", "-c", "a=b", "push", "-u", "origin", "issue-7"]) == \
        ("push", ["-u", "origin", "issue-7"])
    assert broker.git_subcommand(["--no-pager", "log", "-1"]) == ("log", ["-1"])
    assert broker.git_subcommand(["--version"]) == (None, [])


def test_a_call_travels_from_the_session_to_the_loop_and_back(tmp_path):
    """The installed gh and git, a real socket: files and stdin arrive as text, never as paths the loop opens.
    After a push or a fetch through the loop the checkout mirrors the main checkout's view of GitHub."""
    seen = []

    def run_gh(argv, stdin):
        body = Path(argv[argv.index("--body-file") + 1]) if "--body-file" in argv else None
        seen.append((argv[:3], body.read_text() if body and str(body) != "-" else None, stdin))
        return 0, "ran\n", ""

    main, work = tmp_path / "main", tmp_path / "work"
    main.mkdir()
    run_git("init", "-q", "-b", "main", cwd=main)
    run_git("commit", "-q", "--allow-empty", "-m", "init", cwd=main)
    run_git("update-ref", "refs/remotes/origin/main", "HEAD", cwd=main)
    work.mkdir()
    subprocess.run(["/bin/sh", "-c", sessions.CLONE, "clone", str(main)], cwd=work, check=True, capture_output=True)
    run_git("checkout", "-q", "-B", "issue-7", "origin/main", cwd=work)

    def push(n):                                   # GitHub has the branch now, and so has the main checkout
        run_git("update-ref", f"refs/remotes/origin/issue-{n}", "refs/remotes/origin/main", cwd=main)
        return 0, "", f"pushed {n}\n"

    shim = broker.install(tmp_path / "deep" / ("x" * 60) / ("y" * 60) / "shim")     # longer than a socket path
    address = shim / "broker.sock"
    secret = tmp_path / "hosts.yml"
    secret.write_text("the loop must never read this for a session")
    (work / "body.md").write_text("the plan")
    env = {"PATH": f"{shim}:{os.environ['PATH']}", "SHIP_KIT_BROKER": str(address), "HOME": str(tmp_path)}
    with broker.Broker(address, policy("worker"), run_gh, push, lambda: (0, "", ""), tmp_path / "scratch") as served:
        def call(*argv, stdin=None):
            return subprocess.run(list(argv), cwd=work, env=env, input=stdin, capture_output=True, text=True,
                                  timeout=30)

        def raw(request):                          # what a session can send without the installed gh
            import socket
            with socket.socket(socket.AF_UNIX) as link:
                broker.short(address, link.connect)
                link.sendall(json.dumps(request).encode())
                link.shutdown(socket.SHUT_WR)
                return json.loads(b"".join(iter(lambda: link.recv(65536), b"")).decode())
        ok = call("gh", "issue", "comment", "7", "--body-file", "body.md")
        joined = call("gh", "issue", "comment", "7", "--body-file=body.md")
        piped = call("gh", "issue", "comment", "7", "--body-file", "-", stdin="from stdin")
        refused = call("gh", "pr", "merge", "31", "--squash")
        bare = raw({"tool": "gh", "args": ["issue", "comment", "7", f"--body-file={secret}"], "files": {}})
        other = raw({"tool": "gh", "args": ["issue", "comment", "7", "--body-file", str(secret)],
                     "files": {"body.md": "text for another name"}})
        pushed = call("git", "push", "-u", "origin", "issue-7")
        forced = call("git", "push", "--force", "origin", "issue-7")
        fetched = call("git", "fetch", "origin", "main")
        elsewhere = call("git", "fetch", "upstream")
        local = call("git", "--version")
    assert (ok.returncode, ok.stdout) == (0, "ran\n") and seen[0] == (["issue", "comment", "7"], "the plan", None)
    assert joined.returncode == 0 and seen[1] == seen[0]
    assert seen[2] == (["issue", "comment", "7"], None, "from stdin")
    assert refused.returncode == 1 and "not available in a build session" in refused.stderr
    assert bare["code"] == other["code"] == 1 and "opens no file for a session" in bare["err"] + other["err"]
    assert len(seen) == 3                          # neither raw request reached gh
    assert pushed.returncode == 0 and "pushed 7" in pushed.stderr
    assert run_git("rev-parse", "origin/issue-7", cwd=work) == run_git("rev-parse", "HEAD", cwd=work)
    assert run_git("rev-parse", "--abbrev-ref", "issue-7@{upstream}", cwd=work).strip() == "origin/issue-7"
    assert forced.returncode == 1 and "--force" in forced.stderr
    assert fetched.returncode == 0 and elsewhere.returncode == 1 and "git fetch origin" in elsewhere.stderr
    assert local.returncode == 0 and local.stdout.startswith("git version")
    assert [result for _, _, result in served.calls] == [0, 0, 0, "denied", "denied", "denied", 0, "denied", 0, "denied"]
    assert not list((tmp_path / "scratch").iterdir())           # the loop's copies are gone
