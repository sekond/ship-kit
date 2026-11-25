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


def status(kit: Path, repo: Path, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(kit / "bin" / "kit-status"), str(repo), *extra],
                          capture_output=True, text=True, env=ENV)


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
    skill = repo / ".claude/skills/build/SKILL.md"
    skill.write_text(skill.read_text() + "\nan old line\n")
    git(repo, "commit", "-q", "-am", "an older kit")
    before = git(repo, "rev-parse", "HEAD") + git(repo, "status", "--porcelain")
    r = status(kit, repo)
    assert r.returncode == 1, r.stdout
    assert "differ from the kit checkout in 1 file(s): .claude/skills/build/SKILL.md" in r.stdout
    assert f"next: `{kit}/bin/kit-update app`" in r.stdout
    assert git(repo, "rev-parse", "HEAD") + git(repo, "status", "--porcelain") == before


def test_a_kit_checkout_behind_its_origin_is_reported(setup) -> None:
    tmp, kit, repo = setup
    git(tmp, "clone", "-q", str(tmp / "kit-origin.git"), "other")
    (tmp / "other" / "NOTE").write_text("x\n")
    git(tmp / "other", "add", "-A")
    git(tmp / "other", "commit", "-q", "-m", "newer kit")
    git(tmp / "other", "push", "-q", "origin", "main")
    r = status(kit, repo)
    assert r.returncode == 1 and "1 commit(s) behind origin/main" in r.stdout, r.stdout
    assert f"next: `{kit}/bin/kit-update app`" in r.stdout
    assert git(kit, "rev-list", "--count", "HEAD..origin/main").strip() == "1", "fetched, not pulled"


@pytest.mark.parametrize("state,said", [("branch", "bin/kit-update would skip app: skipped: on chore/prd-x, not main"),
                                        ("dirty", "bin/kit-update would skip app: skipped: uncommitted changes")])
def test_a_repository_kit_update_would_skip_says_why(setup, state: str, said: str) -> None:
    _, kit, repo = setup
    skill = repo / ".claude/skills/build/SKILL.md"
    skill.write_text(skill.read_text() + "\nan old line\n")
    git(repo, "commit", "-q", "-am", "an older kit")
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
    assert r.returncode == 1 and "the kit checkout is on feat/x or has local changes" in r.stdout, r.stdout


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
