"""Versions and the changelog are set at release time, from per-PR fragments (#234).

Two PRs that each add `changes/<n>-<slug>.md` never conflict; bin/kit-release turns the fragments
into one release; bin/merge-pr and bin/kit-update enforce the rule. Real git in scratch repos with a
local bare origin, a fake `gh` backed by a JSON file (jq evaluates the --jq expressions): no network.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BIN = ROOT / "bin"
ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}

pytestmark = pytest.mark.skipif(shutil.which("git") is None or shutil.which("jq") is None,
                                reason="needs git and jq")

FAKE_GH = '''#!/usr/bin/env python3
import json, os, subprocess, sys
args = sys.argv[1:]
state = json.load(open(os.environ["FAKE_GH_STATE"]))
if args[:2] == ["pr", "create"]:
    if state.get("pr_fail"):
        sys.stderr.write("gh: boom\\n"); sys.exit(1)
    print("https://github.com/sekond/ship-kit/pull/999"); sys.exit(0)
if args[0] != "api":
    sys.exit(64)
jq = args[args.index("--jq") + 1] if "--jq" in args else "."
endpoint = [a for a in args[1:] if a.startswith("repos/")][0]
if endpoint.endswith("/files"):
    doc = [{"status": s, "filename": f, **({"previous_filename": p[0]} if p else {})} for s, f, *p in state["files"]]
elif "/pulls/" in endpoint:
    doc = {"head": {"sha": "a" * 40, "ref": state["ref"]}, "labels": [{"name": l} for l in state["labels"]]}
else:
    doc = {"check_runs": []}
r = subprocess.run(["jq", "-r", jq], input=json.dumps(doc), capture_output=True, text=True)
sys.stdout.write(r.stdout); sys.stderr.write(r.stderr); sys.exit(r.returncode)
'''


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, env=ENV, check=True, capture_output=True, text=True).stdout.strip()


def commit_files(repo: Path, files: dict[str, str | None], msg: str = "c") -> None:
    for name, text in files.items():
        p = repo / name
        if text is None:
            git(repo, "rm", "-q", name)
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        git(repo, "add", name)
    git(repo, "commit", "-q", "-m", msg)


@pytest.fixture
def kit(tmp_path):
    """A clone of a scratch ship-kit with a local bare origin on main."""
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    work = tmp_path / "work"
    git(tmp_path, "clone", "-q", str(origin), str(work))
    git(work, "checkout", "-q", "-b", "main")
    commit_files(work, {"VERSION": "1.4.2\n", "changes/README.md": "format\n",
                        "CHANGELOG.md": "# Changelog\n\n## [Unreleased]\n\n## [1.4.2] — 2026-11-01\n\nOld.\n"})
    git(work, "push", "-q", "-u", "origin", "main")
    return work


def push_fragments(kit: Path, frags: dict[str, str]) -> None:
    commit_files(kit, {f"changes/{n}": t for n, t in frags.items()})
    git(kit, "push", "-q", "origin", "main")


def release(kit: Path, tmp_path: Path, *extra: str, pr_fail: bool = False) -> subprocess.CompletedProcess:
    gh_dir = tmp_path / "ghbin"
    gh_dir.mkdir(exist_ok=True)
    (gh_dir / "gh").write_text(FAKE_GH)
    (gh_dir / "gh").chmod(0o755)
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"pr_fail": pr_fail}))
    env = {**ENV, "PATH": f"{gh_dir}:{os.environ['PATH']}", "FAKE_GH_STATE": str(state), "TMPDIR": str(tmp_path / "scratch")}
    return subprocess.run([sys.executable, str(BIN / "kit-release"), "--repo", str(kit), "--date", "2026-12-01", *extra],
                          env=env, capture_output=True, text=True)


# (a) two PRs from one base merge without conflict

def test_two_fragment_branches_merge_without_conflict(kit):
    git(kit, "checkout", "-q", "-b", "pr-a")
    commit_files(kit, {"changes/10-alpha.md": "patch\nAlpha.\n"})
    git(kit, "checkout", "-q", "main")
    git(kit, "checkout", "-q", "-b", "pr-b")
    commit_files(kit, {"changes/11-beta.md": "minor\nBeta.\n"})
    git(kit, "checkout", "-q", "main")
    git(kit, "merge", "-q", "--no-edit", "pr-a")
    git(kit, "merge", "-q", "--no-edit", "pr-b")  # raises on conflict
    assert (kit / "changes/10-alpha.md").exists() and (kit / "changes/11-beta.md").exists()


# (b) kit-release

def test_release_patch_when_no_fragment_says_minor(kit, tmp_path):
    push_fragments(kit, {"10-a.md": "patch\n### Fixed\n\n- one\n"})
    r = release(kit, tmp_path, "--dry-run")
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith("1.4.2 -> 1.4.3")
    assert "## [1.4.3] — 2026-12-01" in r.stdout



def test_release_reads_a_fragment_name_with_spaces(kit, tmp_path):
    push_fragments(kit, {"10 my fix.md": "minor\n### Fixed\n\n- spaced\n"})
    r = release(kit, tmp_path, "--dry-run")
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith("1.4.2 -> 1.5.0") and "- spaced" in r.stdout

def test_release_minor_merges_headings_in_stable_order(kit, tmp_path):
    push_fragments(kit, {
        "10-a.md": "patch\nLead A.\n\n### Fixed\n\n- fix a\n\n### Added\n\n- add a\n",
        "11-b.md": "minor\n### Removed\n\n- rm b\n\n### Added\n\n- add b\n\n### Notes\n\n- note b\n",
    })
    r = release(kit, tmp_path, "--dry-run")
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith("1.4.2 -> 1.5.0")
    section = r.stdout.split("\n\n", 1)[1]
    assert section == ("## [1.5.0] — 2026-12-01\n\nLead A.\n\n### Added\n\n- add a\n- add b\n\n"
                       "### Fixed\n\n- fix a\n\n### Removed\n\n- rm b\n\n### Notes\n\n- note b\n")
    assert git(kit, "branch", "--list", "release-*") == ""  # a dry run writes nothing


def test_release_writes_branch_version_changelog_and_deletes_fragments(kit, tmp_path):
    push_fragments(kit, {"10-a.md": "minor\nLead.\n\n### Added\n\n- thing\n"})
    r = release(kit, tmp_path)
    assert r.returncode == 0, r.stderr
    assert "pull/999" in r.stdout
    git(kit, "fetch", "-q", "origin", "release-1.5.0")
    show = lambda p: git(kit, "show", f"origin/release-1.5.0:{p}")
    assert show("VERSION") == "1.5.0"
    log = show("CHANGELOG.md")
    assert log.index("## [Unreleased]") < log.index("## [1.5.0] — 2026-12-01") < log.index("## [1.4.2]")
    tree = git(kit, "ls-tree", "-r", "--name-only", "origin/release-1.5.0").split()
    assert "changes/README.md" in tree and "changes/10-a.md" not in tree


def test_release_with_no_fragments_fails(kit, tmp_path):
    r = release(kit, tmp_path)
    assert r.returncode != 0
    assert "no changelog fragments" in r.stderr


def test_release_rejects_bad_first_line(kit, tmp_path):
    push_fragments(kit, {"10-a.md": "major\nText.\n"})
    r = release(kit, tmp_path, "--dry-run")
    assert r.returncode != 0 and "minor` or `patch" in r.stderr


def test_release_keeps_every_bullet_when_a_heading_repeats_in_one_fragment(kit, tmp_path):
    push_fragments(kit, {"10-a.md": "patch\n### Added\n\n- one\n\n### Fixed\n\n- f\n\n### Added\n\n- two\n"})
    r = release(kit, tmp_path, "--dry-run")
    assert r.returncode == 0, r.stderr
    assert "### Added\n\n- one\n- two\n\n### Fixed\n\n- f\n" in r.stdout


def test_release_ignores_non_md_files_in_changes(kit, tmp_path):
    push_fragments(kit, {"x.txt": "patch\nnot a fragment\n", ".gitkeep": ""})
    r = release(kit, tmp_path)
    assert r.returncode == 1 and "no changelog fragments" in r.stderr


def test_release_fails_cleanly_when_the_branch_exists_locally_or_on_origin(kit, tmp_path):
    push_fragments(kit, {"10-a.md": "patch\nText.\n"})
    git(kit, "branch", "release-1.4.3")
    r = release(kit, tmp_path)
    assert r.returncode == 1 and "release-1.4.3 already exists locally" in r.stderr and "git branch -D" in r.stderr
    git(kit, "branch", "-D", "release-1.4.3")
    git(kit, "push", "-q", "origin", "main:release-1.4.3")
    r = release(kit, tmp_path)
    assert r.returncode == 1 and "already exists on origin" in r.stderr and "Traceback" not in r.stderr


def test_release_cleans_up_and_can_rerun_after_a_failed_pr_create(kit, tmp_path):
    push_fragments(kit, {"10-a.md": "patch\nText.\n"})
    r = release(kit, tmp_path, pr_fail=True)
    assert r.returncode == 1 and "boom" in r.stderr and "Traceback" not in r.stderr
    assert git(kit, "branch", "--list", "release-*") == ""
    assert git(kit, "ls-remote", "--heads", "origin", "release-1.4.3") == ""
    assert release(kit, tmp_path).returncode == 0


# (c) merge-pr rules

def merge_pr(tmp_path: Path, ref: str, files: list[tuple[str, ...]], labels: tuple[str, ...] = ()) -> subprocess.CompletedProcess:
    gh_dir = tmp_path / "ghbin"
    gh_dir.mkdir(exist_ok=True)
    (gh_dir / "gh").write_text(FAKE_GH)
    (gh_dir / "gh").chmod(0o755)
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"ref": ref, "files": files, "labels": list(labels)}))
    env = {**os.environ, "PATH": f"{gh_dir}:{os.environ['PATH']}", "FAKE_GH_STATE": str(state)}
    return subprocess.run(["bash", str(BIN / "merge-pr"), "7"], env=env, capture_output=True, text=True)


PASSED_RULES = "no checks on"  # the fake has no check runs: a PR that clears the rules stops here


def test_merge_pr_refuses_version_edit_off_a_release_branch(tmp_path):
    r = merge_pr(tmp_path, "feature", [("added", "changes/7-x.md"), ("modified", "VERSION")])
    assert r.returncode == 1 and "VERSION or CHANGELOG.md" in r.stdout


def test_merge_pr_refuses_changelog_edit_off_a_release_branch(tmp_path):
    r = merge_pr(tmp_path, "feature", [("modified", "CHANGELOG.md")], ("no-changelog",))
    assert r.returncode == 1 and "VERSION or CHANGELOG.md" in r.stdout


def test_merge_pr_refuses_missing_fragment(tmp_path):
    r = merge_pr(tmp_path, "feature", [("modified", "bin/merge-pr")])
    assert r.returncode == 1 and "no changelog fragment" in r.stdout


def test_merge_pr_readme_is_not_a_fragment(tmp_path):
    r = merge_pr(tmp_path, "feature", [("added", "changes/README.md")])
    assert r.returncode == 1 and "no changelog fragment" in r.stdout


def test_merge_pr_accepts_a_fragment(tmp_path):
    r = merge_pr(tmp_path, "feature", [("modified", "bin/merge-pr"), ("added", "changes/7-x.md")])
    assert PASSED_RULES in r.stdout


def test_merge_pr_label_exempts_the_fragment(tmp_path):
    r = merge_pr(tmp_path, "feature", [("modified", "docs/x.md")], ("chore", "no-changelog"))
    assert PASSED_RULES in r.stdout


def test_merge_pr_release_pr_may_change_only_version_changelog_and_delete_fragments(tmp_path):
    ok = [("modified", "VERSION"), ("modified", "CHANGELOG.md"), ("removed", "changes/7-x.md")]
    assert PASSED_RULES in merge_pr(tmp_path, "release-1.5.0", ok).stdout
    for extra in ([("modified", "bin/kit-update")], [("added", "changes/8-y.md")], [("removed", "changes/README.md")]):
        r = merge_pr(tmp_path, "release-1.5.0", ok + extra)
        assert r.returncode == 1 and "release" in r.stdout and PASSED_RULES not in r.stdout, extra


def test_merge_pr_still_asks_for_a_review_on_a_release_pr():
    text = (BIN / "merge-pr").read_text()
    assert text.index("release-*") < text.index("NO_REVIEW") and '"${NO_REVIEW:-}" != 1' in text
    assert "release-*" not in text.split("NO_REVIEW", 1)[1]  # no exemption branch after the review check


def test_merge_pr_release_branch_is_only_release_x_y_z(tmp_path):
    # this PR's own branch is a normal PR, and release-notes editing VERSION is not a release PR
    own = [("added", "changes/7-x.md"), ("modified", "CLAUDE.md"), ("removed", "bin/merge-train")]
    assert PASSED_RULES in merge_pr(tmp_path, "release-fragments", own).stdout
    r = merge_pr(tmp_path, "release-notes", [("modified", "VERSION"), ("added", "changes/7-x.md")])
    assert r.returncode == 1 and "VERSION or CHANGELOG.md" in r.stdout


def test_merge_pr_release_pr_needs_version_changelog_and_a_removed_fragment(tmp_path):
    full = [("modified", "VERSION"), ("modified", "CHANGELOG.md"), ("removed", "changes/7-x.md")]
    for missing in range(3):
        r = merge_pr(tmp_path, "release-1.5.0", full[:missing] + full[missing + 1:])
        assert r.returncode == 1 and "must modify VERSION and CHANGELOG.md" in r.stdout, missing


def test_merge_pr_rename_of_version_or_changelog_counts_as_changing_them(tmp_path):
    for files in ([("renamed", "VERSION.old", "VERSION")], [("renamed", "docs/CHANGELOG.md", "CHANGELOG.md")],
                  [("renamed", "VERSION", "VERSION.old")]):
        r = merge_pr(tmp_path, "feature", files + [("added", "changes/7-x.md")])
        assert r.returncode == 1 and "VERSION or CHANGELOG.md" in r.stdout, files
    r = merge_pr(tmp_path, "release-1.5.0", [("renamed", "VERSION.old", "VERSION"), ("modified", "CHANGELOG.md"), ("removed", "changes/7-x.md")])
    assert r.returncode == 1 and "VERSION.old" in r.stdout


def test_merge_pr_a_renamed_fragment_still_counts_as_one(tmp_path):
    r = merge_pr(tmp_path, "feature", [("renamed", "changes/7-new.md", "notes/old.md")])
    assert PASSED_RULES in r.stdout


def test_merge_pr_normal_pr_may_not_remove_or_rename_away_a_fragment(tmp_path):
    own = ("added", "changes/9-mine.md")
    for files in ([("removed", "changes/7-x.md")], [("removed", "changes/README.md")],
                  [("renamed", "changes/8-y.md", "changes/7-x.md")], [("renamed", "docs/r.md", "changes/README.md")]):
        r = merge_pr(tmp_path, "feature", files + [own], ("no-changelog",))
        assert r.returncode == 1 and "only a release-X.Y.Z PR deletes fragments" in r.stdout, files


def test_merge_pr_non_md_file_in_changes_is_not_a_fragment(tmp_path):
    r = merge_pr(tmp_path, "feature", [("added", "changes/x.txt"), ("added", "changes/.gitkeep")])
    assert r.returncode == 1 and "no changelog fragment" in r.stdout



def test_merge_pr_reads_file_names_with_spaces_whole(tmp_path):
    """A space in a name must not split it: `x VERSION` renamed from VERSION is a VERSION change."""
    r = merge_pr(tmp_path, "feature", [("renamed", "x VERSION", "VERSION"), ("added", "changes/7-x.md")])
    assert r.returncode == 1 and "VERSION or CHANGELOG.md" in r.stdout
    r = merge_pr(tmp_path, "feature", [("removed", "changes/a b.md"), ("added", "changes/9-mine.md")])
    assert r.returncode == 1 and "removes changes/a b.md" in r.stdout
    assert PASSED_RULES in merge_pr(tmp_path, "feature", [("added", "changes/9 my fix.md")]).stdout
    r = merge_pr(tmp_path, "release-1.5.0", [("modified", "VERSION"), ("modified", "CHANGELOG.md"),
                                             ("removed", "changes/7 a.md")])
    assert PASSED_RULES in r.stdout


def test_merge_pr_reads_file_names_with_tabs_whole(tmp_path):
    r = merge_pr(tmp_path, "feature", [("renamed", "x\tVERSION", "VERSION"), ("added", "changes/7-x.md")])
    assert r.returncode == 1 and "VERSION or CHANGELOG.md" in r.stdout
    r = merge_pr(tmp_path, "feature", [("removed", "changes/a\tb.md"), ("added", "changes/9-mine.md")])
    assert r.returncode == 1 and "only a release-X.Y.Z PR deletes fragments" in r.stdout

# (d) kit-update

def fake_kit(tmp_path: Path, fragment: bool) -> Path:
    k = tmp_path / "kit"
    (k / "bin").mkdir(parents=True)
    shutil.copy(BIN / "kit-update", k / "bin" / "kit-update")
    (k / "VERSION").write_text("1.4.2\n")
    (k / "changes").mkdir()
    (k / "changes" / "README.md").write_text("format\n")
    if fragment:
        (k / "changes" / "5-x.md").write_text("patch\nText.\n")
    return k


def kit_update(k: Path, tmp_path: Path, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(k / "bin" / "kit-update"), "--no-pull", "--root", str(tmp_path / "none"), *extra],
                          capture_output=True, text=True)


def test_kit_update_refuses_while_fragments_are_pending(tmp_path):
    r = kit_update(fake_kit(tmp_path, True), tmp_path)
    assert r.returncode == 1
    assert "unreleased changes: run bin/kit-release and merge the release PR first" in r.stdout
    assert "ship-kit 1.4.2" not in r.stdout


def test_kit_update_override_stamps_the_old_version(tmp_path):
    r = kit_update(fake_kit(tmp_path, True), tmp_path, "--unreleased")
    assert r.returncode == 0
    assert "--unreleased" in r.stdout and "old version 1.4.2" in r.stdout


def test_kit_update_runs_when_only_the_readme_is_in_changes(tmp_path):
    r = kit_update(fake_kit(tmp_path, False), tmp_path)
    assert r.returncode == 0 and "ship-kit 1.4.2" in r.stdout


def test_kit_update_ignores_non_md_files_in_changes(tmp_path):
    k = fake_kit(tmp_path, False)
    (k / "changes" / ".gitkeep").write_text("")
    (k / "changes" / "x.txt").write_text("x")
    assert kit_update(k, tmp_path).returncode == 0


# (e) the old tool is gone

def test_merge_train_is_gone():
    assert not (BIN / "merge-train").exists()
    assert "merge-train" not in (ROOT / "CLAUDE.md").read_text()
