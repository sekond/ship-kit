"""bin/kit-status (#283): is a repository on the current ship-kit, and what brings it there. Changes nothing.

Real git: the kit is a local clone of this checkout with a bare origin, the product repository is rendered by
that kit's sync.py and has a bare origin of its own. No network.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

KIT = Path(__file__).resolve().parent.parent
EXAMPLE = KIT / "tests" / "example.ship-kit.yml"
ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, env=ENV, check=True, capture_output=True, text=True).stdout


def kit_clone(tmp: Path) -> Path:
    """A kit checkout on main, clean, with a bare origin: the working tree of this branch, committed."""
    src = tmp / "src"
    shutil.copytree(KIT, src, ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache", ".build"))
    (src / "changes").mkdir(exist_ok=True)
    for f in (src / "changes").glob("*.md"):
        if f.name != "README.md":
            f.unlink()                            # a released kit: no pending fragments
    git(src, "init", "-q", "-b", "main")
    git(src, "add", "-A")
    git(src, "commit", "-q", "-m", "kit")
    git(tmp, "clone", "-q", "--bare", str(src), "kit-origin.git")
    git(tmp, "clone", "-q", str(tmp / "kit-origin.git"), "kit")
    return tmp / "kit"


def product(tmp: Path, kit: Path, name: str = "app") -> Path:
    repo = tmp / "repos" / name
    repo.mkdir(parents=True)
    shutil.copy(EXAMPLE, repo / ".ship-kit.yml")
    git(repo, "init", "-q", "-b", "main")
    subprocess.run([sys.executable, str(kit / "sync.py"), str(repo)], check=True, capture_output=True)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "kit")
    git(tmp, "clone", "-q", "--bare", str(repo), f"{name}-origin.git")
    git(repo, "remote", "add", "origin", str(tmp / f"{name}-origin.git"))
    git(repo, "fetch", "-q", "origin")
    git(repo, "branch", "-q", "-u", "origin/main")
    return repo


def snapshot(*repos: Path) -> list[str]:
    return [git(r, "rev-parse", "HEAD") + git(r, "status", "--porcelain") + git(r, "branch", "-a") for r in repos]


def status(kit: Path, repo: Path, *extra: str) -> subprocess.CompletedProcess:
    """kit-status, with the check that it changed nothing in the kit or the repository, in every case."""
    before = snapshot(kit, repo) if (repo / ".git").exists() else snapshot(kit)
    r = subprocess.run([sys.executable, str(kit / "bin" / "kit-status"), str(repo), *extra],
                       capture_output=True, text=True, env=ENV)
    assert (snapshot(kit, repo) if (repo / ".git").exists() else snapshot(kit)) == before, "kit-status changed something"
    return r


def make_stale(repo: Path) -> None:
    skill = repo / ".claude/skills/build/SKILL.md"
    skill.write_text(skill.read_text() + "\nan old line\n")
    git(repo, "commit", "-q", "-am", "an older kit")


def push_to_kit_origin(tmp: Path, name: str, text: str) -> None:
    other = tmp / f"other-{name.replace('/', '-')}"
    if not other.exists():
        git(tmp, "clone", "-q", str(tmp / "kit-origin.git"), other.name)
    git(other, "pull", "-q")
    (other / name).parent.mkdir(parents=True, exist_ok=True)
    (other / name).write_text(text)
    git(other, "add", "-A")
    git(other, "commit", "-q", "-m", f"add {name}")
    git(other, "push", "-q", "origin", "main")


@pytest.fixture
def setup(tmp_path: Path):
    kit = kit_clone(tmp_path)
    return tmp_path, kit, product(tmp_path, kit)


def test_a_current_repository_on_a_current_kit_needs_nothing(setup) -> None:
    _, kit, repo = setup
    r = status(kit, repo)
    assert r.returncode == 0, r.stdout
    assert "current with origin/main" in r.stdout and "its rendered files match the kit checkout" in r.stdout
    assert "next:" not in r.stdout


def test_a_stale_repository_names_kit_update_and_changes_nothing(setup) -> None:
    _, kit, repo = setup
    make_stale(repo)
    r = status(kit, repo)
    assert r.returncode == 1, r.stdout
    assert "differ from the kit checkout in 1 file(s): .claude/skills/build/SKILL.md" in r.stdout
    assert f"next: `{kit}/bin/kit-update app`" in r.stdout


def test_a_kit_checkout_behind_its_origin_is_reported(setup) -> None:
    tmp, kit, repo = setup
    push_to_kit_origin(tmp, "NOTE", "x\n")
    r = status(kit, repo)
    assert r.returncode == 1 and "1 commit(s) behind origin/main" in r.stdout, r.stdout
    assert f"next: `{kit}/bin/kit-update app`" in r.stdout
    assert git(kit, "rev-list", "--count", "HEAD..origin/main").strip() == "1", "fetched, not pulled"


@pytest.mark.parametrize("state,said", [("branch", "bin/kit-update would skip app: skipped: on chore/prd-x, not main"),
                                        ("dirty", "bin/kit-update would skip app: skipped: uncommitted changes")])
def test_a_repository_kit_update_would_skip_says_why(setup, state: str, said: str) -> None:
    _, kit, repo = setup
    make_stale(repo)
    if state == "branch":
        git(repo, "switch", "-q", "-c", "chore/prd-x")
    else:
        (repo / "README.md").write_text("local edit\n")
    r = status(kit, repo)
    assert r.returncode == 1 and said in r.stdout, r.stdout


def test_unreleased_fragments_point_to_the_release_first(setup) -> None:
    _, kit, repo = setup
    (kit / "changes" / "9-x.md").write_text("patch\nText.\n")
    git(kit, "add", "-A")
    git(kit, "commit", "-q", "-m", "a fragment")
    (repo / "CLAUDE.md").write_text((repo / "CLAUDE.md").read_text() + "\nold\n")
    git(repo, "commit", "-q", "-am", "older")
    r = status(kit, repo, "--no-fetch")
    assert r.returncode == 1, r.stdout
    assert "unreleased in the kit: 9-x.md" in r.stdout and "next: release the kit first" in r.stdout
    assert "not compared with origin (--no-fetch)" in r.stdout


def test_a_kit_checkout_on_another_branch_is_named(setup) -> None:
    _, kit, repo = setup
    git(kit, "switch", "-q", "-c", "feat/x")
    (repo / "CLAUDE.md").write_text((repo / "CLAUDE.md").read_text() + "\nold\n")
    git(repo, "commit", "-q", "-am", "older")
    r = status(kit, repo)
    assert r.returncode == 1 and "the kit checkout is on feat/x, has commits not on origin/main" in r.stdout, r.stdout
    assert "next: `" not in r.stdout.split("settle that")[0]


@pytest.mark.parametrize("how", ["branch", "ahead"])
def test_a_matching_repository_on_an_unsettled_kit_is_not_current(setup, how: str) -> None:
    """Exit 0 means current with origin; a repository that matches a kit branch or unpushed kit commits is not."""
    _, kit, repo = setup
    if how == "branch":
        git(kit, "switch", "-q", "-c", "feat/y")
    else:
        (kit / "LOCAL").write_text("y\n")
        git(kit, "add", "-A")
        git(kit, "commit", "-q", "-m", "local only")
    r = status(kit, repo)
    assert r.returncode == 1 and "settle that in" in r.stdout, r.stdout


def test_fragment_names_with_spaces_or_umlauts_on_origin_are_read_whole(setup) -> None:
    tmp, kit, repo = setup
    push_to_kit_origin(tmp, "changes/a b.md", "patch\nText.\n")
    push_to_kit_origin(tmp, "changes/\u00e4.md", "patch\nText.\n")
    r = status(kit, repo)
    assert "unreleased in the kit: a b.md, \u00e4.md" in r.stdout, r.stdout


def kit_update(kit: Path, repo: Path, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(kit / "bin" / "kit-update"), "--no-pull", "--root", str(repo.parent),
                           repo.name, *extra], capture_output=True, text=True, env=ENV)


@pytest.mark.parametrize("stale", [True, False])
def test_kit_update_never_commits_the_loops_worktree(setup, stale: bool) -> None:
    """The loop's untracked `.claude/worktrees/build` does not make kit-update skip a repository, and never goes
    out as a gitlink, whether the repository needs a sync or not (#284)."""
    tmp, kit, repo = setup
    if stale:
        make_stale(repo)
        git(repo, "push", "-q", "origin", "main")
    git(repo, "worktree", "add", "-q", ".claude/worktrees/build", "-b", "issue-1")
    r = kit_update(kit, repo)
    assert r.returncode == 0, r.stdout + r.stderr
    assert ("synced to" if stale else "up to date") in r.stdout, r.stdout
    assert git(repo, "ls-tree", "-r", "HEAD", ".claude/worktrees") == ""
    assert git(repo, "ls-tree", "-r", "origin/main", ".claude/worktrees") == ""
    assert status(kit, repo).returncode == 0


@pytest.mark.parametrize("stale", [True, False])
def test_kit_update_commits_no_other_worktree_or_stray_file_there_either(setup, stale: bool) -> None:
    """Claude Code's own session worktrees and stray files under `.claude/worktrees/` never go out (#288)."""
    _, kit, repo = setup
    if stale:
        make_stale(repo)
        git(repo, "push", "-q", "origin", "main")
    git(repo, "worktree", "add", "-q", ".claude/worktrees/build", "-b", "issue-1")
    git(repo, "worktree", "add", "-q", ".claude/worktrees/agent-x", "-b", "agent-x")
    (repo / ".claude/worktrees/stray").mkdir()
    (repo / ".claude/worktrees/stray/notes.md").write_text("scratch\n")
    r = kit_update(kit, repo)
    assert r.returncode == 0 and ("synced to" if stale else "up to date") in r.stdout, r.stdout + r.stderr
    assert git(repo, "ls-tree", "-r", "HEAD", ".claude/worktrees") == ""
    assert git(repo, "ls-tree", "-r", "origin/main", ".claude/worktrees") == ""


def test_tracked_work_under_the_worktrees_folder_still_counts(setup) -> None:
    _, kit, repo = setup
    (repo / ".claude/worktrees").mkdir(parents=True)
    (repo / ".claude/worktrees/notes.md").write_text("mine\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "a tracked note")
    make_stale(repo)
    (repo / ".claude/worktrees/notes.md").write_text("edited\n")
    r = kit_update(kit, repo, "--dry-run")
    assert "skipped: uncommitted changes" in r.stdout, r.stdout


def test_a_kit_main_with_commits_not_on_origin_is_not_sent_to_kit_update(setup) -> None:
    """kit-update pulls with --ff-only; a diverged kit main would fail it, and /build would ask again (#284)."""
    tmp, kit, repo = setup
    push_to_kit_origin(tmp, "NOTE", "x\n")
    (kit / "LOCAL").write_text("y\n")
    git(kit, "add", "-A")
    git(kit, "commit", "-q", "-m", "local only")
    r = status(kit, repo)
    assert r.returncode == 1 and "1 commit(s) not on origin/main, 1 behind it" in r.stdout, r.stdout
    assert "settle that in" in r.stdout and "--ff-only" in r.stdout


def test_a_fragment_merged_on_origin_counts_before_the_pull(setup) -> None:
    """kit-update pulls first and then refuses on fragments: kit-status reads origin's changes/ (#284)."""
    tmp, kit, repo = setup
    push_to_kit_origin(tmp, "changes/12-y.md", "patch\nText.\n")
    r = status(kit, repo)
    assert r.returncode == 1 and "unreleased in the kit: 12-y.md" in r.stdout, r.stdout
    assert "next: release the kit first" in r.stdout


def test_a_failed_fetch_recommends_nothing_and_exits_2_even_for_a_stale_repository(setup, tmp_path: Path) -> None:
    _, kit, repo = setup
    make_stale(repo)
    git(kit, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    r = status(kit, repo)
    assert r.returncode == 2 and "fetching origin failed" in r.stdout and "next:" not in r.stdout, r.stdout
    assert "differ from the kit checkout in 1 file(s)" in r.stdout


@pytest.mark.parametrize("case,said", [("running", "bin/kit-update would skip app: build running"),
                                       ("deploys", "bin/kit-update would skip app: skipped: build.allow_main_deploy is on")])
def test_kit_updates_other_reasons_to_skip_are_passed_on(setup, case: str, said: str) -> None:
    import fcntl
    _, kit, repo = setup
    if case == "deploys":
        (repo / ".ship-kit.yml").write_text((repo / ".ship-kit.yml").read_text().replace("build:\n", "build:\n  allow_main_deploy: true\n", 1))
        subprocess.run([sys.executable, str(kit / "sync.py"), str(repo)], check=True, capture_output=True)
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "deploys")
    make_stale(repo)
    lock = None
    if case == "running":
        (repo / ".build").mkdir(exist_ok=True)
        lock = open(repo / ".build" / "lock", "a")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        r = status(kit, repo)
    finally:
        if lock:
            lock.close()
    assert r.returncode == 1 and said in r.stdout, r.stdout


def test_a_broken_ship_kit_yml_cannot_be_told(setup) -> None:
    _, kit, repo = setup
    (repo / ".ship-kit.yml").write_text((repo / ".ship-kit.yml").read_text() + "\nbuild:\n  required_checks: tests\n")
    git(repo, "commit", "-q", "-am", "broken")
    r = status(kit, repo)
    assert r.returncode == 2 and "sync.py --check failed" in r.stdout, r.stdout


def test_a_path_inside_a_worktree_means_the_main_checkout(setup) -> None:
    _, kit, repo = setup
    make_stale(repo)
    git(repo, "worktree", "add", "-q", ".claude/worktrees/build", "-b", "issue-1")
    r = status(kit, repo / ".claude/worktrees/build")
    assert f"next: `{kit}/bin/kit-update app`" in r.stdout and "app: stamped" in r.stdout, r.stdout


def test_it_cannot_tell_without_a_ship_kit_yml_or_an_origin(setup, tmp_path: Path) -> None:
    _, kit, repo = setup
    plain = tmp_path / "plain"
    plain.mkdir()
    r = status(kit, plain)
    assert r.returncode == 2 and "no .ship-kit.yml" in r.stdout
    git(kit, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    r = status(kit, repo)
    assert r.returncode == 2 and "fetching origin failed" in r.stdout, r.stdout


def test_a_folder_name_is_looked_up_under_the_root(setup) -> None:
    tmp, kit, _ = setup
    r = subprocess.run([sys.executable, str(kit / "bin" / "kit-status"), "app", "--root", str(tmp / "repos")],
                       capture_output=True, text=True, env=ENV)
    assert r.returncode == 0 and "app: stamped" in r.stdout, r.stdout
