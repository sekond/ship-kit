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
def setup(tmp_path: Path, monkeypatch):
    fake = tmp_path / "fake"
    fake.mkdir()
    gh = fake / ("gh.cmd" if os.name == "nt" else "gh")
    gh.write_text(("@echo off\necho %* >> \"%PR_LOG%\"\n" if os.name == "nt"
                   else '#!/bin/sh\necho "$@" >> "$PR_LOG"\n') + "echo https://example.invalid/pr/1\n")
    gh.chmod(0o755)
    monkeypatch.setitem(ENV, "PATH", str(fake) + os.pathsep + ENV["PATH"])
    monkeypatch.setitem(ENV, "PR_LOG", str(tmp_path / "pr.log"))
    kit = kit_clone(tmp_path)
    return tmp_path, kit, product(tmp_path, kit)


def test_a_current_repository_on_a_current_kit_needs_nothing(setup) -> None:
    _, kit, repo = setup
    r = status(kit, repo)
    assert r.returncode == 0, r.stdout
    assert "current with origin/main" in r.stdout and "its rendered files match the kit checkout" in r.stdout
    assert "next:" not in r.stdout


def test_release_settings_the_workflow_would_refuse_get_one_line(setup) -> None:
    """They are the repository's own business, so the exit code and `next:` stay as they were (#397)."""
    tmp, kit, _ = setup
    repo = tmp / "repos" / "site"
    repo.mkdir()
    config = EXAMPLE.read_text().replace("live_version_url: https://wattlas.net/version.txt\n", "")
    assert "live_version_url" not in config
    (repo / ".ship-kit.yml").write_text(config)
    git(repo, "init", "-q", "-b", "main")
    subprocess.run([sys.executable, str(kit / "sync.py"), str(repo)], check=True, capture_output=True)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "kit")
    r = status(kit, repo, "--no-fetch")
    line = "site: release settings: production requires an absolute HTTPS live_version_url (/ship and the release"
    assert line in r.stdout and r.returncode == 0, r.stdout
    assert "release settings" not in status(kit, tmp / "repos" / "app", "--no-fetch").stdout


SECURITY = "docs/agents/security.md"


def test_an_unedited_security_starter_gets_one_line_until_it_is_filled_in(setup) -> None:
    """The repository's own business, so the exit code and `next:` stay as they were (#400)."""
    _, kit, repo = setup
    r = status(kit, repo, "--no-fetch")
    line = "app: docs/agents/security.md is still the kit's starter: say what is sensitive here, then delete its first line"
    assert line in r.stdout and r.returncode == 0 and "next:" not in r.stdout, r.stdout
    text = (repo / SECURITY).read_text()
    (repo / SECURITY).write_text(text.split("\n", 1)[1])
    git(repo, "commit", "-q", "-am", "say what is sensitive here")
    r = status(kit, repo, "--no-fetch")
    assert "security.md" not in r.stdout and r.returncode == 0, r.stdout
    (repo / SECURITY).unlink()
    git(repo, "commit", "-q", "-am", "no file at all")
    r = status(kit, repo, "--no-fetch")
    assert "still the kit's starter" not in r.stdout and r.returncode == 1, r.stdout
    assert "differ from the kit checkout in 1 file(s): docs/agents/security.md" in r.stdout


@pytest.mark.parametrize("kind", ["link", "folder"])
def test_a_link_or_a_folder_at_the_security_files_path_is_named(setup, kind: str) -> None:
    """sync.py leaves it alone, but a review cannot read it: one line, and the exit code stays."""
    tmp, kit, repo = setup
    (repo / SECURITY).unlink()
    if kind == "link":
        (tmp / "elsewhere.md").write_text("ours\n")
        (repo / SECURITY).symlink_to(tmp / "elsewhere.md")
    else:
        (repo / SECURITY).mkdir()
        (repo / SECURITY / "notes.md").write_text("ours\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", f"a {kind} at the path")
    r = status(kit, repo, "--no-fetch")
    assert "app: docs/agents/security.md is a link or a folder: no review can read it" in r.stdout, r.stdout
    assert "still the kit's starter" not in r.stdout and r.returncode == 0 and "differ" not in r.stdout


def test_without_a_git_repository_no_entry_is_called_unmatched(setup) -> None:
    tmp, kit, _ = setup
    bare = tmp / "repos" / "nogit"
    bare.mkdir()
    (bare / ".ship-kit.yml").write_text(EXAMPLE.read_text().replace("\nbuild:\n", "\nbuild:\n  sensitive_paths: [src/auth/]\n"))
    subprocess.run([sys.executable, str(kit / "sync.py"), str(bare)], check=True, capture_output=True)
    r = status(kit, bare, "--no-fetch")
    assert "matches no tracked file" not in r.stdout, r.stdout


VERIFY = ".claude/skills/verify/SKILL.md"


def other_verify_command(repo: Path, kit: Path) -> None:
    """The example's `verify_command` is the repository's own /verify; with another one the kit writes its starter."""
    config = (repo / ".ship-kit.yml").read_text()
    assert "\nverify_command: /verify all\n" in config
    (repo / ".ship-kit.yml").write_text(config.replace("\nverify_command: /verify all\n", "\nverify_command: npm test\n"))
    git(repo, "commit", "-q", "-am", "a plain verify command")
    git(repo, "push", "-q", "origin", "main")


def test_an_unedited_verify_skill_gets_one_line_until_it_is_filled_in(setup) -> None:
    _, kit, repo = setup
    assert not (repo / VERIFY).exists() and "skills/verify" not in status(kit, repo, "--no-fetch").stdout
    other_verify_command(repo, kit)
    subprocess.run([sys.executable, str(kit / "sync.py"), str(repo)], check=True, capture_output=True)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "kit")
    r = status(kit, repo, "--no-fetch")
    line = f"app: {VERIFY} is still the kit's starter: say how to start the application and look at it here"
    assert line in r.stdout and r.returncode == 0 and "next:" not in r.stdout, r.stdout
    text = (repo / VERIFY).read_text()
    mark, = [l for l in text.splitlines() if l.startswith("<!-- ship-kit starter:")]
    (repo / VERIFY).write_text(text.replace(mark + "\n", ""))
    git(repo, "commit", "-q", "-am", "say how to verify here")
    r = status(kit, repo, "--no-fetch")
    assert "skills/verify" not in r.stdout and r.returncode == 0, r.stdout


def test_kit_update_brings_the_verify_skill_with_the_other_rendered_changes(setup) -> None:
    tmp, kit, repo = setup
    other_verify_command(repo, kit)
    r = status(kit, repo)
    assert r.returncode == 1 and VERIFY in r.stdout and "bin/kit-update app` (opens a sync PR for review)" in r.stdout, r.stdout
    result = kit_update(kit, repo)
    assert "pending review: https://example.invalid/pr/1" in result.stdout, result.stdout + result.stderr
    origin = tmp / "app-origin.git"
    topic, = git(origin, "for-each-ref", "--format=%(refname:short)", "refs/heads/chore").splitlines()
    changed = git(origin, "diff", "--name-only", "main", topic).splitlines()
    assert VERIFY in changed and ".claude/skills/issue/SKILL.md" in changed and SECURITY not in changed, changed
    assert "```\nnpm test\n```" in git(origin, "show", f"{topic}:{VERIFY}")
    assert not (repo / VERIFY).exists(), "the owner's checkout waits for the merge"


def test_a_sensitive_path_that_matches_no_tracked_file_is_named(setup) -> None:
    _, kit, repo = setup
    config = (repo / ".ship-kit.yml").read_text()
    assert "\nbuild:\n" in config and "sensitive_paths" not in config
    listed = "  sensitive_paths: [scripts/, '.env*', src/auth/, '**/payments/**', '.claude/skills/{issue,ship}/', docs/agents/security.md, untracked/]\n"
    (repo / ".ship-kit.yml").write_text(config.replace("\nbuild:\n", "\nbuild:\n" + listed))
    (repo / "untracked").mkdir()
    (repo / "untracked" / "note.txt").write_text("not in git\n")
    (repo / ".git" / "info" / "exclude").write_text("untracked/\n")
    subprocess.run([sys.executable, str(kit / "sync.py"), str(repo)], check=True, capture_output=True)
    git(repo, "commit", "-q", "-am", "list what is sensitive")
    r = status(kit, repo, "--no-fetch")
    for entry in (".env*", "src/auth/", "**/payments/**", "untracked/"):
        assert f"app: build.sensitive_paths: `{entry}` matches no tracked file here: check its spelling" in r.stdout, r.stdout
    assert r.stdout.count("matches no tracked file") == 4 and r.returncode == 0, r.stdout
    (repo / ".ship-kit.yml").write_text(config.replace("\nbuild:\n", "\nbuild:\n  sensitive_paths: []\n"))
    subprocess.run([sys.executable, str(kit / "sync.py"), str(repo)], check=True, capture_output=True)
    git(repo, "commit", "-q", "-am", "nothing is sensitive here")
    assert "matches no tracked file" not in status(kit, repo, "--no-fetch").stdout


def test_kit_update_brings_the_starter_to_a_repository_without_one(setup) -> None:
    """The sync PR carries it, once; a repository that filled its file in is left alone."""
    tmp, kit, repo = setup
    (repo / SECURITY).unlink()
    git(repo, "commit", "-q", "-am", "a repository from before the starter")
    git(repo, "push", "-q", "origin", "main")
    r = status(kit, repo)
    assert r.returncode == 1 and "bin/kit-update app` (opens a sync PR for review)" in r.stdout, r.stdout
    result = kit_update(kit, repo)
    assert "pending review: https://example.invalid/pr/1" in result.stdout, result.stdout + result.stderr
    origin = tmp / "app-origin.git"
    topic, = git(origin, "for-each-ref", "--format=%(refname:short)", "refs/heads/chore").splitlines()
    assert git(origin, "diff", "--name-only", "main", topic).splitlines() == [SECURITY]
    assert git(origin, "show", f"{topic}:{SECURITY}").startswith("<!-- ship-kit starter:")
    assert not (repo / SECURITY).exists(), "the owner's checkout waits for the merge"


def test_kit_update_leaves_a_filled_in_security_file_alone(setup) -> None:
    _, kit, repo = setup
    (repo / SECURITY).write_text("# Ours\n\nThe login lives in src/auth/.\n")
    git(repo, "commit", "-q", "-am", "say what is sensitive here")
    git(repo, "push", "-q", "origin", "main")
    assert status(kit, repo).returncode == 0
    assert "up to date" in kit_update(kit, repo).stdout
    make_stale(repo)
    git(repo, "push", "-q", "origin", "main")
    assert "pending review" in kit_update(kit, repo).stdout
    origin = repo.parent.parent / "app-origin.git"
    topic, = git(origin, "for-each-ref", "--format=%(refname:short)", "refs/heads/chore").splitlines()
    assert git(origin, "diff", "--name-only", "main", topic).splitlines() == [".claude/skills/build/SKILL.md"]


def test_a_stale_repository_names_kit_update_and_changes_nothing(setup) -> None:
    _, kit, repo = setup
    make_stale(repo)
    git(repo, "push", "-q", "origin", "main")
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


def kit_update_from_origin(kit: Path, repo: Path) -> subprocess.CompletedProcess:
    """kit-update as the owner runs it: with its check of the kit checkout, changing nothing (`--dry-run`)."""
    return subprocess.run([sys.executable, str(kit / "bin" / "kit-update"), "--dry-run", "--root", str(repo.parent),
                           repo.name], capture_output=True, text=True, env=ENV)


def test_a_worktree_under_the_kit_checkout_does_not_unsettle_it(setup) -> None:
    """#418: work on the kit and every independent review happen in `.claude/worktrees/<topic>` of the kit
    checkout. The kit's own `.gitignore` sets that folder aside, so neither command calls the checkout changed."""
    _, kit, repo = setup
    git(kit, "worktree", "add", "-q", "-b", "topic", ".claude/worktrees/topic")
    (kit / ".claude/worktrees/stray").mkdir()
    (kit / ".claude/worktrees/stray/notes.txt").write_text("x\n")
    assert git(kit, "status", "--porcelain") == ""
    r = status(kit, repo)
    assert r.returncode == 0 and "local changes" not in r.stdout, r.stdout
    u = kit_update_from_origin(kit, repo)
    assert u.returncode == 0 and "settle the kit checkout" not in u.stdout, u.stdout + u.stderr


@pytest.mark.parametrize("change", ["tracked", "untracked"])
def test_any_other_change_in_the_kit_checkout_still_unsettles_it(setup, change: str) -> None:
    _, kit, repo = setup
    git(kit, "worktree", "add", "-q", "-b", "topic", ".claude/worktrees/topic")
    if change == "tracked":
        (kit / "sync.py").write_text((kit / "sync.py").read_text() + "\n# local\n")
    else:
        (kit / ".claude/notes.txt").write_text("x\n")
    r = status(kit, repo)
    assert r.returncode == 1 and "has local changes" in r.stdout, r.stdout
    u = kit_update_from_origin(kit, repo)
    assert u.returncode == 1 and "settle the kit checkout on a clean main first" in u.stdout, u.stdout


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
    assert ("pending review" if stale else "up to date") in r.stdout, r.stdout
    assert git(repo, "ls-tree", "-r", "HEAD", ".claude/worktrees") == ""
    assert git(repo, "ls-tree", "-r", "origin/main", ".claude/worktrees") == ""
    assert status(kit, repo).returncode == int(stale)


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
    assert r.returncode == 0 and ("pending review" if stale else "up to date") in r.stdout, r.stdout + r.stderr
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
    git(repo, "push", "-q", "origin", "main")
    git(repo, "worktree", "add", "-q", ".claude/worktrees/build", "-b", "issue-1")
    r = status(kit, repo / ".claude/worktrees/build")
    assert f"next: `{kit}/bin/kit-update app`" in r.stdout and "app: stamped" in r.stdout, r.stdout
    own = repo / ".claude/worktrees/serial"                     # the serial loop's checkout: a repository of its own
    git(repo, "clone", "-q", str(repo), str(own))
    r = status(kit, own)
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


@pytest.mark.parametrize("case", ["ahead", "diverged", "no-upstream", "gone"])
def test_unsafe_target_never_publishes_or_moves_owner_commits(setup, case):
    tmp, kit, repo = setup
    make_stale(repo)
    origin = tmp / "app-origin.git"
    if case == "diverged":
        git(tmp, "clone", "-q", str(origin), "other")
        git(tmp / "other", "commit", "-q", "--allow-empty", "-m", "remote work")
        git(tmp / "other", "push", "-q")
    elif case == "no-upstream":
        git(repo, "branch", "--unset-upstream")
    elif case == "gone":
        git(repo, "remote", "set-url", "origin", str(tmp / "missing"))
    before = snapshot(repo), git(origin, "show-ref")
    assert "would skip" in status(kit, repo).stdout
    for opts in (("--dry-run",), ()):
        assert "skipped" in kit_update(kit, repo, *opts).stdout
        assert (snapshot(repo), git(origin, "show-ref")) == before


def owner_state(repo):
    return (git(repo, "symbolic-ref", "HEAD"), git(repo, "rev-parse", "HEAD"), git(repo, "write-tree"),
            git(repo, "status", "--porcelain"), git(repo, "diff"), git(repo, "worktree", "list"))


@pytest.mark.parametrize("branch", ["main", "integration"])
def test_isolated_sync_is_idempotent(setup, branch):
    tmp, kit, repo = setup
    if branch != "main":
        git(repo, "switch", "-c", branch)
        with (repo / ".ship-kit.yml").open("a") as f:
            f.write(f"\nintegration_branch: {branch}\n")
        subprocess.run([sys.executable, str(kit / "sync.py"), str(repo)], check=True)
        git(repo, "commit", "-qam", "use integration")
    make_stale(repo)
    git(repo, "push", "-qu", "origin", branch)
    before = owner_state(repo)
    origin = tmp / "app-origin.git"
    git(repo, "config", "push.followTags", "true")
    git(repo, "tag", "-a", "private-tag", "-m", "unpublished")
    refs = set(git(origin, "show-ref").splitlines())
    assert "would open a sync PR" in kit_update(kit, repo, "--dry-run").stdout
    assert not (tmp / "pr.log").exists()
    result = kit_update(kit, repo)
    assert "pending review: https://example.invalid/pr/1" in result.stdout, result.stdout + result.stderr
    assert git(origin, "rev-parse", branch) == before[1]
    topic, = git(origin, "for-each-ref", "--format=%(refname:short)", "refs/heads/chore").splitlines()
    assert set(git(origin, "show-ref").splitlines()) == refs | {git(origin, "rev-parse", topic).strip() + " refs/heads/" + topic}
    assert git(origin, "rev-parse", topic + "^") == before[1]
    assert git(origin, "diff", "--name-only", branch, topic).splitlines() == [".claude/skills/build/SKILL.md"]
    for r in (status(kit, repo), kit_update(kit, repo, "--dry-run"), kit_update(kit, repo)):
        assert "pending review" in r.stdout
    call = (tmp / "pr.log").read_text()
    assert call.count("pr create --base ") == 1
    assert "## Verification\nNot applicable: Generated kit sync only." in call
    assert f"pr create --base {branch} --head {topic}" in call
    assert owner_state(repo) == before
    subprocess.run([sys.executable, str(kit / "sync.py"), str(repo)], check=True)
    local = status(kit, repo)
    assert local.returncode == 1 and "uncommitted changes" in local.stdout
    assert "uncommitted changes" in kit_update(kit, repo, "--dry-run").stdout


def test_ignored_required_output_cannot_be_omitted_from_a_sync(setup):
    tmp, kit, repo = setup
    git(repo, "rm", "-q", ".claude/skills/build/SKILL.md")
    (repo / ".gitignore").write_text(".claude/skills/build/SKILL.md\n")
    with (repo / "CLAUDE.md").open("a") as doc:
        doc.write("stale\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "ignore a generated file")
    git(repo, "push", "-q")
    before = owner_state(repo), git(tmp / "app-origin.git", "show-ref")
    for r in (status(kit, repo), kit_update(kit, repo, "--dry-run"), kit_update(kit, repo)):
        assert r.returncode == 1 and "ignored" in r.stdout, r.stdout + r.stderr
    assert before == (owner_state(repo), git(tmp / "app-origin.git", "show-ref"))
    assert not (tmp / "pr.log").exists()


@pytest.mark.parametrize("event", ["reject", "advance", "during-render", "dirty"])
def test_failed_sync_preserves_checkout(setup, event):
    tmp, kit, repo = setup
    make_stale(repo)
    git(repo, "push", "-q")
    before = owner_state(repo)
    origin = tmp / "app-origin.git"
    assert "would open" in kit_update(kit, repo, "--dry-run").stdout
    if event == "reject":
        hook = origin / "hooks/pre-receive"
        hook.write_bytes(b"#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
    elif event == "dirty":
        (repo / "notes").write_text("staged")
        git(repo, "add", "notes")
        (repo / "notes").write_text("unstaged")
        before = owner_state(repo)
    else:
        git(tmp, "clone", "-q", str(origin), "other")
        git(tmp / "other", "commit", "--allow-empty", "-qm", "concurrent work")
        if event == "advance":
            git(tmp / "other", "push", "-q")
        else:
            hook = repo / ".git/hooks/post-commit"
            hook.write_text('#!/bin/sh\nunset $(git rev-parse --local-env-vars)\n'
                            f'git -C "{(tmp / "other").as_posix()}" push -q\n', newline="\n")
            hook.chmod(0o755)
    refs = git(origin, "show-ref")
    result = kit_update(kit, repo)
    failed = event in ("reject", "during-render")
    assert result.returncode == int(failed), result.stdout + result.stderr
    assert ("FAILED" if failed else "skipped") in result.stdout, result.stdout + result.stderr
    if event == "during-render":
        refs = git(tmp / "other", "rev-parse", "HEAD").strip() + " refs/heads/main\n"
    assert git(origin, "show-ref") == refs and not (tmp / "pr.log").exists()
    assert before == owner_state(repo)
