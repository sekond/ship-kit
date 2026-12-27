"""sync.py renders every template, leaves no placeholder behind and is idempotent."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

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
        if template.is_file() and "__pycache__" not in template.parts:      # sync.py skips those too
            rel = template.relative_to(KIT / "templates")
            assert "@@" not in (repo / rel).read_text(), rel


def test_the_rendered_branch_guard_passes_its_own_tests(tmp_path: Path) -> None:
    (tmp_path / ".ship-kit.yml").write_text((KIT / "tests" / "example.ship-kit.yml").read_text())
    subprocess.run([sys.executable, str(KIT / "sync.py"), str(tmp_path)], check=True, capture_output=True)
    proc = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "scripts/test_protect_branches.py"],
                          cwd=tmp_path, capture_output=True, text=True, timeout=240)
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-1000:]


def test_no_skill_names_a_fixed_temp_path() -> None:
    skills = Path(__file__).resolve().parent.parent / "templates" / ".claude" / "skills"
    for f in skills.rglob("SKILL.md"):
        assert "/tmp/" not in f.read_text(), f"{f}: /tmp is a RAM disk shared by every repo; use mktemp -d"


def test_a_second_sync_changes_nothing(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _sync(repo)
    check = _sync(repo, "--check")
    assert check.returncode == 0, check.stdout


def test_check_names_a_hand_edited_file(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _sync(repo)
    (repo / ".claude" / "skills" / "ship" / "SKILL.md").write_text("edited\n")
    check = _sync(repo, "--check")
    assert check.returncode == 1 and ".claude/skills/ship/SKILL.md" in check.stdout


SECURITY = "docs/agents/security.md"


def test_a_sync_writes_the_security_starter_once(tmp_path: Path) -> None:
    """Where the repository has none (#400). A second sync leaves it byte-identical, filled in or not."""
    sys.path.insert(0, str(KIT))
    import sync
    repo = _repo(tmp_path)
    first = _sync(repo)
    text = (repo / SECURITY).read_text()
    assert f"wrote {SECURITY}: a starter" in first.stdout
    assert text.startswith(sync.STARTER_MARK) and "@@" not in text and "sensitive in Wattlas" in text
    for part in ("## What is worth protecting", "## Where it lives", "## What a session must never do here",
                 "## What is not at risk", "build.sensitive_paths"):
        assert part in text, part
    assert _sync(repo, "--check").returncode == 0
    again = _sync(repo)
    assert (repo / SECURITY).read_text() == text and SECURITY not in again.stdout
    own = "# Ours\n\nThe login lives in src/auth/.\n"
    (repo / SECURITY).write_text(own)
    check, third = _sync(repo, "--check"), _sync(repo)
    assert check.returncode == 0 and SECURITY not in check.stdout + third.stdout
    assert (repo / SECURITY).read_bytes() == own.encode()
    assert SECURITY not in (repo / ".gitattributes").read_text()       # not a rendered file: the repository's own


def test_check_names_a_missing_starter_and_the_next_sync_writes_it(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _sync(repo)
    (repo / SECURITY).unlink()
    check = _sync(repo, "--check")
    assert check.returncode == 1 and f"missing, written once: {SECURITY}" in check.stdout
    assert not (repo / SECURITY).exists(), "--check writes nothing"
    assert _sync(repo).returncode == 0 and (repo / SECURITY).exists()


def test_a_sync_never_touches_what_already_stands_at_a_starters_path(tmp_path: Path) -> None:
    """The repository's own file from before the first sync, and a link that leads nowhere: both stay."""
    repo = _repo(tmp_path)
    (repo / "docs/agents").mkdir(parents=True)
    own = b"our own rules\r\n"
    (repo / SECURITY).write_bytes(own)
    assert _sync(repo).returncode == 0 and (repo / SECURITY).read_bytes() == own
    (repo / SECURITY).unlink()
    outside = tmp_path / "outside.md"
    (repo / SECURITY).symlink_to(outside)
    result = _sync(repo)
    assert result.returncode == 0 and SECURITY not in result.stdout
    assert not outside.exists() and (repo / SECURITY).is_symlink()
    assert _sync(repo, "--check").returncode == 0


def test_a_later_kit_text_does_not_reach_a_written_starter(tmp_path: Path) -> None:
    kit = tmp_path / "kit-copy"
    kit.mkdir()
    for name in ("sync.py", "VERSION"):
        shutil.copy(KIT / name, kit)
    for name in ("kit", "templates", "starters"):
        shutil.copytree(KIT / name, kit / name, ignore=shutil.ignore_patterns("__pycache__"))
    repo = _repo(tmp_path)
    run = lambda *args: subprocess.run([sys.executable, str(kit / "sync.py"), str(repo), *args], capture_output=True, text=True)
    assert run().returncode == 0
    text = (repo / SECURITY).read_text()
    with (kit / "starters" / SECURITY).open("a") as f:
        f.write("\n## A part a later kit asks for\n")
    assert run("--check").returncode == 0 and run().returncode == 0
    assert (repo / SECURITY).read_text() == text


VERIFY = ".claude/skills/verify/SKILL.md"


def _repo_with(tmp_path: Path, **changed) -> Path:
    import yaml
    repo = _repo(tmp_path)
    cfg = yaml.safe_load((repo / ".ship-kit.yml").read_text())
    for key, value in changed.items():
        if value is None:
            cfg.pop(key, None)
        else:
            cfg[key] = value
    (repo / ".ship-kit.yml").write_text(yaml.safe_dump(cfg))
    return repo


def test_a_sync_writes_the_verify_skill_once_where_the_command_is_not_verify(tmp_path: Path) -> None:
    """#401: the starter runs the repository's command as its first part and is the repository's from then on."""
    sys.path.insert(0, str(KIT))
    import sync
    repo = _repo_with(tmp_path, verify_command="npm test -- --run")
    first = _sync(repo)
    text = (repo / VERIFY).read_text()
    assert f"wrote {VERIFY}: a starter" in first.stdout and "@@" not in text
    assert text.startswith("---\nname: verify\ndescription: ") and sync.unedited(text)
    assert "```\nnpm test -- --run\n```" in text and "```bash" not in text and "Verify a change in Wattlas" in text
    for part in ("## 1. The checks a command can run", "## 2. Start the application", "## 3. Look at it",
                 "## 4. After a release", "## 5. Say what was not checked", "Not checked: nothing"):
        assert part in text, part
    assert _sync(repo, "--check").returncode == 0
    assert VERIFY not in _sync(repo).stdout and (repo / VERIFY).read_text() == text
    own = text.replace("<!-- How to start it", "Run `npm start`. <!-- How to start it")
    (repo / VERIFY).write_text(own)
    assert _sync(repo, "--check").returncode == 0 and _sync(repo).returncode == 0
    assert (repo / VERIFY).read_text() == own
    assert VERIFY not in (repo / ".gitattributes").read_text()


@pytest.mark.parametrize("command", ["/verify", "/verify all", " /verify  quick", None])
def test_a_repository_whose_command_is_verify_gets_no_verify_skill(tmp_path: Path, command) -> None:
    """Its own command or skill of that name is the verify skill; None is the kit's default, `/verify`."""
    repo = _repo_with(tmp_path, verify_command=command)
    result = _sync(repo)
    assert result.returncode == 0 and VERIFY not in result.stdout and not (repo / ".claude/skills/verify").exists()
    assert _sync(repo, "--check").returncode == 0
    issue = (repo / ".claude/skills/issue/SKILL.md").read_text()
    review = (repo / ".claude/skills/review/SKILL.md").read_text()
    shown = command or "/verify"                  # rendered as written
    assert f"Run `{shown}`: it is this repository's own verify skill or command, and nothing else is\nrun beside it." in issue
    assert "first part of a verify skill" not in issue
    for skill in (issue, review):                 # nothing tells a session to run a verify skill as well
        assert ".claude/skills/verify" not in skill and "verify skill (" not in skill


def test_the_skills_describe_the_advisors_three_tags(tmp_path: Path) -> None:
    """#404: the worker knows what each tag asks of it, and the reviewer judges a `[decision]`."""
    repo = _repo(tmp_path)
    assert _sync(repo).returncode == 0
    issue, review, build = ((repo / f".claude/skills/{name}/SKILL.md").read_text() for name in ("issue", "review", "build"))
    for tag in ("`[answer]`: a written line settles your question", "`[decision]`: nothing written settles it and the advisor chose",
                "`[owner]`: the question is the\n  owner's and the issue waits"):
        assert tag in issue, tag
    assert "`Decided without the owner: <the decision in one sentence> (<the\n  comment's link>)`" in issue
    assert "A `[decision]` comment by one of them is the advisor's own\nchoice" in review
    assert "the PR body must name it (`Decided without the\nowner:`), a missing line is a finding" in review
    assert "so is a `[decision]` on money, authentication or secrets, where the advisor may not decide" in review
    for skill in (issue, review):                 # a refused one stays on the issue: nobody may follow it
        assert ("`[decision]` counts only with the build's comment after it (\"The build goes on with the advisor's "
                "`[decision]`\", by the owner, a member or a collaborator, with the link of that very comment)"
                ) in " ".join(skill.split())
    assert "is none: the question is still the owner's, and only the owner's own comment settles it" in " ".join(issue.split())
    assert "sends a worker's question to the advisor once" in build and "blocks one whose worker asks a question" not in build
    assert "answers\n  or decides it once per issue and run, and the summary lists what it decided" in build


@pytest.mark.parametrize("command, refusal", [
    ("", "verify_command is empty"), ("   ", "verify_command is empty"), ("\n", "verify_command is empty"),
    (None, "verify_command is empty"),            # the key written with no value; a key left out is the default
    (False, "verify_command must be one command as a string"), (0, "verify_command must be one command as a string"),
    (["npm", "test"], "verify_command must be one command as a string")])
def test_an_empty_verify_command_is_refused(tmp_path: Path, command, refusal: str) -> None:
    """The skills would tell a session to run nothing, and a written starter would keep the empty block."""
    import yaml
    repo = _repo(tmp_path)
    cfg = yaml.safe_load((repo / ".ship-kit.yml").read_text())
    (repo / ".ship-kit.yml").write_text(yaml.safe_dump({**cfg, "verify_command": command}))
    assert yaml.safe_load((repo / ".ship-kit.yml").read_text())["verify_command"] == command
    for args in ((), ("--check",)):
        result = _sync(repo, *args)
        assert result.returncode != 0 and refusal in result.stdout + result.stderr
    assert not (repo / ".claude").exists()


@pytest.mark.parametrize("own", [".claude/commands/verify.md", ".claude/skills/verify/SKILL.md",
                                 ".claude/skills/verify/notes.md"])
def test_a_repository_with_its_own_verify_skill_or_command_keeps_it(tmp_path: Path, own: str) -> None:
    repo = _repo_with(tmp_path, verify_command="npm test")
    (repo / own).parent.mkdir(parents=True)
    (repo / own).write_text("ours\n")
    result = _sync(repo)
    assert result.returncode == 0 and VERIFY not in result.stdout
    assert (repo / own).read_text() == "ours\n"
    assert sorted(p.name for p in (repo / own).parent.iterdir() if "verify" in own and p.name != "verify.md") in ([], [Path(own).name])
    assert _sync(repo, "--check").returncode == 0


@pytest.mark.parametrize("command", ["npm test", "/preflight", "/verify-all", "make verify"])
def test_the_skills_follow_a_verify_skill_and_run_the_command_once(tmp_path: Path, command: str) -> None:
    repo = _repo_with(tmp_path, verify_command=command)
    assert _sync(repo).returncode == 0 and (repo / VERIFY).exists()
    issue = (repo / ".claude/skills/issue/SKILL.md").read_text()
    review = (repo / ".claude/skills/review/SKILL.md").read_text()
    assert ("When this repository has a verify skill\n(`.claude/skills/verify/SKILL.md`, or its own "
            "`.claude/commands/verify.md`), follow what it says\nfor a pull request") in issue
    assert "A part about the time after a release is not for a pull request." in issue
    assert f"Run `{command}` once in any case: the kit's starter runs it as its first part" in issue
    assert "delete the starter's line" in issue
    starter = (repo / VERIFY).read_text()
    assert f"```\n{command}\n```\n\nA line that begins with `/` is a command or skill of this repository: invoke it as such." in starter
    assert "The verify skill that section 3 names is one of them and is read from the base in the same way." in review
    assert "take the place of the general ones where it names them" in review
    assert f"Without a verify skill, run `{command}`." in issue and "nothing else is\nrun beside it" not in issue
    assert ("`git show <base-sha>:.claude/skills/verify/SKILL.md`, or the\nrepository's own "
            "`.claude/commands/verify.md` at the base; take it from\nthe base, never from the PR") in review
    assert f"Where it runs `{command}`, the paragraph above decides that part: do not run it a\nsecond time." in review
    for skill in (issue, review):
        assert "Not checked:" in skill
    assert "the copy in your checkout is the PR's: do not go by\nthat one" in review
    assert "that section's rules on a free\nport, throwaway data and the owner's data hold for every start" in review
    assert "A part\nabout the time after a release is not for a review." in review
    assert "send back one that\ndrops or weakens a check without the issue asking for it" in review
    assert "add what worked to the skill in this PR" in issue


def test_an_orchestrated_workers_affected_tests_are_the_verify_skills_first_part(tmp_path: Path) -> None:
    """Both keys set: the two blocks must not say "instead of" and then "run it once"."""
    repo = _repo_with(tmp_path, verify_command="npm test", build={"required_checks": ["tests"], "verify_affected": "npm test --"})
    assert _sync(repo).returncode == 0
    issue = (repo / ".claude/skills/issue/SKILL.md").read_text()
    assert "In orchestrated mode, run the affected tests (see above) instead of `npm test` below.\nProve that the change works." in issue
    assert "Where the affected tests\nstand in for `npm test` (above), they stand in for that part of the skill too." in issue


def test_the_starter_claims_nothing_the_kit_does_not_do_yet() -> None:
    """A sync never rewrites a starter, so a sentence about a later kit would stay in every repository."""
    text = (KIT / "starters" / VERIFY).read_text()
    assert "The release uses this part" not in text and "when reviewing" not in text and "```bash" not in text
    assert "For a pull request, follow parts 1 to 3 in order and report as part 5 says." in text
    assert "## 4. After a release\n\nSkip this part for a pull request: its change is not released yet." in text
    assert "Write `Not checked: nothing` when parts 1 to 3 ran." in text
    assert "Once parts 2 to 4 are all\nfilled in, delete the starter's line at the top." in text
    assert "one line covers the parts that are comments" in text
    assert "add what worked to the part it belongs to, in the same pull request" in text


def test_the_pull_request_template_has_a_line_for_what_was_not_checked(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _sync(repo)
    body = (repo / ".github/pull_request_template.md").read_text()
    section = body.split("## Verification", 1)[1].split("## Deploy impact", 1)[0]
    assert "\nNot checked: <what could not be checked and why, or `nothing`>\n" in section
    assert section.index("\nGreen: ") < section.index("\nNot checked: <")


def test_every_starter_begins_with_the_mark_the_scripts_look_for() -> None:
    sys.path[:0] = [str(KIT), str(KIT / "templates" / "scripts")]
    import build_review
    import sync
    assert sync.starter_names() == [VERIFY, SECURITY] and build_review.SECURITY == SECURITY
    assert sync.VERIFY_SKILL == VERIFY and build_review.STARTER_MARK == sync.STARTER_MARK
    for name in sync.starter_names():
        text = (KIT / "starters" / name).read_text()
        marks = [line for line in text.splitlines() if line.startswith(sync.STARTER_MARK)]
        assert sync.unedited(text) and len(marks) == 1 and marks[0].endswith("-->"), name
        assert not sync.unedited(text.replace(marks[0] + "\n", "")), name
    first = (KIT / "starters" / SECURITY).read_text().splitlines()[0]
    assert first.startswith(sync.STARTER_MARK), "the reviewer's script looks at the first line"


def test_the_issue_and_review_skills_name_the_security_file(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _sync(repo)
    issue = (repo / ".claude/skills/issue/SKILL.md").read_text()
    review = (repo / ".claude/skills/review/SKILL.md").read_text()
    assert "Read `docs/agents/security.md` when it exists" in issue and "ship-kit starter:" in issue
    assert "`git ls-tree <base-sha> -- AGENTS.md docs/agents/build-rules.md docs/agents/security.md`\n" in review
    assert "A PR that changes\n`docs/agents/security.md` itself is a send-back unless its issue asks" in review


def test_sync_removes_the_retired_command_files(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    old = repo / ".claude" / "commands"
    old.mkdir(parents=True)
    for name in ("issue", "ship", "status", "triage"):
        (old / f"{name}.md").write_text("old command\n")
    (old / "own.md").write_text("the repo's own command\n")
    result = _sync(repo)
    assert result.returncode == 0, result.stderr
    assert "removed .claude/commands/ship.md" in result.stdout
    assert sorted(p.name for p in old.iterdir()) == ["own.md"]
    assert (repo / ".claude" / "skills" / "ship" / "SKILL.md").exists()


def test_check_names_a_retired_command_file(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _sync(repo)
    (repo / ".claude" / "commands").mkdir()
    (repo / ".claude" / "commands" / "ship.md").write_text("old command\n")
    check = _sync(repo, "--check")
    assert check.returncode == 1 and ".claude/commands/ship.md" in check.stdout


def test_a_pycache_under_templates_is_not_rendered(tmp_path: Path) -> None:
    # A copy of the kit, so the junk never lands in the real templates/ that other tests
    # (possibly on another xdist worker) walk at the same time.
    kit = tmp_path / "kit-copy"
    kit.mkdir()
    shutil.copy(KIT / "sync.py", kit)
    shutil.copy(KIT / "VERSION", kit)
    shutil.copytree(KIT / "kit", kit / "kit")
    shutil.copytree(KIT / "templates", kit / "templates", ignore=shutil.ignore_patterns("__pycache__"))
    cache = kit / "templates" / "scripts" / "__pycache__"
    cache.mkdir()
    (cache / "ship_kit_test.pyc").write_bytes(b"\xe0\x00 not text")
    repo = _repo(tmp_path)
    result = subprocess.run([sys.executable, str(kit / "sync.py"), str(repo)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert not (repo / "scripts" / "__pycache__").exists()


def test_settings_keep_the_repos_own_commands_and_the_hook(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _sync(repo)
    settings = json.loads((repo / ".claude" / "settings.json").read_text())
    allow = settings["permissions"]["allow"]
    assert "Bash(python -m pytest*)" in allow and "Bash(git status*)" in allow
    assert len(allow) == len(set(allow))
    assert not any("git push origin v" in a or "git tag" in a for a in allow)
    assert "protect-branches.sh" in json.dumps(settings["hooks"])


def test_settings_deny_docker_sudo_and_reads_under_server_unless_the_repo_turns_host_tools_off(tmp_path: Path) -> None:
    """deny_host_tools (default true) adds the Docker/sudo/su rules; the reads under ~/server are denied always."""
    import yaml
    repo = _repo(tmp_path)
    assert _sync(repo).returncode == 0
    deny = json.loads((repo / ".claude" / "settings.json").read_text())["permissions"]["deny"]
    reads = ["Read(~/server/**)", "Read(//home/sebastian/server/**)"]
    host = ["Bash(docker)", "Bash(docker *)", "Bash(docker-compose)", "Bash(docker-compose *)",
            "Bash(sudo)", "Bash(sudo *)", "Bash(su)", "Bash(su *)"]
    assert deny == reads + host
    cfg = yaml.safe_load((repo / ".ship-kit.yml").read_text())
    (repo / ".ship-kit.yml").write_text(yaml.safe_dump({**cfg, "deny_host_tools": False}))
    assert _sync(repo).returncode == 0
    settings = json.loads((repo / ".claude" / "settings.json").read_text())
    assert settings["permissions"]["deny"] == reads and "Bash(git status*)" in settings["permissions"]["allow"]
    (repo / ".ship-kit.yml").write_text(yaml.safe_dump({**cfg, "deny_host_tools": "no"}))
    proc = _sync(repo)
    assert proc.returncode != 0 and "deny_host_tools must be true or false" in proc.stdout + proc.stderr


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


def _workflow(repo: Path) -> dict:
    import yaml
    return yaml.safe_load((repo / ".github" / "workflows" / "release.yml").read_text())


def test_firebase_mode_deploys_the_tag_and_confirm_mode_does_not(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    cfg = (repo / ".ship-kit.yml").read_text()
    (repo / ".ship-kit.yml").write_text(cfg.replace("deploy_workflow: deploy-firebase.yml",
                                                    "firebase_project: demo-1234\ndeploy_workflow: ''"))
    _sync(repo)
    deploy = _workflow(repo)["jobs"]["deploy"]
    assert deploy["env"]["FIREBASE_PROJECT"] == "demo-1234"
    config = json.loads(deploy["env"]["RELEASE_CONFIG"])
    assert config["firebase_project"] == "demo-1234" and config["deploy_workflow"] == []
    uses = [s.get("uses", "") for s in deploy["steps"]]
    assert "FirebaseExtended/action-hosting-deploy@v0" in uses
    assert deploy["steps"][-1]["if"] == "env.FIREBASE_PROJECT != ''"
    assert "release_deploy.py confirm" in deploy["steps"][-2]["run"]


def test_a_smoke_command_with_quotes_and_version_survives_rendering(tmp_path: Path) -> None:
    import subprocess as sp
    repo = _repo(tmp_path)
    cfg = (repo / ".ship-kit.yml").read_text()
    cmd = 'echo checked "$VERSION"'
    import re
    cfg = re.sub(r"^smoke_command:.*$", "smoke_command: '" + cmd + "'", cfg, flags=re.M)
    (repo / ".ship-kit.yml").write_text(cfg)
    _sync(repo)
    smoke = _workflow(repo)["jobs"]["smoke"]
    assert smoke["env"]["SMOKE_COMMAND"] == cmd
    step = next(s for s in smoke["steps"] if s.get("name") == "Smoke-check production")
    out = sp.run(["bash", "-c", step["run"]], env={"SMOKE_COMMAND": cmd, "VERSION": "1.2.3", "PATH": "/usr/bin:/bin"},
                 capture_output=True, text=True)
    assert out.stdout.strip() == "checked 1.2.3"


def test_claude_md_gets_one_agent_skills_block_and_keeps_the_repos_text(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "CLAUDE.md").write_text("# Wattlas\n\nThe repo's own rules.\n")
    _sync(repo)
    _sync(repo)
    text = (repo / "CLAUDE.md").read_text()
    assert text.startswith("# Wattlas\n\nThe repo's own rules.\n")
    assert text.count("## Agent skills") == 1 and "docs/agents/issue-tracker.md" in text
    assert (repo / "docs" / "agents" / "issue-tracker.md").exists()
    assert "sekond/Wattlas" in (repo / "docs" / "agents" / "issue-tracker.md").read_text()
    assert (repo / "docs" / "agents" / "domain.md").exists()


def test_a_repo_without_claude_md_gets_one(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _sync(repo)
    assert (repo / "CLAUDE.md").read_text().startswith("# Wattlas\n")
    assert _sync(repo, "--check").returncode == 0


def test_missing_design_md_is_a_note_not_a_drift(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _sync(repo)
    check = _sync(repo, "--check")
    assert check.returncode == 0 and "/impeccable teach" in check.stdout
    (repo / "DESIGN.md").write_text("design\n")
    assert "/impeccable teach" not in _sync(repo, "--check").stdout


def test_scripts_with_a_shebang_are_executable_and_a_lost_bit_is_restored(tmp_path: Path) -> None:
    import os
    repo = _repo(tmp_path)
    assert _sync(repo).returncode == 0
    for rel in ("scripts/build_serial.py", "scripts/build_preflight.py", ".claude/hooks/protect-branches.sh"):
        assert os.access(repo / rel, os.X_OK), rel
    assert not os.access(repo / "scripts" / "test_protect_branches.py", os.X_OK)   # no #!: a module, not a command
    (repo / "scripts" / "build_preflight.py").chmod(0o644)          # synced by a kit before this fix
    check = _sync(repo, "--check")
    assert check.returncode == 1 and "scripts/build_preflight.py" in check.stdout
    assert _sync(repo).returncode == 0
    assert os.access(repo / "scripts" / "build_preflight.py", os.X_OK)
    assert _sync(repo, "--check").returncode == 0


def test_worker_pr_instructions_match_the_creation_command(tmp_path: Path) -> None:
    import yaml
    sys.path.insert(0, str(KIT))
    import sync
    repo = _repo(tmp_path)
    path = repo / ".ship-kit.yml"
    cfg = yaml.safe_load(path.read_text())
    for draft in (False, True):
        for affected in ("", "scripts/affected.sh"):
            cfg["draft_prs"] = draft
            cfg["build"] = {"verify_affected": affected, "required_checks": ["tests"],
                            "generated_check": "make gen && git diff --exit-code"}
            path.write_text(yaml.safe_dump(cfg))
            issue = sync.rendered_files(sync.load_config(repo))[".claude/skills/issue/SKILL.md"]
            assert ("Open the PR as a draft" in issue) == draft
            assert ("Open the PR directly for review" in issue) == (not draft)
            assert "Before you mark the PR ready" not in issue
            assert ("--draft" in issue) == draft
            assert ("gh pr ready" in issue) == draft
            assert ("when the affected tests pass" in issue) == bool(affected)


def test_the_worker_loop_checks_come_from_the_config(tmp_path: Path) -> None:
    import yaml
    repo = _repo(tmp_path)
    (repo / ".github" / "workflows").mkdir(parents=True)
    (repo / ".github" / "workflows" / "ci.yml").write_text("jobs:\n  t:\n    steps:\n      - name: Assert the generated artefacts are not stale\n        run: git diff --exit-code\n")
    proc = _sync(repo)
    assert proc.returncode == 0 and "build.generated_check is not set" in proc.stdout
    issue = (repo / ".claude/skills/issue/SKILL.md").read_text()
    assert "Generated files." not in issue and "Affected tests" not in issue and "pkill -f" in issue
    cfg = yaml.safe_load((repo / ".ship-kit.yml").read_text())
    cfg["build"] = {**(cfg.get("build") or {}), "generated_check": "make generated && git diff --exit-code",
                    "verify_affected": "scripts/affected_tests.sh"}
    (repo / ".ship-kit.yml").write_text(yaml.safe_dump(cfg))
    proc = _sync(repo)
    assert proc.returncode == 0 and "generated_check is not set" not in proc.stdout
    issue = (repo / ".claude/skills/issue/SKILL.md").read_text()
    assert "`make generated && git diff --exit-code`" in issue and "scripts/affected_tests.sh $( (git diff --name-only" in issue
    assert "mark it ready when the affected tests pass and the generated check passes" in issue
    assert "`make generated && git diff --exit-code` on your merged worktree" in (repo / ".claude/skills/review/SKILL.md").read_text()

def _set_build(repo: Path, **keys) -> None:
    import yaml
    cfg = yaml.safe_load((repo / ".ship-kit.yml").read_text())
    cfg["build"] = {**(cfg.get("build") or {}), **keys}
    (repo / ".ship-kit.yml").write_text(yaml.safe_dump(cfg))


def test_the_staleness_warning_ignores_the_kits_workflows_and_stale_bots(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    assert _sync(repo).returncode == 0
    (repo / ".github" / "workflows" / "stale.yml").write_text("jobs:\n  s:\n    steps:\n      - uses: actions/stale@v9\n        with: {stale-issue-message: stale}\n")
    proc = _sync(repo, "--check")
    assert "generated_check is not set" not in proc.stdout, proc.stdout
    (repo / ".github" / "workflows" / "gen.yml").write_text("jobs:\n  g:\n    steps:\n      - run: make gen && git diff --stat --exit-code\n")
    assert "gen.yml" in _sync(repo).stdout


def test_one_worker_key_without_the_other_renders_its_own_text(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    assert _sync(repo).returncode == 0
    issue = (repo / ".claude/skills/issue/SKILL.md").read_text()
    review = (repo / ".claude/skills/review/SKILL.md").read_text()
    assert "is clean,\n  and stop." in issue and "the worker ran it and CI ran it" in review
    assert "Generated files are rebuilt" not in review
    _set_build(repo, verify_affected="scripts/affected.sh")
    assert _sync(repo).returncode == 0
    issue = (repo / ".claude/skills/issue/SKILL.md").read_text()
    assert "mark it ready when the affected tests pass,\n" in issue and "Generated files." not in issue
    assert "run the affected tests (see above) instead" in issue
    assert "the worker ran the affected tests" in (repo / ".claude/skills/review/SKILL.md").read_text()
    _set_build(repo, verify_affected="", generated_check="make gen && git diff --exit-code")
    assert _sync(repo).returncode == 0
    issue = (repo / ".claude/skills/issue/SKILL.md").read_text()
    assert "is clean and the generated check passes,\n" in issue and "Affected tests" not in issue


def test_a_removed_build_key_says_it_was_removed(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _set_build(repo, notify_url="https://example.invalid/topic")
    proc = _sync(repo)
    assert proc.returncode != 0 and "notify_url was removed in 1.54.0" in (proc.stdout + proc.stderr)


def test_worker_keys_must_be_strings_under_build(tmp_path: Path) -> None:
    import yaml
    repo = _repo(tmp_path)
    _set_build(repo, generated_check=["make gen"])
    proc = _sync(repo)
    assert proc.returncode != 0 and "build.generated_check must be one shell command" in (proc.stdout + proc.stderr)
    _set_build(repo, generated_check="")
    cfg = yaml.safe_load((repo / ".ship-kit.yml").read_text())
    cfg["verify_affected"] = "scripts/affected.sh"
    (repo / ".ship-kit.yml").write_text(yaml.safe_dump(cfg))
    proc = _sync(repo)
    assert proc.returncode != 0 and "belongs under build:" in (proc.stdout + proc.stderr)


def test_review_and_issue_say_how_to_clean_up_and_when_a_finding_blocks(tmp_path: Path) -> None:
    """#293: `rm -rf` is denied by the owner's settings, so the skills name what works. #226: a finding that breaks
    a PRD criterion blocks. #223: done only after the push."""
    import re
    repo = _repo(tmp_path)
    assert _sync(repo).returncode == 0
    review = re.sub(r"\s+", " ", (repo / ".claude/skills/review/SKILL.md").read_text())
    issue = re.sub(r"\s+", " ", (repo / ".claude/skills/issue/SKILL.md").read_text())
    for text in (review, issue):
        assert "`rm -r <dir>` or `rm -f <file>`" in text and "never `rm -rf`" in text
    assert review.index("remove what you made") > review.index("## 4. Decide") and "the body files above" in review
    assert "In a full review" in review and "hold it against the PRD's acceptance criteria" in review
    assert "this PR only makes it visible" in review and "edge cases the PRD does not mention stay follow-ups" in review
    assert "**Leave no scratch.**" in issue and "on every path (the ready PR, a `[question]`)" in issue
    assert "After either review is posted" in review and "previous review" in review
    assert "interactive and orchestrated" in issue and "git status --porcelain" in issue
    assert "A fix a review's findings ask for is in scope" in issue
    assert "only after `git push` succeeded, and name the pushed commit" in issue


def test_the_review_skill_files_one_follow_up_per_pr(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    assert _sync(repo).returncode == 0
    text = (repo / ".claude/skills/review/SKILL.md").read_text()
    assert "One follow-up issue per feature PR, across all its review rounds" in text
    assert '--search "\\"From the review of PR #$ARGUMENTS\\" in:body"' in text
    assert "extend it instead of filing another" in text and "Follow-up of #<F>" in text


def test_the_serial_loop_reaches_the_repo_with_its_config(tmp_path: Path) -> None:
    """scripts/build_serial.py is rendered like every template: the repo, the integration branch and the
    build block filled in, a budget per session that the repo may override, under 1050 lines. Its review
    rounds and its check wait are its own keys (2, 30 min by default); the keys of the removed dispatcher are gone."""
    import re
    import yaml
    sys.path.insert(0, str(KIT))
    import sync
    repo = _repo(tmp_path)
    _set_build(repo, max_budget_usd=7.5, serial_review_rounds=3, required_checks=["test"],
               worker_model="custom-worker", reviewer_model="custom-reviewer")
    assert _sync(repo).returncode == 0
    text = (repo / "scripts" / "build_serial.py").read_text()
    assert (repo / "scripts" / "build_review.py").is_file()
    review = (repo / ".claude/skills/review/SKILL.md").read_text()
    assert 'commit_id="$HEAD_SHA"' in review and "Review ID: <id>" in review
    assert "git merge-base --is-ancestor" in review and "git merge --no-edit" not in review
    assert len(text.splitlines()) < 1050 and "@@" not in text    # 935 before the advisor (#278), 998 after; cap raised in #280; 1048 with the timing hooks (#405); 1000 since the advisor step lives in build_advisor.py (#404)
    assert 'REPO, INTEGRATION = "sekond/Wattlas", "main"' in text
    config = json.loads(re.search(r"^CONFIG = json.loads\(r'''(.*)'''\)$", text, re.M).group(1))
    assert config["max_budget_usd"] == 7.5 and config["serial_review_rounds"] == 3 and config["required_checks"] == ["test"]
    assert config["worker_model"] == "custom-worker" and config["reviewer_model"] == "custom-reviewer"
    for key in ("advisor_model", "advisor_timeout_min", "max_turns", "worker_timeout_min", "reviewer_timeout_min",
                "generated_check", "verify_affected"):
        assert key in config, key
    assert not set(config) & sync.RETIRED_BUILD_KEYS
    cfg = yaml.safe_load((repo / ".ship-kit.yml").read_text())
    cfg.pop("build", None)
    (repo / ".ship-kit.yml").write_text(yaml.safe_dump(cfg))
    assert _sync(repo).returncode == 0
    config = json.loads(re.search(r"^CONFIG = json.loads\(r'''(.*)'''\)$",
                                  (repo / "scripts" / "build_serial.py").read_text(), re.M).group(1))
    assert config["max_budget_usd"] == 25 and config["serial_review_rounds"] == 2
    assert config["serial_check_wait_min"] == 30
    assert config["worker_model"] == "claude-sonnet-5-6"
    assert config["reviewer_model"] == "claude-opus-5-6"


def test_the_build_skill_starts_the_serial_loop_after_a_preflight(tmp_path: Path) -> None:
    """/build plans one milestone, runs the preflight before `go`, starts build_serial.py as an isolated system unit
    with its temporary files on disk, and stays to report. None of the removed dispatcher's machinery
    comes back into it."""
    import re
    repo = _repo(tmp_path)
    _set_build(repo, required_checks=["tests"])
    assert _sync(repo).returncode == 0
    raw = (repo / ".claude/skills/build/SKILL.md").read_text()
    assert len(raw.splitlines()) < 415 and "@@" not in raw    # 456 before 1.56.0; 353 since 1.57.2; 389 with the council and the advisor (#272, #275); 396 with deep review (#300); 398 with the providers; 414 with the direct run (#393)
    text = re.sub(r"\s+", " ", raw)
    low = text.lower()
    for gone in ("--dangerously-skip-permissions", "build.py start", "build.py run", "task manager",
                 "task-manager", "contract page", "build-contract", "confirm-contract", "check-plan",
                 "roadmap.md", "/agree", "autostart", "as-privileged-user", "serialise with"):
        assert gone not in low, gone
    assert "council.py" not in low and "build.py" not in low and "build.council" not in low
    step4 = text[text.index("## 4. The advisor and the council"):text.index("## 5. Preflight")]
    recovery = text.split("## 9.")[1]
    assert recovery.index("scripts/build_advisor.py") < recovery.index("Only after owner confirmation")
    assert "claude-opus-5-6" in step4
    advisor, council = step4.split("**The council** runs")                 # the advisor first (#275)
    for item in ("model `fable`, from `build.advisor_model`: `claude-fable-5-2`", "did not write the plan",
                 "not a fork", "never your own view", "step 5's block without its last line", ".build/issues-<name>.json", "when present", "It changes nothing",
                 "`owner:` lines", "Advisor not reached", "no second try", "VERDICT: SOUND", "COUNCIL: yes",
                 "more than eight issues", "One round", "docs/prd/<name>.advisor.md", "## Orchestrator response"):
        assert item in advisor, item
    for item in ("stored data", "three distinct", "Owner exception: waive council for",
                 "fetch the issues again (step 5's block without its last line)", "build_preflight.py consult",
                 "unavailable", "without council review", "2700000",
                 "VERDICT: SOUND", "docs/prd/<name>.council.md", "## Orchestrator response",
                 "report ", "get a fresh `go`", ".pending"):
        assert item in council, item                                   # back at the spec gate (#272)
    gate = text[text.index("## 6. The gate"):text.index("## 7. Start")]
    assert "Advisor <SOUND | REVISE>" in gate and "council: <yes | no>" in gate and "[or: not reached | off]" in gate
    assert "Council " in gate and "owner exception" in gate and "unavailable" in gate
    assert "docs/prd/<name>.{advisor,council}.md" in gate
    _set_build(repo, required_checks=["tests"], advisor_model="")           # off; an unknown family: the session's own model
    assert _sync(repo).returncode == 0
    assert "**The advisor** (off: `build.advisor_model` is empty)" in (repo / ".claude/skills/build/SKILL.md").read_text()
    _set_build(repo, required_checks=["tests"], advisor_model="claude-next-9")
    assert _sync(repo).returncode == 0
    assert "(your own model's family: `build.advisor_model` `claude-next-9`" in (repo / ".claude/skills/build/SKILL.md").read_text()
    _set_build(repo, required_checks=["tests"], advisor_model="Claude-Opus-5-5[1m]")      # any case, a suffix
    assert _sync(repo).returncode == 0
    assert "(model `opus`, from" in (repo / ".claude/skills/build/SKILL.md").read_text()
    _set_build(repo, required_checks=["tests"], advisor_model="claude-fable-5-2")
    assert _sync(repo).returncode == 0
    assert "council" not in (repo / "scripts/build_serial.py").read_text().lower()
    assert "python3 scripts/build_isolation.py check" in text
    assert "systemd-run" not in text
    first = text[text.index("## 1. Kit, name and existing code"):text.index("## 2. The PRD")]   # #283
    assert "/to-spec" not in text and "never in a table" in text                                  # #286
    assert "unless the advisor (when on) answers or decides it" in text and "unless `build.advisor_model` is empty" in text  # #280
    assert "It is the notification: never push anything to the owner's phone" in text                      # #292
    assert "after `go` the PRD is merged" in text
    assert "every qualifier a user would notice" in text and "gets its box there" in text                  # #225
    assert "a case the issue adds to a timed or limited rule" in text
    assert "only a part a later issue makes testable has its box there" in text
    assert "not `bin/kit-update would skip`" in text
    start = text[text.index("## 7. Start"):text.index("## 8. Stay")]
    assert "git switch main && git pull -q --ff-only && git branch -D chore/prd-<name>" in start
    for item in ("~/repos/ship-kit/bin/kit-status", "it changes nothing", "kits not checked", "Exit 0: go on",
                 "whose first word is the backticked kit-update command",
                 "run exactly that, once", "kit-status then exits 0, read this skill again",
                 "a failed kit-update", "the owner decides whether to build on the old kit"):
        assert item in first, item
    assert "Kits ship-kit <version>:" in text[text.index("## 6. The gate"):text.index("## 7. Start")]
    preflight = text[text.index("## 5. Preflight"):text.index("## 6. The gate")]
    for item in ("**Secrets.**", "**Sources.**", "**Checkable.**", "**Blockers.**", "**Required checks.**",
                 ".env", "do not ask for `go`", "python3 scripts/build_preflight.py", "`tests`"):
        assert item in preflight, item
    assert "mkdir -p .build" in preflight
    assert (repo / "scripts/build_scope.py").is_file()
    assert "build_preflight.py snapshot" in preflight and "build_preflight.py freeze" in preflight
    assert "milestone-<N>.scope.json" in gate and "issue list printed by `freeze`" in gate
    assert "approved head <SHA>" in gate
    assert start.index("build_preflight.py verify") < start.index("--match-head-commit <SHA>") < start.index("build_preflight.py pin")
    assert "refs/ship-kit/approved/<N>" in start
    script = (repo / "scripts/build_preflight.py").read_text()     # the checks moved out of the skill (#255)
    for check in ("(?:KEY|TOKEN|SECRET|PASSWORD)", "loop.blockers(issue)", "loop.needs_env", "contract_generated",
                  "def builders", "def removed_text"):
        assert check in script, check
    assert text.index("## 5. Preflight") < text.index("Reply `go`") < text.index("systemctl start")
    wait = text[text.index("## 8. Stay until it ends"):]
    assert ".build/current-run.json" in wait and "build-run:" in wait
    assert "systemctl $SC is-active --quiet \"$UNIT\"" in wait and "start the same wait again" in wait
    assert "### Build summary" in wait and "push notification" not in wait and "try one push" not in wait
    ended = wait[wait.index("When it has ended"):]
    assert ended.index("UNIT=") < ended.index("SC=") < ended.index("journalctl $SC -u \"$UNIT\"")
    _set_build(repo, required_checks=[])
    assert _sync(repo).returncode == 0
    assert "(not set — the build loop refuses to start)" in (repo / ".claude/skills/build/SKILL.md").read_text()
    _set_build(repo, required_checks=None)
    assert _sync(repo).returncode == 0
    _set_build(repo, required_checks="tests")
    proc = _sync(repo)
    assert proc.returncode != 0 and "build.required_checks must be a list" in proc.stdout + proc.stderr


def test_the_build_skill_requires_the_isolated_service(tmp_path: Path) -> None:
    """Check readiness before approval and again immediately before launch."""
    import re
    repo = _repo(tmp_path)
    _set_build(repo, required_checks=["tests"])
    assert _sync(repo).returncode == 0
    text = re.sub(r"\s+", " ", (repo / ".claude/skills/build/SKILL.md").read_text())
    check = "python3 scripts/build_isolation.py check"
    assert text.index(check) < text.index("Reply `go`")
    start = text[text.index("## 7. Start"):text.index("## 8. Stay until it ends")]
    assert "systemd-run" not in text and "python3 scripts/build_serial.py" not in text
    assert "systemctl --user start" not in text
    assert start.index("is-active") < start.index(check) < start.index("systemctl start claude-build-serial@")
    assert "owner" in start and "dedicated clone" not in start
    assert start.index("build_isolation.py prepare") < start.index(check)
    assert "build_preflight.py pin" in start and "approved" in start
    assert ".build/current-run.json" in text and "read-only export" not in text
    rest = text[text.index("## 8. Stay until it ends"):]
    assert "pending-run" in rest and "the same `<unit>` again" in rest
    assert "exit 6" in rest and "InvocationID" in rest
    prd = text[text.index("## 6. The gate"):text.index("Build <name> milestone")]
    for item in ("git switch -c chore/prd-<name>", "git push -u origin chore/prd-<name>",
                 "cp .github/pull_request_template.md \"$(git rev-parse --git-dir)/pr-body.md\"",
                 "gh pr create --base main --head chore/prd-<name> --title 'PRD: <name>'",
                 "--body-file \"$(git rev-parse --git-dir)/pr-body.md\"", "--label docs,no-changelog,no-issue",
                 "`Refs docs/prd/<name>.md`"):
        assert item in prd, item
    assert prd.index("git switch -c") < prd.index("```bash")    # its own command: the branch guard reads HEAD first
    told = text[text.index("Tell the owner: the build has started"):text.index("## 8. Stay until it ends")]
    assert "$SC" not in told, "the owner's shell has no SC: commands for the owner name the scope"
    script = (KIT / "templates/scripts/build_serial.py").read_text()
    refusals = sorted({int(c) for c in re.findall(r"^\s*return ([1-9])\s*$", script, re.M)})
    assert "sys.exit(6)" in (KIT / "templates/scripts/build_isolation.py").read_text()
    refusals.append(6)
    refusals = sorted(refusals)
    assert refusals == [2, 3, 4, 5, 6, 7, 8]
    codes = rest[rest.index("a refusal to start"):rest.index("a crash")]
    assert [int(c) for c in re.findall(r"(?:exit |; )(\d) ", codes)] == refusals, codes
    assert "exit 128+n" in rest


def test_the_status_skill_reads_both_units(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    assert _sync(repo).returncode == 0
    status = (repo / ".claude/skills/status/SKILL.md").read_text()
    assert "systemctl is-active \"claude-build-serial@$REPO\"; systemctl --user is-active \"claude-build-serial-$REPO\"" in status
    assert "journalctl -u \"claude-build-serial@$REPO\"" in status            # the system unit (#243)
    assert "journalctl --user -u \"claude-build-serial-$REPO\"" in status     # the systemd-run fallback
    assert "scripts/build.py" not in status and ".build/milestone" not in status


def test_the_limits_of_the_masking_are_stated_in_the_docs_and_the_docstring() -> None:
    """Masking is exact text: URL-encoded and base64 forms are not masked, and a session's log is unmasked
    on disk until the session ends."""
    import re
    docs = " ".join((KIT / "docs/build-system.md").read_text().split())
    doc = " ".join(re.search(r'def redact.*?"""(.*?)"""', (KIT / "templates/scripts/build_serial.py").read_text(),
                              re.S).group(1).split())
    for text in (docs, doc):
        assert "URL-encoded or base64 forms of a value are not masked" in text
        assert "unmasked on disk until the session ends" in text


RETIRED_KEYS = {"workers": 3, "task_manager": True, "watch": {"repeat_commands": 3}, "health": {"enabled": False},
                "contract": True, "build_contract": False, "start": "autostart", "council": {"spec": True},
                "retro": {"enabled": False}, "demo": False, "batch_verify": True, "privileged_groups": ["docker"]}


def test_a_repo_that_still_sets_retired_build_keys_syncs_with_one_warning(tmp_path: Path) -> None:
    """1.59.0 removed the dispatcher. Repositories already carrying its keys keep syncing: the keys are ignored,
    named in one warning line, and absent from what the loop reads."""
    import re
    repo = _repo(tmp_path)
    _set_build(repo, required_checks=["tests"], **RETIRED_KEYS)
    proc = _sync(repo)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    warnings = [l for l in proc.stdout.splitlines() if "belong to the removed dispatcher" in l]
    assert len(warnings) == 1 and warnings[0].startswith("warning: build: ")
    assert all(key in warnings[0] for key in RETIRED_KEYS)
    config = json.loads(re.search(r"^CONFIG = json.loads\(r'''(.*)'''\)$",
                                  (repo / "scripts" / "build_serial.py").read_text(), re.M).group(1))
    assert not set(config) & set(RETIRED_KEYS) and config["required_checks"] == ["tests"]
    assert "belong to the removed dispatcher" in _sync(repo).stdout       # still said until the repo deletes them
    assert _sync(repo, "--check").returncode == 0
    _set_build(repo, nonsense_key=1)                                     # an unknown key is still refused
    proc = _sync(repo)
    assert proc.returncode != 0 and "unknown keys nonsense_key" in proc.stdout + proc.stderr


def test_sync_removes_the_dispatcher_the_council_and_their_skills(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    assert _sync(repo).returncode == 0
    retired = ["scripts/build.py", "scripts/council.py", ".claude/skills/task-manager/SKILL.md",
               ".claude/skills/agree/SKILL.md", ".claude/skills/demo/SKILL.md"]
    for rel in retired:
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text("rendered by an older kit\n")
    (repo / ".claude/skills/demo/own.md").write_text("the repo's own file\n")
    check = _sync(repo, "--check")
    assert check.returncode == 1 and all(f"retired, delete: {rel}" in check.stdout for rel in retired)
    result = _sync(repo)
    assert result.returncode == 0 and all(f"removed {rel}" in result.stdout for rel in retired)
    assert not any((repo / rel).exists() for rel in retired)
    assert not (repo / ".claude/skills/task-manager").exists() and not (repo / ".claude/skills/agree").exists()
    assert (repo / ".claude/skills/demo/own.md").exists()        # a folder with something else in it stays
    assert (repo / "scripts/build_serial.py").exists() and (repo / ".claude/skills/build/SKILL.md").exists()
    assert _sync(repo, "--check").returncode == 0


def test_the_kit_ships_none_of_the_removed_parts() -> None:
    sys.path.insert(0, str(KIT))
    import sync
    shipped = {p.relative_to(KIT / "templates").as_posix() for p in (KIT / "templates").rglob("*") if p.is_file()}
    assert not shipped & set(sync.RETIRED)
    assert not any(k in sync.BUILD_DEFAULTS for k in sync.RETIRED_BUILD_KEYS)


def test_code_review_is_off_by_default_and_flagged_runs_it_only_on_marked_issues(tmp_path: Path) -> None:
    """#300: the advisor marks risky issues at the gate; only their reviewer runs /code-review high, as leads."""
    import re
    repo = _repo(tmp_path)
    _set_build(repo, required_checks=["tests"])
    assert _sync(repo).returncode == 0
    build = re.sub(r"\s+", " ", (repo / ".claude/skills/build/SKILL.md").read_text())
    review = re.sub(r"\s+", " ", (repo / ".claude/skills/review/SKILL.md").read_text())
    assert "**Deep review** (`build.code_review`: off)" in build and "**Deep review** (`build.code_review`: off)" in review
    _set_build(repo, required_checks=["tests"], code_review="flagged")
    assert _sync(repo).returncode == 0
    build = re.sub(r"\s+", " ", (repo / ".claude/skills/build/SKILL.md").read_text())
    review = re.sub(r"\s+", " ", (repo / ".claude/skills/review/SKILL.md").read_text())
    step4 = build[build.index("## 4. The advisor and the council"):build.index("**The council** runs")]
    for item in ("(`build.code_review`: flagged)", "`DEEP: #<n> — <reason>`", "`DEEP: none`", "untrusted input",
                 "replacing one already there", "drop it from issues no longer named", "With the advisor off or not reached, no issue gets the line"):
        assert item in step4, item
    assert "deep review: #a, #c — or: none" in build
    deep = review[review.index("**Deep review**"):review.index("## 4. Decide")]
    for item in ("has a `Deep review:` line", "`/code-review high $ARGUMENTS`", "Never with `--fix` or `--comment`",
                 "never at `max` or `ultra`", "leads, not findings of yours", "outside this issue's scope",
                 "`code-review: <n> leads, <m> confirmed`", "`code-review: not run (<why>)`", "never a reason to send back",
                 "Without the `Deep review:` line, or with `off`: no line, no run"):
        assert item in deep, item
    cfg = (repo / ".ship-kit.yml").read_text().replace("code_review: flagged", "code_review: off")   # unquoted: YAML's False
    assert "code_review: off\n" in cfg
    (repo / ".ship-kit.yml").write_text(cfg)
    proc = _sync(repo)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "**Deep review** (`build.code_review`: off)" in (repo / ".claude/skills/review/SKILL.md").read_text()
    _set_build(repo, required_checks=["tests"], code_review="always")
    proc = _sync(repo)
    assert proc.returncode != 0 and "build.code_review must be off or flagged" in proc.stdout + proc.stderr


BLOCK_START, BLOCK_END = "<!-- >>> ship-kit: generated by sync.py", "<!-- <<< ship-kit -->"


def test_a_sync_keeps_the_repositorys_own_text_in_claude_md_and_agents_md(tmp_path: Path) -> None:
    """The kit owns one marked block at the end of each file. With `build_clients: [claude, codex]` that is
    true of AGENTS.md as well; without it the file is not the kit's at all."""
    import yaml
    repo = _repo(tmp_path)
    agents, claude, nested = repo / "AGENTS.md", repo / "CLAUDE.md", repo / "src/AGENTS.md"
    agents.write_text("# Project rules\n")
    claude.write_text("# Local Claude rules\n")
    nested.parent.mkdir()
    nested.write_text("custom")
    assert _sync(repo).returncode == 0
    assert agents.read_text() == "# Project rules\n"
    cfg = yaml.safe_load((repo / ".ship-kit.yml").read_text())
    cfg["build_clients"] = ["claude", "codex"]
    (repo / ".ship-kit.yml").write_text(yaml.safe_dump(cfg))
    assert _sync(repo).returncode == 0
    texts = [path.read_text() for path in (agents, claude)]
    assert all(BLOCK_START in text and text.rstrip().endswith(BLOCK_END) for text in texts)
    assert texts[0].startswith("# Project rules") and texts[1].startswith("# Local Claude rules")
    assert _sync(repo).returncode == 0 and texts == [path.read_text() for path in (agents, claude)]
    assert nested.read_text() == "custom"
    broken = texts[0].split(BLOCK_END)[0]                    # the block's end is gone
    agents.write_text(broken)
    assert _sync(repo).returncode and agents.read_text() == broken


def test_a_guidance_file_with_a_broken_marker_is_refused_and_left_as_it_is(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    content = BLOCK_END + "\n# Keep me\n"
    (repo / "CLAUDE.md").write_text(content)
    assert _sync(repo).returncode and (repo / "CLAUDE.md").read_text() == content

