"""Release on merge (#403): the rendered scripts/release_merge.py over a real git repository with a local
origin, a stand-in deployment (the site folder copied to a "live" folder) and a live check that reads it."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

import sync
from rendered import EXAMPLE, ROOT, render
from test_release_deploy_check import _load

URL = "https://example.org/version.txt"
ON = {"release_on_merge": True, "deploy_workflow": "", "firebase_project": "demo", "version_file": "site/version.txt",
      "live_version_url": URL, "smoke_command": "true"}
DEPLOY = 'mkdir -p "$LIVE" && cp site/* "$LIVE"/'


@pytest.fixture(scope="module")
def on() -> Path:
    return render(ON)


def git(cwd: Path, *args: str) -> str:
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t"}
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout.strip()


def commit(clone: Path, files: dict[str, str], tag: str = "") -> str:
    for name, text in files.items():
        (clone / name).parent.mkdir(parents=True, exist_ok=True)
        (clone / name).write_text(text)
    git(clone, "add", "-A")
    git(clone, "commit", "-qm", ", ".join(files))
    git(clone, "push", "-q", "origin", "HEAD:main")
    if tag:
        git(clone, "tag", "-a", tag, "-m", tag)
        git(clone, "push", "-q", "origin", f"refs/tags/{tag}")
    return git(clone, "rev-parse", "HEAD")


class Site:
    """A repository released as v1.4.0, its origin, and what is "live"."""

    def __init__(self, tmp: Path, root: Path, monkeypatch, version_file: str = "site/version.txt") -> None:
        self.origin, self.clone, self.live = tmp / "origin.git", tmp / "clone", tmp / "live"
        git(tmp, "init", "-q", "--bare", "-b", "main", str(self.origin))
        git(tmp, "clone", "-q", str(self.origin), str(self.clone))
        git(self.clone, "checkout", "-q", "-b", "main")
        marker = '{\n  "name": "demo",\n  "version": "1.4.0"\n}\n' if version_file.endswith(".json") else "1.4.0\n"
        self.first = commit(self.clone, {"VERSION": "1.4.0\n", version_file: marker, "site/index.html": "one\n"}, "v1.4.0")
        self.version_file, self.calls, self.titles, self.direct = version_file, [], {}, set()
        self.mod = mod = _load(root, "release_merge")
        smoke, deploy = _load(root, "smoke_check"), _load(root, "release_deploy")
        smoke.fetch = self.fetch
        milestone = type("Milestone", (), {"pull_requests": staticmethod(self.pull_requests)})
        mod.helper = {"smoke_check": smoke, "release_deploy": deploy, "release_milestone": milestone}.__getitem__
        mod.gh, mod.WAIT = self.gh, 0
        steps = yaml.safe_load((root / ".github/workflows/release.yml").read_text())["jobs"]["merge"]["steps"]
        self.env = next(step for step in steps if "release_merge.py run" in step.get("run", ""))["env"]
        monkeypatch.chdir(self.clone)
        for key, value in {"GITHUB_REPOSITORY": "a/b", "RELEASE_CONFIG": self.env["RELEASE_CONFIG"], "HAS_SA": "true",
                           "LIVE_VERSION_URL": self.env["LIVE_VERSION_URL"], "SMOKE_COMMAND": self.env["SMOKE_COMMAND"],
                           "DEPLOY_COMMAND": DEPLOY, "LIVE": str(self.live), "RUNNER_TEMP": str(tmp),
                           "GH_TOKEN": "token", "GOOGLE_APPLICATION_CREDENTIALS": str(tmp / "sa.json")}.items():
            monkeypatch.setenv(key, value)
        self.monkeypatch = monkeypatch
        self.deploy_now(self.first)                 # v1.4.0 is live

    def deploy_now(self, sha: str) -> None:
        git(self.clone, "checkout", "-q", "--detach", sha)
        self.live.mkdir(exist_ok=True)
        for path in (self.clone / "site").iterdir():
            (self.live / path.name).write_text(path.read_text())

    def fetch(self, url):
        assert url == URL
        path = self.live / Path(self.version_file).name
        return (200, path.read_bytes()) if path.exists() else (404, b"")

    def pull_requests(self, repo, sha):
        """As release_milestone.pull_requests: the merged pull requests since the previous tag, and a refusal
        for a commit no pull request merged."""
        if sha in self.direct:
            raise ValueError("Missing merged PRs or release commit")
        tagged = {git(self.clone, "rev-parse", f"{tag}^{{commit}}") for tag in git(self.clone, "tag").split()}
        history = git(self.clone, "rev-list", "--first-parent", sha).splitlines()
        span = history[:next((i for i, rev in enumerate(history) if i and rev in tagged), len(history))]
        return sorted(n for n, (rev, _) in self.titles.items() if rev in span)

    def gh(self, *args, check=True):
        self.calls.append(args)
        if args[0] == "api":
            return json.dumps({"title": self.titles[int(args[1].rsplit("/", 1)[1])][1]})
        if args[:2] == ("release", "view"):
            return any(call[:3] == ("release", "create", args[2]) for call in self.calls)
        return ""

    def merge(self, number: int, title: str, **files: str) -> str:
        sha = commit(self.clone, {"site/index.html": f"{title}\n", **files})
        self.titles[number] = (sha, title)
        return sha

    def run(self, sha: str, **env: str) -> int:
        git(self.clone, "checkout", "-q", "--force", "--detach", sha)
        self.monkeypatch.setenv("GITHUB_SHA", sha)
        for key, value in env.items():
            self.monkeypatch.setenv(key, value)
        return self.mod.main(["release_merge.py", "run"])

    def tags(self) -> dict[str, str]:
        rows = git(self.clone, "ls-remote", "--tags", str(self.origin)).splitlines()
        return {ref.rsplit("/", 1)[1][:-3]: sha for sha, ref in (row.split() for row in rows) if ref.endswith("^{}")}

    def serves(self) -> tuple[str, str]:
        return (self.live / "index.html").read_text().strip(), (self.live / Path(self.version_file).name).read_text().strip()

    def releases(self) -> list[str]:
        return [call[2] for call in self.calls if call[:2] == ("release", "create")]


@pytest.fixture
def site(tmp_path: Path, on: Path, monkeypatch) -> Site:
    return Site(tmp_path, on, monkeypatch)


def test_a_merge_ends_as_a_deployment_a_live_version_and_a_tag(site: Site, tmp_path: Path, capsys) -> None:
    sha = site.merge(7, "Reword the footer")
    assert site.run(sha) == 0
    assert site.serves() == ("Reword the footer", "1.4.1")
    assert site.tags() == {"v1.4.0": site.first, "v1.4.1": sha} and site.releases() == ["v1.4.1"]
    assert (tmp_path / "notes-v1.4.1.md").read_text() == "Released on merge.\n\n- Reword the footer (#7)\n"
    assert "v1.4.1 is live and tagged" in capsys.readouterr().out
    # No version commit: main still says the last candidate release, and the checkout is as it was.
    assert git(site.clone, "show", "origin/main:VERSION") == "1.4.0"
    assert git(site.clone, "rev-parse", "HEAD") == sha and not git(site.clone, "status", "--porcelain")


def test_the_notes_name_every_pull_request_since_the_previous_tag(site: Site, tmp_path: Path) -> None:
    site.merge(7, "Reword the footer")
    sha = site.merge(8, "Fix the header link")           # the run of #7 was replaced by this one
    assert site.run(sha) == 0 and site.tags()["v1.4.1"] == sha
    assert (tmp_path / "notes-v1.4.1.md").read_text() == "Released on merge.\n\n- Reword the footer (#7)\n- Fix the header link (#8)\n"


@pytest.mark.parametrize("env, why", [
    ({"SMOKE_COMMAND": "exit 7"}, "the smoke command ended with exit 7"),
    ({"DEPLOY_COMMAND": DEPLOY + ' && echo 9.9.9 > "$LIVE/version.txt"'}, f"the site does not serve version 1.4.1 at {URL}"),
])
def test_a_failed_check_puts_the_previous_tag_back_and_ends_red(site: Site, capsys, env: dict, why: str) -> None:
    """The stand-in deployment went through, the check after it did not: the previous tag is deployed again
    by the same routine, with its own version, and nothing is tagged."""
    sha = site.merge(7, "Break the page")
    assert site.run(sha, **env) == 1
    out = capsys.readouterr().out
    assert f"::error::v1.4.1 is not released: {why}." in out
    if "DEPLOY_COMMAND" in env:                       # the same broken command cannot put anything back either
        assert "::error::v1.4.0 could not be put back" in out and "What production serves is unknown" in out
    else:
        assert "::error::v1.4.0 is live again. Nothing was tagged, so the next merge takes v1.4.1 again." in out
        assert site.serves() == ("one", "1.4.0")
    assert site.tags() == {"v1.4.0": site.first} and not site.releases()
    assert git(site.clone, "rev-parse", "HEAD") == sha and not git(site.clone, "status", "--porcelain")
    # The number was not used: the next merge that passes takes it.
    fixed = site.merge(8, "Mend the page")
    assert site.run(fixed, SMOKE_COMMAND="true", DEPLOY_COMMAND=DEPLOY) == 0
    assert site.tags() == {"v1.4.0": site.first, "v1.4.1": fixed} and site.serves() == ("Mend the page", "1.4.1")


def test_a_failed_deploy_command_puts_the_previous_tag_back(site: Site, capsys) -> None:
    sha = site.merge(7, "Reword the footer")
    flag = site.live.parent / "failed-once"
    once = f'if [ ! -e "{flag}" ]; then touch "{flag}"; exit 3; fi; {DEPLOY}'
    assert site.run(sha, DEPLOY_COMMAND=once) == 1
    out = capsys.readouterr().out
    assert "v1.4.1 is not released: the deploy command ended with exit 3." in out and "v1.4.0 is live again" in out
    assert site.serves() == ("one", "1.4.0") and site.tags() == {"v1.4.0": site.first}


def test_two_merges_get_two_tags_in_order(site: Site) -> None:
    first, second = site.merge(7, "Reword the footer"), site.merge(8, "Fix the header link")
    assert site.run(first) == 0 and site.run(second) == 0
    assert site.tags() == {"v1.4.0": site.first, "v1.4.1": first, "v1.4.2": second}
    assert site.serves() == ("Fix the header link", "1.4.2") and site.releases() == ["v1.4.1", "v1.4.2"]


def test_a_replaced_run_and_a_late_rerun_skip_and_double_no_version(site: Site, capsys) -> None:
    """GitHub keeps one waiting run per group: a second merge replaces the first one's run. The newer run
    releases both; the older commit run again later, and the newer one run twice, do nothing."""
    first, second = site.merge(7, "Reword the footer"), site.merge(8, "Fix the header link")
    assert site.run(second) == 0
    assert site.tags() == {"v1.4.0": site.first, "v1.4.1": second}
    capsys.readouterr()
    assert site.run(first) == 0
    assert "nothing to do, v1.4.1 is newer and contains this commit." in capsys.readouterr().out
    assert site.run(second) == 0
    assert "nothing to do, this commit is released as v1.4.1." in capsys.readouterr().out
    assert site.tags() == {"v1.4.0": site.first, "v1.4.1": second} and site.releases() == ["v1.4.1"]
    assert site.serves() == ("Fix the header link", "1.4.1")


def test_a_candidate_release_that_did_not_finish_is_not_overtaken(site: Site, capsys) -> None:
    site.merge(7, "Release 1.5.0", VERSION="1.5.0\n")     # its own run was replaced before it tagged
    sha = site.merge(8, "Reword the footer")
    assert site.run(sha) == 1
    assert ("VERSION says 1.5.0 and the newest tag is v1.4.0: that release did not finish. Run the Release workflow "
            "by hand for it") in capsys.readouterr().out
    assert site.serves() == ("one", "1.4.0") and site.tags() == {"v1.4.0": site.first}
    git(site.clone, "tag", "-a", "v1.5.0", "-m", "v1.5.0", f"{sha}~1")
    git(site.clone, "push", "-q", "origin", "refs/tags/v1.5.0")
    assert site.run(sha) == 0 and site.tags()["v1.5.1"] == sha     # after the candidate: the next patch of its line


def test_a_commit_no_pull_request_merged_is_not_released(site: Site, capsys) -> None:
    sha = commit(site.clone, {"site/index.html": "pushed by hand\n"})
    site.direct.add(sha)
    assert site.run(sha) == 1
    assert "Release on merge failed: Missing merged PRs or release commit" in capsys.readouterr().out
    assert site.serves() == ("one", "1.4.0") and site.tags() == {"v1.4.0": site.first}


@pytest.mark.parametrize("version, code, said", [
    ("0.0.0", 0, "nothing to do, no release yet. The first release is made with /ship."),
    ("1.0.0", 1, "VERSION says 1.0.0 and no version tag exists: that release did not finish."),
])
def test_without_a_version_tag_nothing_is_released(tmp_path: Path, on: Path, monkeypatch, capsys, version, code, said) -> None:
    site = Site(tmp_path, on, monkeypatch)
    git(site.clone, "push", "-q", "origin", ":refs/tags/v1.4.0")
    git(site.clone, "tag", "-d", "v1.4.0")
    sha = site.merge(7, "Start", VERSION=f"{version}\n")
    assert site.run(sha) == code and said in capsys.readouterr().out
    assert site.serves() == ("one", "1.4.0") and not site.tags()


def test_a_commit_that_is_not_on_main_or_a_changed_checkout_is_refused(site: Site, capsys) -> None:
    sha = site.merge(7, "Reword the footer")
    git(site.clone, "checkout", "-q", "-b", "side", site.first)
    (site.clone / "site/index.html").write_text("elsewhere\n")
    git(site.clone, "commit", "-qam", "side")
    side = git(site.clone, "rev-parse", "HEAD")
    assert site.run(side) == 1 and "this commit is not on main" in capsys.readouterr().out
    git(site.clone, "checkout", "-q", "--force", "--detach", sha)
    site.monkeypatch.setenv("GITHUB_SHA", sha)
    (site.clone / "site/index.html").write_text("edited in the runner\n")
    assert site.mod.main(["release_merge.py", "run"]) == 1
    assert "the checkout is not the event's clean commit" in capsys.readouterr().out
    assert site.serves() == ("one", "1.4.0") and site.tags() == {"v1.4.0": site.first}


def test_a_json_version_file_gets_its_version_key(tmp_path: Path, monkeypatch) -> None:
    root = render({**ON, "version_file": "site/version.json", "live_version_url": "https://example.org/version.txt"})
    site = Site(tmp_path, root, monkeypatch, "site/version.json")
    sha = site.merge(7, "Reword the footer")
    assert site.run(sha) == 0
    assert json.loads((site.live / "version.json").read_text()) == {"name": "demo", "version": "1.4.1"}


def test_the_commands_see_what_they_need_and_no_more(site: Site, tmp_path: Path) -> None:
    """The deploy command gets the Firebase credentials and no GitHub token; the repository's smoke command,
    which checks the public site, gets neither. Both get the version."""
    seen = tmp_path / "seen"
    keys = "GH_TOKEN GITHUB_TOKEN SERVICE_ACCOUNT GOOGLE_APPLICATION_CREDENTIALS VERSION"
    show = f'for k in {keys}; do [ -n "${{!k:-}}" ] && echo "$0 $k" >> "{seen}"; done; true'
    sha = site.merge(7, "Reword the footer")
    assert site.run(sha, DEPLOY_COMMAND=f"{DEPLOY} && bash -c '{show}' deploy", SMOKE_COMMAND=f"bash -c '{show}' smoke",
                    GITHUB_TOKEN="token", SERVICE_ACCOUNT="{}") == 0
    assert seen.read_text().splitlines() == ["deploy SERVICE_ACCOUNT", "deploy GOOGLE_APPLICATION_CREDENTIALS",
                                             "deploy VERSION", "smoke VERSION"]


def test_a_push_that_changes_version_stays_a_candidate_release(site: Site, tmp_path: Path, monkeypatch) -> None:
    out = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))

    def route(sha: str, event: str = "push") -> str:
        out.write_text("")
        monkeypatch.setenv("GITHUB_SHA", sha)
        monkeypatch.setenv("GITHUB_EVENT_NAME", event)
        assert site.mod.main(["release_merge.py", "route"]) == 0
        return out.read_text()

    assert route(site.first, "workflow_dispatch") == "path=candidate\n"    # v1.4.0 is the newest: a retry of it, as before
    assert route(site.first) == "path=candidate\n"                         # and so is a rerun of its own run
    plain = site.merge(7, "Reword the footer")
    # The first merge after a /ship release failed: by hand releases main, not the release commit again.
    assert route(plain, "workflow_dispatch") == "path=merge\n"
    release = site.merge(8, "Release 1.5.0", VERSION="1.5.0\n")
    after = site.merge(9, "Fix the header link")
    assert route(plain) == "path=merge\n" and route(after) == "path=merge\n"
    assert route(release) == "path=candidate\n" and route(release, "workflow_dispatch") == "path=candidate\n"
    assert route(git(site.clone, "rev-list", "--max-parents=0", "HEAD")) == "path=candidate\n"


def test_an_overtaken_candidate_release_is_never_deployed_again(site: Site, tmp_path: Path, monkeypatch, capsys) -> None:
    """After v1.4.0, merges released v1.4.1. The candidate's jobs deploy the commit that set VERSION: run again,
    by hand or as a rerun of the old run, they would put 1.4.0 over 1.4.1. By hand releases main as it is now."""
    out = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    sha = site.merge(7, "Reword the footer")
    assert site.run(sha) == 0 and site.tags()["v1.4.1"] == sha
    for commit_, event in ((site.first, "push"), (site.first, "workflow_dispatch"), (sha, "workflow_dispatch")):
        out.write_text("")
        monkeypatch.setenv("GITHUB_SHA", commit_)
        monkeypatch.setenv("GITHUB_EVENT_NAME", event)
        assert site.mod.main(["release_merge.py", "route"]) == 0 and out.read_text() == "path=merge\n"
    capsys.readouterr()
    assert site.run(site.first) == 0
    assert capsys.readouterr().out == "::notice::Release on merge: nothing to do, this commit is released as v1.4.0.\n"
    assert site.serves() == ("Reword the footer", "1.4.1") and site.releases() == ["v1.4.1"]
    # "Re-run failed jobs" keeps the old run's route: the candidate's deploy job asks again before it deploys.
    assert site.mod.main(["release_merge.py", "guard", site.first]) == 1
    assert ("v1.4.1 is newer than this release (v1.4.0): releasing it again would put an older commit over what "
            "is live. This job made no tag and deployed nothing.") in capsys.readouterr().out
    assert site.run(sha) == 0 and "nothing to do, this commit is released as v1.4.1." in capsys.readouterr().out
    later = site.merge(8, "Fix the header link")        # its own run failed for a reason outside the tree
    assert site.run(later, SMOKE_COMMAND="exit 1") == 1 and site.serves() == ("Reword the footer", "1.4.1")
    out.write_text("")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    assert site.mod.main(["release_merge.py", "route"]) == 0 and out.read_text() == "path=merge\n"
    assert site.run(later, SMOKE_COMMAND="true") == 0 and site.serves() == ("Fix the header link", "1.4.2")
    assert site.tags() == {"v1.4.0": site.first, "v1.4.1": sha, "v1.4.2": later}


def workflow(root: Path) -> dict:
    return yaml.safe_load((root / ".github/workflows/release.yml").read_text())


def test_without_the_key_the_release_workflow_is_what_it_was() -> None:
    text = (ROOT / ".github/workflows/release.yml").read_text()
    doc = workflow(ROOT)
    assert doc[True]["push"] == {"branches": ["main"], "paths": ["VERSION"]}
    assert list(doc["jobs"]) == ["tag", "publish", "deploy", "smoke", "milestone"]
    assert "needs" not in doc["jobs"]["tag"] and "if" not in doc["jobs"]["tag"]
    assert "release_merge" not in text and "release_on_merge" not in text and "@@" not in text
    assert "release_on_merge" not in json.loads(doc["jobs"]["tag"]["steps"][2]["env"]["RELEASE_CONFIG"])


def test_with_the_key_every_push_to_main_is_routed(on: Path) -> None:
    doc = workflow(on)
    assert doc[True]["push"] == {"branches": ["main"]} and doc["concurrency"] == {"group": "release", "cancel-in-progress": False}
    assert list(doc["jobs"]) == ["route", "merge", "tag", "publish", "deploy", "smoke", "milestone"]
    jobs = doc["jobs"]
    assert jobs["tag"]["needs"] == "route" and jobs["tag"]["if"] == "needs.route.outputs.path == 'candidate'"
    assert jobs["merge"]["needs"] == "route" and jobs["merge"]["if"] == "needs.route.outputs.path == 'merge'"
    assert jobs["route"]["steps"][0]["with"]["fetch-depth"] == 2 and jobs["merge"]["steps"][0]["with"]["fetch-depth"] == 0
    for job in ("publish", "deploy", "smoke", "milestone"):      # each follows the candidate's tag job and is skipped with it
        needs = jobs[job]["needs"]
        assert "tag" in ([needs] if isinstance(needs, str) else needs) and "always()" not in str(jobs[job].get("if", ""))
    step = jobs["merge"]["steps"][-1]
    assert step["run"].rstrip().endswith("python3 scripts/release_merge.py run")
    assert step["env"]["DEPLOY_COMMAND"].startswith("npx --yes firebase-tools@latest deploy --only hosting --project ")
    config = json.loads(step["env"]["RELEASE_CONFIG"])
    assert config["release_on_merge"] is True and config["version_file"] == "site/version.txt" and config["releases_from_main"]


COMPLETE = {**sync.OPTIONAL, **EXAMPLE, **ON}


@pytest.mark.parametrize("change, why", [
    ({"firebase_project": ""}, "release_on_merge needs firebase_project and no deploy_workflow"),
    ({"deploy_workflow": "deploy.yml"}, "release_on_merge needs firebase_project and no deploy_workflow"),
    ({"firebase_project": "", "deploy_workflow": "deploy.yml"}, "release_on_merge needs firebase_project and no deploy_workflow"),
    ({"version_file": ""}, "release_on_merge needs version_file"),
    ({"live_version_url": ""}, "production requires an absolute HTTPS live_version_url"),
    ({"integration_branch": "develop"}, "release_on_merge needs main as the integration branch"),
    ({"publication_only": True, "firebase_project": "", "live_version_url": "", "smoke_command": ""},
     "publication_only conflicts with deployment, smoke or release_on_merge settings"),
])
def test_the_key_with_incomplete_release_settings_is_refused_at_sync(tmp_path: Path, change: dict, why: str) -> None:
    with pytest.raises(ValueError, match=f"^release_on_merge: release settings: {why}"):
        sync.derive({**COMPLETE, **change})
    assert sync.derive(COMPLETE)["release_on_merge"] is True
    # The same answer where a repository is synced: sync.py ends with the file's name and the reason.
    (tmp_path / ".ship-kit.yml").write_text(yaml.safe_dump({**EXAMPLE, **ON, **change}))
    with pytest.raises(SystemExit) as refused:
        sync.load_config(tmp_path)
    assert f".ship-kit.yml: release_on_merge: release settings: {why}" in str(refused.value)


def test_without_the_key_incomplete_release_settings_still_render() -> None:
    assert "STOP." in sync.derive({**sync.OPTIONAL, **EXAMPLE, "live_version_url": ""})["release_plan"]
    with pytest.raises(ValueError, match="release_on_merge must be true or false"):
        sync.derive({**COMPLETE, "release_on_merge": "yes"})


def test_a_candidate_release_takes_a_version_above_the_tags(tmp_path: Path, on: Path, monkeypatch) -> None:
    """Where merges release the patches, the tags run ahead of VERSION: /ship's 1.0.0 after v1.0.3 would be
    a number below what is live. Without the key nothing is compared."""
    from test_release_candidate import git as plain_git, load, prepared
    mod, hub, acceptance = prepared(load(on), tmp_path, monkeypatch)
    mod.settings = lambda: None
    assert mod.prepare(7, "1.0.0", acceptance)["version"] == "1.0.0"
    plain_git("tag", "v0.9.4", "HEAD^")
    assert mod.prepare(7, "1.0.0", acceptance)["version"] == "1.0.0"
    plain_git("tag", "v1.0.3", "HEAD^")
    with pytest.raises(ValueError, match="version 1.0.0 is not above the newest tag: merges release the patches here"):
        mod.prepare(7, "1.0.0", acceptance)
    old = load(ROOT)
    old.gh, old.settings = hub.gh, lambda: None
    assert old.prepare(7, "1.0.0", acceptance)["version"] == "1.0.0"


def test_the_skills_say_that_this_repository_releases_on_merge(on: Path) -> None:
    ship = (on / ".claude/skills/ship/SKILL.md").read_text()
    body = ship.split("# Ship\n", 1)[1].lstrip("\n")
    assert body.startswith("**This repository releases on merge.**")
    assert "Use `/ship` for a minor or major step only." in ship and "not from `VERSION`" in ship
    status = (on / ".claude/skills/status/SKILL.md").read_text()
    assert "this repository releases every merge itself" in status and "is ahead of `VERSION` by the patches" in status
    for name in ("ship", "status"):
        text = (ROOT / f".claude/skills/{name}/SKILL.md").read_text()
        assert "releases on merge" not in text and "releases every merge itself" not in text and "@@" not in text
    assert "Read the current version from\n`VERSION`, not from the last tag" in (ROOT / ".claude/skills/ship/SKILL.md").read_text()


def test_a_run_that_ended_between_the_tag_and_the_notes_is_completed_by_running_it_again(site: Site, tmp_path: Path, capsys) -> None:
    sha = site.merge(7, "Reword the footer")
    real, failed = site.gh, []

    def no_release(*args, check=True):
        if args[:2] == ("release", "create") and not failed:
            failed.append(args)
            raise subprocess.CalledProcessError(1, "gh", stderr="HTTP 502")
        return real(*args, check=check)

    site.mod.gh = no_release
    assert site.run(sha) == 1 and site.tags()["v1.4.1"] == sha and not site.releases()
    assert ("::error::v1.4.1 is live, but its tag or its notes could not be written" in (said := capsys.readouterr().out)
            and site.serves() == ("Reword the footer", "1.4.1"))
    assert ("Run this run again: without the tag it deploys the same tree as the same version and tags it, with the "
            "tag it only writes the notes.") in said
    assert site.run(sha) == 0 and site.releases() == ["v1.4.1"]
    assert "v1.4.1 was tagged without its notes: published now." in capsys.readouterr().out
    assert (tmp_path / "notes-v1.4.1.md").read_text() == "Released on merge.\n\n- Reword the footer (#7)\n"
    assert site.run(sha) == 0 and site.releases() == ["v1.4.1"] and site.serves() == ("Reword the footer", "1.4.1")


def test_the_script_finds_its_three_sibling_scripts_in_the_rendered_tree() -> None:
    """Every other test hands the script its helpers. This one takes them the way the workflow does, in a
    tree no other test imported from, and leaves no bytecode in what is deployed."""
    on = render(ON)
    code = ("import release_merge as m\n"
            "print(m.helper('smoke_check').check_version.__name__, m.helper('release_deploy').validate.__name__,"
            " m.helper('release_milestone').pull_requests.__name__)\n")
    done = subprocess.run([sys.executable, "-c", code], cwd=on / "scripts", capture_output=True, text=True,
                          env={**os.environ, "PYTHONDONTWRITEBYTECODE": ""})
    assert done.stdout.split() == ["check_version", "validate", "pull_requests"], done.stderr
    cached = sorted(path.name.split(".")[0] for path in (on / "scripts/__pycache__").glob("*.pyc"))
    assert cached in ([], ["release_merge"]), cached      # only the test's own import of the script itself


def test_a_minor_step_describes_what_came_after_the_last_release_made_with_ship(tmp_path: Path, on: Path, monkeypatch) -> None:
    """Merges tagged every change as a patch, so "since the last tag" is always empty where the key is set."""
    from test_release_candidate import git as plain_git, load, prepared
    mod, hub, _ = prepared(load(on), tmp_path, monkeypatch)
    plain_git("switch", "-q", "main")
    plain_git("tag", "v0.9.0")
    for n in (1, 2):
        (tmp_path / "page.html").write_text(f"{n}\n")
        plain_git("add", "page.html")
        plain_git("commit", "-qm", f"merge {n}")
        plain_git("tag", f"v0.9.{n}")
    plain_git("update-ref", "refs/remotes/origin/main", "HEAD")
    assert mod.change_range() == "refs/tags/v0.9.0..origin/main"
    assert len(plain_git("rev-list", mod.change_range()).split()) == 2
    old = load(ROOT)
    assert old.change_range() == "refs/tags/v0.9.2..origin/main"


def test_the_merge_job_has_node_and_checks_for_npx_before_it_deploys(on: Path) -> None:
    steps = workflow(on)["jobs"]["merge"]["steps"]
    assert [step.get("uses", "").split("@")[0] for step in steps[:3]] == ["actions/checkout", "actions/setup-python", "actions/setup-node"]
    run = steps[-1]["run"]
    assert run.index("command -v npx") < run.index("GOOGLE_APPLICATION_CREDENTIALS") < run.index("release_merge.py run")


def tag_step(site: Site, root: Path, sha: str, tmp: Path) -> subprocess.CompletedProcess:
    """The candidate's step "Create the tag if it is missing" as release.yml renders it, run for a push of `sha`."""
    step = next(s for s in workflow(root)["jobs"]["tag"]["steps"] if s.get("id") == "t")
    git(site.clone, "checkout", "-q", "--force", "--detach", sha)
    if not (site.clone / "scripts").exists():       # the rendered scripts, kept out of the test repository's commits
        (site.clone / "scripts").symlink_to(root / "scripts")
        with (site.clone / ".git/info/exclude").open("a") as fh:
            fh.write("scripts\n")
    env = {**os.environ, "GITHUB_REF": "refs/heads/main", "GITHUB_SHA": sha, "GITHUB_EVENT_NAME": "push",
           "GITHUB_OUTPUT": str(tmp / "tag-output"), "INPUT_TAG": "", "RELEASE_CONFIG": site.env["RELEASE_CONFIG"],
           "HAS_SA": "true"}
    return subprocess.run(["bash", "-c", step["run"]], cwd=site.clone, env=env, capture_output=True, text=True, timeout=120)


def test_the_candidates_tag_job_asks_before_it_makes_the_tag(on: Path, site: Site, tmp_path: Path) -> None:
    def script(root: Path) -> str:
        return next(s for s in workflow(root)["jobs"]["tag"]["steps"] if s.get("id") == "t")["run"]

    ask = 'python3 scripts/release_merge.py guard "$SHA"'
    assert script(on).index("git fetch --tags origin") < script(on).index(ask) < script(on).index('git tag -a "$TAG"')
    assert "release_merge.py" not in script(ROOT)
    # A /ship release that just merged is tagged as before.
    release = site.merge(8, "Release 1.5.0", VERSION="1.5.0\n", **{"site/version.txt": "1.5.0\n"})
    done = tag_step(site, on, release, tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr
    assert site.tags()["v1.5.0"] == release and "tag=v1.5.0\n" in (tmp_path / "tag-output").read_text()
    assert tag_step(site, on, release, tmp_path).returncode == 0          # its retry finds the tag


def test_a_tag_made_by_hand_after_an_unfinished_ship_release_is_named_with_the_way_out(on: Path, site: Site, tmp_path: Path) -> None:
    """A /ship release that was never tagged, a later merge tagged by hand with a lower version, another merge.
    VERSION on main is still the unfinished release, so a start by hand takes the candidate's jobs and stops at
    the tag job. Its message has to name what gets the repository out of that state."""
    release = site.merge(8, "Release 1.5.0", VERSION="1.5.0\n", **{"site/version.txt": "1.5.0\n"})
    later = site.merge(9, "Reword the footer")
    git(site.clone, "tag", "-a", "v1.4.1", "-m", "v1.4.1", later)
    git(site.clone, "push", "-q", "origin", "refs/tags/v1.4.1")
    site.merge(10, "Fix the header link")
    done = tag_step(site, on, release, tmp_path)
    assert done.returncode == 1 and "v1.5.0" not in site.tags()
    assert ("v1.4.1 was released after this commit and contains it" in done.stdout
            and "VERSION on main is still this unfinished release and v1.4.1 was tagged by hand on a later commit: "
                "delete that tag, then start the workflow again" in done.stdout)
    git(site.clone, "push", "-q", "origin", ":refs/tags/v1.4.1")
    git(site.clone, "tag", "-d", "v1.4.1")
    done = tag_step(site, on, release, tmp_path)
    assert done.returncode == 0 and site.tags()["v1.5.0"] == release, done.stdout + done.stderr


def test_an_old_ship_run_whose_revert_was_released_is_not_deployed_again(on: Path, site: Site, tmp_path: Path, monkeypatch, capsys) -> None:
    """#431: a /ship release whose tag was never made, its revert released on merge, and then the old run run
    again. Its VERSION is above every tag and no tag is newer, so only the history says it was overtaken. The
    route job's checkout holds two commits."""
    out = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    git(site.origin, "config", "uploadpack.allowAnySHA1InWant", "true")

    def shallow_route(sha: str, name: str) -> str:
        job = tmp_path / name                       # as actions/checkout with fetch-depth 2 leaves it
        git(tmp_path, "init", "-q", str(job))
        git(job, "remote", "add", "origin", site.origin.as_uri())
        git(job, "fetch", "-q", "--depth", "2", "origin", sha)
        git(job, "checkout", "-q", "--detach", "FETCH_HEAD")
        assert git(job, "rev-parse", "--is-shallow-repository") == "true"
        out.write_text("")
        monkeypatch.setenv("GITHUB_SHA", sha)
        monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
        monkeypatch.chdir(job)
        try:
            assert site.mod.main(["release_merge.py", "route"]) == 0
        finally:
            monkeypatch.chdir(site.clone)
        return out.read_text()

    site.merge(7, "Reword the footer")
    release = site.merge(8, "Release 1.5.0", VERSION="1.5.0\n", **{"site/version.txt": "1.5.0\n"})
    assert shallow_route(release, "first") == "path=candidate\n"          # the release PR just merged: /ship's own run
    assert site.mod.main(["release_merge.py", "guard", release]) == 0      # its tag job failed, v1.5.0 was never made
    git(site.clone, "checkout", "-q", "--detach", release)
    git(site.clone, "revert", "--no-edit", release)
    git(site.clone, "push", "-q", "origin", "HEAD:main")
    revert = git(site.clone, "rev-parse", "HEAD")
    site.titles[9] = (revert, "Revert the release")
    assert shallow_route(revert, "second") == "path=merge\n"
    assert site.run(revert) == 0 and site.tags()["v1.4.1"] == revert and "v1.5.0" not in site.tags()
    capsys.readouterr()
    # The old run, run again: by "Re-run all jobs" (a new route) and by "Re-run failed jobs" (the old route, the guard).
    assert shallow_route(release, "third") == "path=merge\n"
    # A runner that keeps its workspace: an earlier job's checkout of the revert left its cut above the release.
    kept = tmp_path / "kept"
    git(tmp_path, "init", "-q", str(kept))
    git(kept, "remote", "add", "origin", site.origin.as_uri())
    git(kept, "fetch", "-q", "--depth", "1", "origin", revert)
    git(kept, "fetch", "-q", "--depth", "2", "origin", release)
    git(kept, "checkout", "-q", "--detach", release)
    assert revert in (kept / ".git/shallow").read_text()
    out.write_text("")
    monkeypatch.setenv("GITHUB_SHA", release)
    monkeypatch.chdir(kept)
    try:
        assert site.mod.main(["release_merge.py", "route"]) == 0 and out.read_text() == "path=merge\n"
    finally:
        monkeypatch.chdir(site.clone)
    assert site.mod.main(["release_merge.py", "guard", release]) == 1
    assert ("v1.4.1 was released after this commit and contains it: releasing it again would put an older commit "
            "over what is live. This job made no tag and deployed nothing. To release main as it is now, start the "
            "Release workflow by hand.") in capsys.readouterr().out
    # The tag job as release.yml renders it asks first, so the old run makes no v1.5.0 that would become "the
    # previous release" a later failed merge is put back to.
    done = tag_step(site, on, release, tmp_path)
    assert done.returncode == 1 and "v1.4.1 was released after this commit and contains it" in done.stdout
    assert "v1.5.0" not in site.tags() and site.releases() == ["v1.4.1"]
    assert site.run(release) == 0 and "nothing to do, v1.4.1 is newer and contains this commit." in capsys.readouterr().out
    assert site.serves() == ("Reword the footer", "1.4.1")


def test_a_command_that_ran_out_of_time_is_reported_with_its_reason(site: Site, capsys) -> None:
    """subprocess gives the output of a command it stopped as bytes, also where text was asked for."""
    def slow(*args, check=True):
        raise subprocess.TimeoutExpired(["git", *args], 180, stderr=b"fatal: unable to access the remote\n")

    site.mod.git = slow
    assert site.mod.main(["release_merge.py", "guard", site.first]) == 1
    out = capsys.readouterr()
    assert "timed out after 180 seconds: fatal: unable to access the remote" in out.out and "Traceback" not in out.out + out.err


def test_the_guard_names_a_version_it_cannot_read(site: Site, capsys) -> None:
    sha = site.merge(7, "Release by hand", VERSION="1.5\n")
    assert site.mod.main(["release_merge.py", "guard", sha]) == 1
    out = capsys.readouterr()
    assert (f"::error::Release on merge failed: VERSION of {sha[:12]} does not hold X.Y.Z, so this release cannot be "
            "told from a newer one. This job made no tag and deployed nothing") in out.out and "Traceback" not in out.out + out.err


def test_a_tag_another_run_took_makes_the_rerun_release_the_next_version(site: Site, capsys) -> None:
    """Two runs deployed for the same version (a run by hand beside a merge's): the tag of the first stands on
    another commit. The message says what the rerun does, and the rerun does it."""
    first, second = site.merge(7, "Reword the footer"), site.merge(8, "Fix the header link")
    real = site.mod.publish

    def taken(tag, sha, text):
        git(site.clone, "tag", "-a", tag, "-m", tag, first)          # the other run finished in between
        git(site.clone, "push", "-q", "origin", f"refs/tags/{tag}")
        site.mod.publish = real
        return real(tag, sha, text)

    site.mod.publish = taken
    assert site.run(second) == 1
    assert ("::error::v1.4.1 is live, but its tag or its notes could not be written (v1.4.1 exists at " in (said := capsys.readouterr().out)
            and "Run this run again: it finds that tag, and releases this tree as the next version unless the tagged "
                "commit already contains it." in said)
    assert site.run(second) == 0 and site.tags()["v1.4.2"] == second and site.serves() == ("Fix the header link", "1.4.2")


def test_the_candidates_deploy_job_asks_again_before_it_deploys(on: Path, site: Site, capsys) -> None:
    def names(root: Path) -> list[str]:
        return [step.get("name", step.get("uses", "")) for step in workflow(root)["jobs"]["deploy"]["steps"]]

    with_key = names(on)
    assert with_key.index("Refuse a release that merges have overtaken") == with_key.index("Deploy the verified commit to Firebase Hosting") - 1
    assert "Refuse a release that merges have overtaken" not in names(ROOT)
    step = next(s for s in workflow(on)["jobs"]["deploy"]["steps"] if s.get("name", "").startswith("Refuse"))
    assert step["run"] == 'python3 scripts/release_merge.py guard "$RELEASE_SHA"'
    # While the /ship release is the newest, its own retry deploys as before.
    assert site.mod.main(["release_merge.py", "guard", site.first]) == 0 and not capsys.readouterr().out


def test_a_revert_of_a_ship_release_is_released_on_merge(site: Site, tmp_path: Path, monkeypatch) -> None:
    """The release workflow's own rollback is a `git revert` of the release commit. It lowers VERSION below the
    newest tag, and it has to go live: as the next patch, like any other merge."""
    out = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    release = site.merge(7, "Release 1.5.0", VERSION="1.5.0\n", **{"site/version.txt": "1.5.0\n"})
    git(site.clone, "tag", "-a", "v1.5.0", "-m", "v1.5.0", release)
    git(site.clone, "push", "-q", "origin", "refs/tags/v1.5.0")
    site.deploy_now(release)
    git(site.clone, "revert", "--no-edit", release)
    git(site.clone, "push", "-q", "origin", "HEAD:main")
    revert = git(site.clone, "rev-parse", "HEAD")
    site.titles[8] = (revert, "Revert the release")
    assert git(site.clone, "show", f"{revert}:VERSION") == "1.4.0"
    monkeypatch.setenv("GITHUB_SHA", revert)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    assert site.mod.main(["release_merge.py", "route"]) == 0 and out.read_text() == "path=merge\n"
    assert site.run(revert) == 0
    assert site.serves() == ("one", "1.5.1") and site.tags()["v1.5.1"] == revert


def test_a_command_that_hangs_is_ended_with_everything_it_started(site: Site, tmp_path: Path, capsys) -> None:
    """A deployment that outlives its time must not finish after the previous release is back."""
    import time
    late = tmp_path / "late"
    hangs = f'( sleep 2; touch "{late}"; cp site/* "$LIVE"/ ) & sleep 30'
    flag = tmp_path / "hung-once"
    once = f'if [ ! -e "{flag}" ]; then touch "{flag}"; {hangs}; fi; {DEPLOY}'
    site.mod.DEPLOY_TIMEOUT = 0.5
    sha = site.merge(7, "Reword the footer")
    assert site.run(sha, DEPLOY_COMMAND=once) == 1
    out = capsys.readouterr().out
    assert "v1.4.1 is not released: the deploy command ended with exit 124." in out and "v1.4.0 is live again" in out
    time.sleep(3)
    assert not late.exists() and site.serves() == ("one", "1.4.0")


def test_a_version_file_that_cannot_take_a_version_is_a_reported_reason(tmp_path: Path, monkeypatch, capsys) -> None:
    root = render({**ON, "version_file": "site/version.json"})
    site = Site(tmp_path, root, monkeypatch, "site/version.json")
    sha = site.merge(7, "Break the marker", **{"site/version.json": "[1, 2]\n"})
    assert site.run(sha) == 1
    out = capsys.readouterr().out
    assert "v1.4.1 is not released: version 1.4.1 could not be written into the tree of" in out and "v1.4.0 is live again" in out
    assert git(site.clone, "rev-parse", "HEAD") == sha


def test_an_empty_version_file_line_still_renders_without_the_key() -> None:
    """`version_file:` with nothing after it is null. Without the key nothing reads it as text."""
    plain = {**sync.OPTIONAL, **EXAMPLE, "version_file": None}
    assert ".github/workflows/release.yml" in sync.rendered_files(sync.derive(plain))
    with pytest.raises(ValueError, match="^release_on_merge: version_file must be a path"):
        sync.derive({**COMPLETE, "version_file": None})


def test_the_build_skill_does_not_send_a_site_that_releases_on_merge_to_ship(on: Path) -> None:
    with_key, without = ((root / ".claude/skills/build/SKILL.md").read_text() for root in (on, ROOT))
    assert "then `/ship` to release it" not in with_key and with_key.count("released by itself") == 2
    assert without.count("then `/ship` to release it") == 2 and "released by itself" not in without
    assert len(with_key.splitlines()) == len(without.splitlines())
    ship = (on / ".claude/skills/ship/SKILL.md").read_text()
    assert "since the last reachable version tag" not in ship and "as `range` gives them" in ship


def test_a_previous_tree_the_version_cannot_be_written_into_is_reported_and_not_a_crash(site: Site, capsys) -> None:
    """The version file moved since the previous release: the way back fails, and the run says so in its
    own words, back on the event's commit."""
    git(site.clone, "checkout", "-q", "--force", "main")
    git(site.clone, "mv", "site", "public")
    sha = commit(site.clone, {"site/version.txt": "1.4.0\n", "site/index.html": "moved\n", "public/index.html": "one\n"})
    site.titles[7] = (sha, "Move the site")
    assert site.run(sha, SMOKE_COMMAND="exit 1") == 1
    out = capsys.readouterr().out
    assert "v1.4.1 is not released: the smoke command ended with exit 1." in out
    assert "v1.4.0 is live again" in out          # the previous tree still has site/: the way back works here
    # Now the other way round: the previous release has no folder for the version file at all.
    git(site.clone, "checkout", "-q", "--force", sha)
    config = json.loads(os.environ["RELEASE_CONFIG"])
    monkeypatch_env = {"RELEASE_CONFIG": json.dumps({**config, "version_file": "elsewhere/version.txt"})}
    assert site.run(sha, SMOKE_COMMAND="true", **monkeypatch_env) == 1
    out = capsys.readouterr().out
    assert "v1.4.1 is not released: version 1.4.1 could not be written into the tree of" in out
    assert "v1.4.0 could not be put back: version 1.4.0 could not be written into the tree of" in out
    assert git(site.clone, "rev-parse", "HEAD") == sha and site.tags() == {"v1.4.0": site.first}
