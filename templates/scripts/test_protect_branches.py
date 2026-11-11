"""The branch guard's contract: what it must refuse, and what it must let through.

`.claude/hooks/protect-branches.sh` is the only thing standing between a long session
and a commit on @@PROTECTED_CODE@@, so it has to fail closed. But it used to apply
both of its checks to the WHOLE command string rather than to the `git push` inside it,
and in a compound command a flag belonging to a different program was read as part of
the push — `gh workflow run ... -f slugs=x` looked like `--force`, and
`gh pr create --base main` looked like a push to main. Both refused safe work.

So the allow cases below matter as much as the block cases: a guard that cries wolf gets
worked around, and a worked-around guard protects nothing.

The block cases have a second job, and it is the reason they are not redundant: they are
the only thing here that catches a hook which has stopped running at all. An inert guard —
one whose payload parsing failed, or whose `python3` is a Store alias stub that exits
non-zero — returns 0 for every input, and so passes every must-allow case with flying
colours. Only a case that insists on exit 2 tells the two apart. Do not trim them.

The third group is about WHICH repository a commit lands in. The guard used to read HEAD
from its own cwd, so `git -C /elsewhere commit` and `cd /elsewhere && git commit` were
both judged against the session's own repo — and a session on a feature branch, the
ordinary state of a worktree, could commit onto a sibling checkout's main with
the guard's blessing.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parent.parent / ".claude" / "hooks" / "protect-branches.sh"

# A `git commit` in the command makes the hook look at the CURRENT branch, so every case
# runs inside a throwaway repo whose branch the test chooses.
SAFE_BRANCH = "issue-1"


def _bash() -> str:
    exe = shutil.which("bash")
    if not exe:  # pragma: no cover - CI and dev machines both have bash
        pytest.skip("bash not available")
    return exe


@pytest.fixture(scope="module")
def repo_on_safe_branch(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _make_repo(tmp_path_factory.mktemp("safe"), SAFE_BRANCH)


@pytest.fixture(scope="module")
def repo_on_protected_branch(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _make_repo(tmp_path_factory.mktemp("protected"), "main")


def _elsewhere(repo: Path) -> str:
    """The path as it has to appear inside a shell command: forward slashes, so a Windows
    path does not arrive as a string of escape sequences."""
    return repo.as_posix()


def _make_repo(path: Path, branch: str) -> Path:
    run = lambda *a: subprocess.run(a, cwd=path, check=True, capture_output=True)
    run("git", "init", "-q", "-b", branch)
    run("git", "config", "user.email", "t@example.com")
    run("git", "config", "user.name", "t")
    (path / "f.txt").write_text("x", encoding="utf-8")
    run("git", "add", "f.txt")
    run("git", "commit", "-qm", "init")
    return path


def _verdict(command: str, cwd: Path) -> int:
    """Exit code the hook returns for `command`. 0 allows, 2 blocks."""
    payload = json.dumps({"tool_input": {"command": command}})
    proc = subprocess.run(
        [_bash(), str(HOOK)],
        input=payload,
        capture_output=True,
        text=True,
        cwd=cwd,
    )
    assert proc.returncode in (0, 2), f"unexpected exit {proc.returncode}: {proc.stderr}"
    return proc.returncode


# --- Must be allowed ---------------------------------------------------------
# Both of these were refused in the field, during #219/#220/#223.

ALLOWED = [
    "git push origin issue-1:refs/heads/issue-1",
    "git update-ref refs/heads/issue-1 HEAD",
    'bash -c "git status"',
    "echo $PATH push main",
    pytest.param(
        'git commit -m "msg" && git push -q origin issue-219 && '
        "gh workflow run assistant-answers.yml --ref issue-219 -f slugs=uk-regional -f rpm=12",
        id="gh-workflow-run--f-is-not-a-force-push",
    ),
    pytest.param(
        "git push -q -u origin release-1.6.0 && "
        'gh pr create --base main --title "[release] v1.6.0"',
        id="gh-pr-create---base-is-not-a-push-target",
    ),
    pytest.param(
        "git push -u origin issue-42",
        id="plain-push-to-a-feature-branch",
    ),
    pytest.param(
        'git commit -m "wip"',
        id="commit-off-a-protected-branch",
    ),
    pytest.param(
        "gh pr merge 12 --squash && git fetch origin",
        id="no-push-at-all",
    ),
    pytest.param(
        "git push origin issue-7 | tee push.log",
        id="pipe-into-another-command",
    ),
    pytest.param(
        # The word appears, but not as a push target.
        "git push origin issue-maintenance",
        id="branch-name-merely-containing-the-protected-name",
    ),
    pytest.param(
        # After the subcommand, -C means "reuse this commit's message" — not a repo path.
        "git commit -C HEAD --no-edit",
        id="commit--C-is-a-message-source-not-a-path",
    ),
]


@pytest.mark.parametrize("command", ALLOWED)
def test_safe_commands_are_allowed(command: str, repo_on_safe_branch: Path) -> None:
    assert _verdict(command, repo_on_safe_branch) == 0, f"wrongly blocked: {command}"


# --- Must be blocked ---------------------------------------------------------

BLOCKED = [
    '/bin/bash -c "git push origin main"',
    'bash -e -c "git push origin main"',
    "git push origin HEAD:refs/heads/main",
    "git push origin issue-1:refs/heads/main",
    "git push origin refs/heads/main",
    "git push origin +issue-1",
    'bash -c "git push origin main"',
    "sh -c 'git push origin main'",
    "(git push origin main)",
    "G=git; $G push origin main",
    "git update-ref refs/heads/main HEAD",
    "git update-ref -m x main HEAD",
    pytest.param("git push --force origin main", id="force-to-protected"),
    pytest.param("git push -f origin issue-1", id="force-to-a-feature-branch"),
    pytest.param("git push --force-with-lease origin issue-1", id="force-with-lease"),
    pytest.param("git push origin main", id="direct-push"),
    pytest.param("git push -u origin HEAD:main", id="refspec-HEAD-colon"),
    pytest.param("git push origin main:main", id="refspec-both-sides"),
    pytest.param(
        'git commit -m "x" && git push origin main',
        id="direct-push-in-a-compound-command",
    ),
    # Neither of these contains the literal string "git push", which is all the guard
    # used to look for — so both went through unjudged.
    pytest.param("git -C . push origin main", id="global--C-does-not-hide-a-push"),
    pytest.param(
        "git -c core.abbrev=8 push origin main",
        id="global--c-does-not-hide-a-push",
    ),
]


@pytest.mark.parametrize("command", BLOCKED)
def test_dangerous_commands_are_blocked(command: str, repo_on_safe_branch: Path) -> None:
    assert _verdict(command, repo_on_safe_branch) == 2, f"wrongly allowed: {command}"


def test_commit_on_a_protected_branch_is_blocked(repo_on_protected_branch: Path) -> None:
    assert _verdict('git commit -m "x"', repo_on_protected_branch) == 2


# --- Which repository the commit lands in ------------------------------------
# A session in one repo can commit into another, and a worktree under
# .claude/worktrees/ makes that ordinary rather than exotic. The branch that decides the
# verdict has to be the target repo's, not the session's.


def test_dash_C_commit_onto_a_protected_branch_is_blocked(
    repo_on_safe_branch: Path, repo_on_protected_branch: Path
) -> None:
    command = f'git -C {_elsewhere(repo_on_protected_branch)} commit -m "x"'
    assert _verdict(command, repo_on_safe_branch) == 2, "wrongly allowed: main"


def test_dash_C_commit_onto_a_feature_branch_is_allowed(
    repo_on_safe_branch: Path, repo_on_protected_branch: Path
) -> None:
    # Quoted, because a real path can contain a space and the guard has to survive one.
    command = f'git -C "{_elsewhere(repo_on_safe_branch)}" commit -m "x"'
    assert _verdict(command, repo_on_protected_branch) == 0, "wrongly blocked"


def test_cd_then_commit_is_judged_where_it_lands(
    repo_on_safe_branch: Path, repo_on_protected_branch: Path
) -> None:
    """The hook runs before the `cd`, so the session's own cwd says nothing about this."""
    into_protected = f'cd {_elsewhere(repo_on_protected_branch)} && git commit -m "x"'
    into_feature = f'cd {_elsewhere(repo_on_safe_branch)} && git commit -m "x"'
    assert _verdict(into_protected, repo_on_safe_branch) == 2, "wrongly allowed"
    assert _verdict(into_feature, repo_on_protected_branch) == 0, "wrongly blocked"


def test_a_commit_in_a_subshell_is_judged_where_it_lands(
    repo_on_safe_branch: Path, repo_on_protected_branch: Path
) -> None:
    for cmd in (f"(git -C {_elsewhere(repo_on_protected_branch)} commit -m x)",
                f"(cd {_elsewhere(repo_on_protected_branch)} && git commit -m x)"):
        assert _verdict(cmd, repo_on_safe_branch) == 2, cmd


def test_a_cd_inside_a_subshell_does_not_carry_over(
    repo_on_safe_branch: Path, repo_on_protected_branch: Path
) -> None:
    safe, protected = _elsewhere(repo_on_safe_branch), _elsewhere(repo_on_protected_branch)
    for cmd in (f"(cd {safe} && true) && git commit -m x",
                f"X=$(cd {safe} && pwd) && git commit -m x",
                f"(cd {safe}; ls); git commit -m x",
                f"(cd {safe} && true) >/dev/null && git commit -m x",
                f"(cd {safe} && make) 2>&1 | tail -5; git commit -m x"):
        assert _verdict(cmd, repo_on_protected_branch) == 2, cmd
    assert _verdict(f"(cd {protected} && V=$(cat f.txt) && git commit -m v)", repo_on_safe_branch) == 2
    assert _verdict('git commit -m "fix (#5)"', repo_on_safe_branch) == 0
    assert _verdict(f"(cd {protected} && true) && git commit -m x", repo_on_safe_branch) == 0


def test_every_commit_in_a_compound_command_is_judged(
    repo_on_safe_branch: Path, repo_on_protected_branch: Path
) -> None:
    command = (
        f'git -C {_elsewhere(repo_on_safe_branch)} commit -m a && '
        f'git -C {_elsewhere(repo_on_protected_branch)} commit -m b'
    )
    assert _verdict(command, repo_on_safe_branch) == 2, "the second commit was not judged"


# --- The guard has to be audibly alive ---------------------------------------


def test_an_unparseable_payload_is_announced(repo_on_safe_branch: Path) -> None:
    """Failing open is right — a hook that cannot read its input must not block unrelated
    Bash calls. Failing open in SILENCE is what let sekond's copy sit inert for months,
    allowing a direct push to main and a force push with nothing to notice."""
    proc = subprocess.run(
        [_bash(), str(HOOK)],
        input="not json at all",
        capture_output=True,
        text=True,
        cwd=repo_on_safe_branch,
    )
    assert proc.returncode == 0, "an unreadable payload must not block the call"
    assert "protect-branches" in proc.stderr, "the hook went inert without saying so"


def test_a_blocked_command_says_why(repo_on_safe_branch: Path) -> None:
    """The message is the whole point: the hook has to tell the session what to do next."""
    payload = json.dumps({"tool_input": {"command": "git push origin main"}})
    proc = subprocess.run(
        [_bash(), str(HOOK)],
        input=payload,
        capture_output=True,
        text=True,
        cwd=repo_on_safe_branch,
    )
    assert proc.returncode == 2
    assert "protected branch" in proc.stderr


# --- The guard has to run from wherever the session is -----------------------
# settings.json used to name the hook by a RELATIVE path, and Claude Code runs a hook in
# the Bash tool's current directory. After a `cd` into a sibling worktree or a deploy
# checkout the command failed with exit 127, which Claude Code treats as non-blocking, so
# the guard was off for exactly the sessions most likely to be somewhere unexpected
# (51 failures in 50 sessions, sbrain-workspace#20). These run the command settings.json
# really holds, the way Claude Code runs it, from a cwd outside this repository.

REPO_ROOT = HOOK.parent.parent.parent


def _settings_hook_command() -> str:
    settings = json.loads((REPO_ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    commands = [
        h.get("command", "")
        for m in settings.get("hooks", {}).get("PreToolUse", [])
        for h in m.get("hooks", [])
        if "protect-branches.sh" in h.get("command", "")
    ]
    assert len(commands) == 1, f"expected one branch-guard hook in settings.json, found {commands}"
    return commands[0]


def _run_settings_hook(command: str, cwd: Path, project_dir: Path) -> subprocess.CompletedProcess:
    """Run the settings.json hook command through bash, as Claude Code does, with
    CLAUDE_PROJECT_DIR in the native path form (backslashes on Windows)."""
    return subprocess.run(
        [_bash(), "-c", _settings_hook_command()],
        input=json.dumps({"tool_input": {"command": command}}),
        capture_output=True,
        text=True,
        cwd=cwd,
        env={**os.environ, "CLAUDE_PROJECT_DIR": str(project_dir)},
    )


def test_settings_names_the_hook_by_absolute_path() -> None:
    assert "$CLAUDE_PROJECT_DIR/" in _settings_hook_command()


def test_a_commit_on_main_is_refused_from_a_cwd_outside_the_repo(repo_on_protected_branch: Path) -> None:
    """The failure in the field: the session has cd'd into another checkout that sits on
    main, and commits there."""
    proc = _run_settings_hook("git commit -m x", repo_on_protected_branch, REPO_ROOT)
    assert proc.returncode == 2, f"exit {proc.returncode}: {proc.stderr}"
    assert "protected branch" in proc.stderr


def test_a_commit_on_a_feature_branch_is_allowed_from_a_cwd_outside_the_repo(repo_on_safe_branch: Path) -> None:
    proc = _run_settings_hook("git commit -m x", repo_on_safe_branch, REPO_ROOT)
    assert proc.returncode == 0, f"exit {proc.returncode}: {proc.stderr}"


def test_a_missing_guard_refuses_commit_and_push(repo_on_safe_branch: Path, tmp_path: Path) -> None:
    """Fail closed for the two things the guard exists to judge. With no script there is
    no way to tell a safe commit from one on main, and exit 127 used to wave
    both through without a word."""
    for command in ("git commit -m x", "git push origin issue-1"):
        proc = _run_settings_hook(command, repo_on_safe_branch, tmp_path)
        assert proc.returncode == 2, f"{command!r} went through with the guard missing"
        assert "branch guard is missing" in proc.stderr


def test_a_missing_guard_lets_other_commands_through_and_says_so(repo_on_safe_branch: Path, tmp_path: Path) -> None:
    """Fail open for everything else, or the session cannot run the checkout that brings
    the script back."""
    proc = _run_settings_hook("git status && ls", repo_on_safe_branch, tmp_path)
    assert proc.returncode == 0, f"exit {proc.returncode}: {proc.stderr}"
    assert "not found" in proc.stderr
