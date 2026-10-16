"""sync.py renders every template, leaves no placeholder behind and is idempotent."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
EXAMPLE = Path(__file__).resolve().parent / "example.ship-kit.yml"


def _sync(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(KIT / "sync.py"), str(repo), *args],
                          capture_output=True, text=True)


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    shutil.copy(EXAMPLE, repo / ".ship-kit.yml")
    (repo / ".gitattributes").write_text("*.png binary\n")
    return repo


def test_every_template_renders_without_a_placeholder(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    assert _sync(repo).returncode == 0
    for template in (KIT / "templates").rglob("*"):
        if template.is_file():
            rel = template.relative_to(KIT / "templates")
            assert "@@" not in (repo / rel).read_text(), rel


def test_a_second_sync_changes_nothing(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _sync(repo)
    check = _sync(repo, "--check")
    assert check.returncode == 0, check.stdout


def test_check_names_a_hand_edited_file(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _sync(repo)
    (repo / ".claude" / "commands" / "ship.md").write_text("edited\n")
    check = _sync(repo, "--check")
    assert check.returncode == 1 and ".claude/commands/ship.md" in check.stdout


def test_settings_keep_the_repos_own_commands_and_the_hook(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _sync(repo)
    settings = json.loads((repo / ".claude" / "settings.json").read_text())
    allow = settings["permissions"]["allow"]
    assert "Bash(python -m pytest*)" in allow and "Bash(git status*)" in allow
    assert len(allow) == len(set(allow))
    assert not any("git push origin v" in a or "git tag" in a for a in allow)
    assert "protect-branches.sh" in json.dumps(settings["hooks"])


def test_gitattributes_keeps_the_repos_lines_and_one_kit_block(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _sync(repo)
    _sync(repo)
    text = (repo / ".gitattributes").read_text()
    assert text.startswith("*.png binary\n")
    assert text.count("# >>> ship-kit") == 1 and "/.github/workflows/release.yml text eol=lf" in text


def test_a_missing_value_is_named(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / ".ship-kit.yml").write_text("project: X\nrepo: a/b\n")
    proc = _sync(repo)
    assert proc.returncode != 0 and "notes_file" in (proc.stdout + proc.stderr)
