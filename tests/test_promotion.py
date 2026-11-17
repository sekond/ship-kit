"""A repository whose work lands on an integration branch and is promoted to main.

StockScore runs develop → staging → main, deploys from two path-filtered workflows,
mirrors VERSION into a JSON file and heads its notes `# StockScore vX.Y.Z Release Notes`.
Each switch is off by default, so a repository without them renders exactly as before.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from rendered import PROMOTING, ROOT, render  # noqa: E402

import test_release_deploy_check as deploy_check  # noqa: E402
import test_release_tag as tag_step  # noqa: E402

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT))
import sync  # noqa: E402

PROMOTED = render(PROMOTING)


def _read(root: Path, rel: str) -> str:
    return (root / rel).read_text(encoding="utf-8")


def test_every_template_renders_without_a_placeholder_when_promoting() -> None:
    for template in (KIT / "templates").rglob("*"):
        if template.is_file() and "__pycache__" not in template.parts:      # sync.py skips those too
            rel = template.relative_to(KIT / "templates").as_posix()
            assert "@@" not in _read(PROMOTED, rel), rel


def test_both_workflows_stay_valid_yaml_when_promoting() -> None:
    for wf in ("release.yml", "issue-link.yml"):
        assert yaml.safe_load(_read(PROMOTED, f".github/workflows/{wf}"))["jobs"]


# --- the defaults leave a main-only repository as it was -------------------------------

def test_the_default_render_names_main_only() -> None:
    issue = _read(ROOT, ".claude/skills/issue/SKILL.md")
    assert "origin/main`" in issue and "--base main --head issue-" in issue
    assert "Never commit or push to `main`." in issue and "Promotion beyond" not in issue
    ship = _read(ROOT, ".claude/skills/ship/SKILL.md")
    assert "B3b" not in ship and "Back-sync" not in ship
    assert "`CHANGELOG.md` `[Unreleased]`" in ship and "## [Unreleased]" in ship
    assert "PROTECTED='main'" in _read(ROOT, ".claude/hooks/protect-branches.sh")
    assert "promotion" not in _read(ROOT, ".github/workflows/issue-link.yml")
    release = _read(ROOT, ".github/workflows/release.yml")
    assert "--first-parent" not in release and "continue 2" not in release


# --- /issue and /ship ------------------------------------------------------------------

def test_issue_branches_off_and_merges_into_the_integration_branch() -> None:
    issue = _read(PROMOTED, ".claude/skills/issue/SKILL.md")
    assert "git switch -c issue-N origin/develop`" in issue
    assert "gh pr create --base develop --head issue-N" in issue
    assert "Never commit or push to `develop`, `staging` or `main`." in issue
    assert "`develop` → `staging` → `main` is\nsequential" in issue
    assert "4. **Confirm you are in a worktree.**\n" in issue
    assert "- Never bypass a pre-commit hook.\n" in issue


def test_ship_promotes_hop_by_hop_on_the_owners_word() -> None:
    ship = _read(PROMOTED, ".claude/skills/ship/SKILL.md")
    assert "git switch -c release-X.Y.Z origin/develop" in ship
    assert 'gh pr create --base develop --title "[release] vX.Y.Z"' in ship
    staging = ship.index("gh pr create --base staging --head promote-X.Y.Z-staging")
    check = ship.index("gh workflow run deploy-staging.yml --ref staging\ngh run watch\n")
    main = ship.index("gh pr create --base main --head promote-X.Y.Z-main")
    back = ship.index("gh pr create --base develop --head promote-X.Y.Z-develop")
    assert staging < check < main < back
    # Watch, then merge by hand on the word (StockScore #1350): never auto-merge.
    assert "--auto" not in ship and "delete-branch" not in ship
    assert ship.count("# the owner's `merge`, then:\ngh pr merge --merge") == 2
    assert "wait for `merge`" in ship
    assert "git push origin develop" not in ship and "git tag" not in ship


@pytest.mark.parametrize("overrides", [PROMOTING, {"integration_branch": "develop"}, {}])
def test_no_pr_is_opened_with_a_protected_branch_as_its_head(overrides: dict) -> None:
    # A repo that deletes head branches on merge would delete it: StockScore v1.17.16 lost
    # develop and staging to `--head develop` and `--head staging` (#7).
    import re
    root = render(overrides) if overrides else ROOT
    heads = re.findall(r"gh pr create\b.*?--head (\S+)", _read(root, ".claude/skills/ship/SKILL.md")
                       + _read(root, ".claude/skills/issue/SKILL.md"))
    assert heads, "no gh pr create --head found"
    assert not {h for h in heads} & {"main", "develop", "staging"}, heads


def test_ship_without_a_staging_branch_promotes_straight_to_main() -> None:
    ship = _read(render({"integration_branch": "develop"}), ".claude/skills/ship/SKILL.md")
    assert "git switch -c promote-X.Y.Z-main origin/develop" in ship
    assert "gh pr create --base main --head promote-X.Y.Z-main" in ship
    assert "--base staging" not in ship and "`develop` → `main`" in ship


def test_the_notes_heading_replaces_the_unreleased_cut() -> None:
    ship = _read(PROMOTED, ".claude/skills/ship/SKILL.md")
    assert "`# Demo vX.Y.Z Release Notes`" in ship
    assert "## [Unreleased]" not in ship and "`CHANGELOG.md` `[Unreleased]`" not in ship


def test_a_json_version_file_gets_its_version_key_set(tmp_path: Path) -> None:
    ship = _read(PROMOTED, ".claude/skills/ship/SKILL.md")
    assert "cp VERSION" not in ship
    snippet = ship.split("python3 - <<'PY'\n", 1)[1].split("PY\n```", 1)[0]
    (tmp_path / "frontend").mkdir()
    original = {"name": "demo", "version": "1.0.0", "private": True}
    (tmp_path / "frontend" / "package.json").write_text(json.dumps(original, indent=2) + "\n")
    (tmp_path / "VERSION").write_text("1.2.0\n")
    subprocess.run([sys.executable, "-c", snippet], cwd=tmp_path, check=True)
    text = (tmp_path / "frontend" / "package.json").read_text()
    assert json.loads(text) == {**original, "version": "1.2.0"}
    assert text == json.dumps({**original, "version": "1.2.0"}, indent=2) + "\n"
    status = _read(PROMOTED, ".claude/skills/status/SKILL.md")
    assert "and `frontend/package.json` against both" in status and "..origin/develop" in status


def test_a_text_version_file_is_still_a_copy() -> None:
    ship = _read(render({"version_file": "public/version.txt"}), ".claude/skills/ship/SKILL.md")
    assert "cp VERSION public/version.txt" in ship and "json.loads" not in ship


@pytest.mark.parametrize("bad, word", [
    ({"staging_branch": "staging"}, "integration_branch"),
    ({"integration_branch": "develop", "staging_check": "true"}, "staging_branch"),
])
def test_an_impossible_promotion_is_refused(bad: dict, word: str) -> None:
    with pytest.raises(ValueError, match=word):
        sync.derive({**sync.OPTIONAL, **bad})


# --- the branch guard ------------------------------------------------------------------

def _guard(root: Path, command: str, cwd: Path) -> int:
    payload = json.dumps({"tool_input": {"command": command}})
    return subprocess.run(["bash", str(root / ".claude/hooks/protect-branches.sh")], input=payload,
                          cwd=cwd, capture_output=True, text=True).returncode


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
@pytest.mark.parametrize("command, verdict", [
    ("git push origin develop", 2),
    ("git push -u origin HEAD:staging", 2),
    ("git push origin main", 2),
    ("git push -u origin issue-7", 0),
    ("git push -u origin develop-notes", 0),
])
def test_the_guard_protects_every_promotion_branch(tmp_path: Path, command: str, verdict: int) -> None:
    assert _guard(PROMOTED, command, tmp_path) == verdict


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_the_default_guard_leaves_develop_alone(tmp_path: Path) -> None:
    assert _guard(ROOT, "git push origin develop", tmp_path) == 0


# --- the issue-link check --------------------------------------------------------------

def _issue_link(root: Path, head: str, base: str, body: str = "", labels: str = "[]") -> int:
    doc = yaml.safe_load(_read(root, ".github/workflows/issue-link.yml"))
    step = doc["jobs"]["check"]["steps"][0]
    env = {**os.environ, "BODY": body, "HEAD": head, "BASE": base, "LABELS": labels,
           "REPO": "a/b", "PR": "1", "PATH": "/nonexistent"}  # no gh: falls back to LABELS
    return subprocess.run(["/bin/bash", "-c", step["run"].replace("python3 -", f"{sys.executable} -", 1)],
                          env=env, capture_output=True, text=True).returncode


@pytest.mark.parametrize("head, base, code", [
    ("promote-1.17.16-staging", "staging", 0),
    ("promote-1.17.16-main", "main", 0),
    ("promote-1.17.16-develop", "develop", 0),
    ("promote-1.17.16-main", "staging", 1),   # the head names its own base
    ("promote-1.17.16-feature-x", "feature-x", 1),
    ("develop", "staging", 1),                # a protected head is never a hop (#7)
    ("issue-5", "develop", 1),
])
def test_a_promotion_pr_needs_no_issue(head: str, base: str, code: int) -> None:
    assert _issue_link(PROMOTED, head, base) == code


def test_the_default_check_exempts_no_promotion() -> None:
    assert _issue_link(ROOT, "promote-1.2.3-main", "main") == 1


@pytest.mark.parametrize("body, labels, code", [
    ("Closes #5\n\n## Changelog line\n\nAdd mass units.\n\n## Verification\n", "[]", 0),
    ("Closes #5\n\n## Changelog\nAdd mass units.\n", "[]", 0),
    ("Closes #5\n\n**Changelog:** Add mass units.\n", "[]", 0),
    ("Closes #5\n\n## Changelog line\n\n<!-- One user-facing sentence -->\n\n## Verification\n", "[]", 1),
    ("Closes #5\n\n## Changelog line\n\nnone\n", "[]", 1),
    ("Closes #5\n\n## Changelog line\n\nnone\n", '["no-changelog"]', 0),
    ("Closes #5\n\nNo changelog section at all.\n", "[]", 1),
])
def test_the_issue_link_check_wants_a_changelog_line(body: str, labels: str, code: int) -> None:
    assert _issue_link(ROOT, "issue-5", "main", body, labels) == code


def test_a_release_pr_needs_no_changelog_line() -> None:
    assert _issue_link(ROOT, "release-1.2.3", "main", "Release notes only") == 0
    assert _issue_link(ROOT, "release-1.2.3", "main", "Fixes #5 and ships the parser") == 0, "a summary that names a fix"


def test_a_promotion_pr_naming_an_issue_needs_no_changelog_line() -> None:
    assert _issue_link(PROMOTED, "promote-1.2.3-staging", "staging", "Refs #5") == 0


@pytest.mark.parametrize("body", ["Closes #5\n\n## Changelog line\n\n`none`\n", "Closes #5\n\n## Changelog line\n\nNone.\n",
                                  "Closes #5\n\nChangelog: none\n", "Closes #5\n\n**Changelog:** none\n",
                                  "Closes #5\n\n## Changelog line\n\n- none\n"])
def test_none_in_any_spelling_needs_the_label(body: str) -> None:
    assert _issue_link(ROOT, "issue-5", "main", body) == 1
    assert _issue_link(ROOT, "issue-5", "main", body, '["no-changelog"]') == 0


# --- the Release workflow --------------------------------------------------------------

@pytest.mark.skipif(shutil.which("bash") is None or shutil.which("git") is None,
                    reason="needs bash and git")
@pytest.mark.parametrize("promoting", [True, False])
def test_the_promotion_merge_is_what_gets_tagged(tmp_path: Path, promoting: bool) -> None:
    origin = tmp_path / "origin.git"
    tag_step._git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    clone = tmp_path / "clone"
    tag_step._git(tmp_path, "clone", "-q", str(origin), str(clone))
    tag_step._git(clone, "checkout", "-q", "-b", "main")
    tag_step._commit(clone, "VERSION", "1.0.0\n")
    tag_step._git(clone, "checkout", "-q", "-b", "develop")
    (clone / "VERSION").write_text("1.1.0\n")
    tag_step._git(clone, "commit", "-qam", "[release] v1.1.0 (#9)")
    release = tag_step._git(clone, "rev-parse", "HEAD")
    tag_step._git(clone, "checkout", "-q", "main")
    tag_step._git(clone, "merge", "-q", "--no-ff", "-m", "Merge pull request #10 from staging", "develop")
    merge = tag_step._git(clone, "rev-parse", "HEAD")
    tag_step._git(clone, "push", "-q", "origin", "main")

    code, out, _ = tag_step._run(clone, tmp_path, root=PROMOTED if promoting else ROOT)
    assert code == 0, out
    # Without --first-parent the tag lands on develop's commit, which main never deployed.
    assert tag_step._git(origin, "rev-list", "-n", "1", "v1.1.0") == (merge if promoting else release)


needs_bash = pytest.mark.skipif(deploy_check.BASH is None, reason="needs bash")


@needs_bash
def test_both_deploy_workflows_are_confirmed(tmp_path: Path) -> None:
    # The release touched the frontend only: the backend's closest run is an older one.
    backend = [("old", "success")]
    frontend = [("tagsha", "success")]
    code, sleeps, out = deploy_check._run(tmp_path, ["tagsha", "old"], backend, frontend, root=PROMOTED)
    assert (code, sleeps) == (0, 0), out
    assert "deploy-backend.yml: confirmed" in out and "deploy-frontend.yml: confirmed" in out


@needs_bash
def test_a_failed_second_deploy_fails_the_release(tmp_path: Path) -> None:
    code, _, out = deploy_check._run(tmp_path, ["tagsha"], [("tagsha", "success")], [("tagsha", "failure")],
                                     root=PROMOTED)
    assert code == 1 and "deploy-frontend.yml run behind tagsha ended failure" in out


@needs_bash
def test_a_second_deploy_still_running_is_waited_for(tmp_path: Path) -> None:
    runs = [[("tagsha", "success")], [("tagsha", "pending")], [("tagsha", "success")]]
    code, sleeps, out = deploy_check._run(tmp_path, ["tagsha"], *runs, root=PROMOTED)
    assert (code, sleeps) == (0, 1), out


def test_a_one_item_workflow_list_is_the_single_mode() -> None:
    release = _read(render({"deploy_workflow": ["deploy-firebase.yml"]}), ".github/workflows/release.yml")
    assert release == _read(ROOT, ".github/workflows/release.yml")


@needs_bash
def test_one_disabled_workflow_of_two_fails_the_release(tmp_path: Path) -> None:
    code, _, out = deploy_check._run(tmp_path, ["tagsha"], [("tagsha", "success")], [("tagsha", "success")],
                                     root=PROMOTED, states={"deploy-frontend.yml": "disabled_manually"})
    assert code == 1 and "deploy-frontend.yml is disabled_manually" in out
