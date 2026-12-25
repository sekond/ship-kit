"""Shared test harness for the serial loop: a rendered repo over a bare origin, a state file for the fake
`gh` and a scenario for the fake `claude` (tests/fakes/). Used by test_build_serial.py and
test_build_preflight.py."""
from __future__ import annotations

import atexit
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

KIT = Path(__file__).resolve().parent.parent
FAKES = Path(__file__).resolve().parent / "fakes"
EXAMPLE = Path(__file__).resolve().parent / "example.ship-kit.yml"

AREAS = ["pipeline", "site", "data"]
# What a session of the tests needs beyond a real one's reach: the fake CLIs (in the kit and in the test
# folder), their state, and the origin, which a fake pushes to when it plays "someone else pushed".
# Reviews run on Claude unless a test says otherwise: the default (the provider that did not write the pull
# request) needs the owner's word for Codex, which Harness.codex() gives.
BASE_BUILD: dict = {"boundary_read": [str(FAKES), "~/fake-clis"], "boundary_write": ["~/state", "~/origin.git"],
                    "reviewer_provider": "claude"}


def git(*args: str, cwd: Path) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def _make_repo(base: Path, build: dict) -> None:
    """A bare origin and a clone with the kit rendered into it, pushed to main."""
    origin, repo = base / "origin.git", base / "repo"
    git("init", "-q", "--bare", "-b", "main", str(origin), cwd=base)
    git("clone", "-q", str(origin), str(repo), cwd=base)
    for k, v in (("user.name", "t"), ("user.email", "t@example.com")):
        git("config", k, v, cwd=repo)
    (repo / "README.md").write_text("repo\n")
    cfg = yaml.safe_load(EXAMPLE.read_text())
    cfg["area_labels"] = [{"name": a, "color": "cccccc", "description": a} for a in AREAS]
    cfg["build"] = {**BASE_BUILD, **build}
    (repo / ".ship-kit.yml").write_text(yaml.safe_dump(cfg))
    subprocess.run([sys.executable, str(KIT / "sync.py"), str(repo)], check=True, capture_output=True)
    git("add", "-A", cwd=repo)
    git("commit", "-q", "-m", "init", cwd=repo)
    git("push", "-q", "-u", "origin", "main", cwd=repo)


_BASE_TEMPLATE: Path | None = None


def get_base_template() -> Path:
    """One rendered repo with the default build block, copied for every test that needs no other."""
    global _BASE_TEMPLATE
    if _BASE_TEMPLATE is None or not _BASE_TEMPLATE.exists():
        base_dir = Path(tempfile.mkdtemp(prefix="ship_kit_base_", dir=os.environ.get("TMPDIR")))
        atexit.register(shutil.rmtree, base_dir, ignore_errors=True)   # per test process, so safe under xdist (#293)
        _make_repo(base_dir, {})
        _BASE_TEMPLATE = base_dir
    return _BASE_TEMPLATE


class Harness:
    def __init__(self, tmp: Path, build: dict | None = None):
        self.tmp = tmp
        self.origin = tmp / "origin.git"
        self.repo = tmp / "repo"
        files = tmp / "state"                 # what the fake CLIs read and write, apart from repo and origin
        files.mkdir(parents=True, exist_ok=True)
        self.state = files / "gh.json"
        self.log = files / "claude.log"
        self.scenario = files / "scenario.json"
        self.red = files / "red"
        if not build:
            base = get_base_template()
            shutil.copytree(base / "origin.git", self.origin)
            shutil.copytree(base / "repo", self.repo)
            git("remote", "set-url", "origin", str(self.origin), cwd=self.repo)
        else:
            _make_repo(tmp, build)
        self.gh = {"issues": {}, "prs": {}, "areas": AREAS}
        self.scenario_data: dict = {}

    def issue(self, n: int, area: str, blocked_by: tuple[int, ...] = (), labels: tuple[str, ...] = ("ready",),
              milestone: str = "m1", files: str = "", needs: str = "", serialise_with: tuple[int, ...] = (),
              extra: str = "") -> None:
        body = f"Refs docs/prd/m1.md\n\nDone when: it works.\n{extra}"
        if serialise_with:
            body += "Serialise with: " + ", ".join(f"#{b}" for b in serialise_with) + "\n"
        if needs:
            body += f"Needs: {needs}\n"
        if files:
            body += f"Files: {files}\n"
        if blocked_by:
            # the form /to-tickets writes, colon included
            body += "Blocked by: " + ", ".join(f"#{b}" for b in blocked_by) + "\n"
        self.gh["issues"][str(n)] = {"title": f"Issue {n}", "body": body, "state": "OPEN",
                                     "labels": ["feature", "P2", area, *labels], "milestone": milestone, "comments": []}

    def env(self, **extra: str) -> dict:
        self.state.write_text(json.dumps(self.gh)) if not self.state.exists() else None
        self.scenario.write_text(json.dumps(self.scenario_data))
        # The real build strips ambient variables. Install fixture-specific fake CLIs on PATH so
        # subprocess tests (including a fresh interpreter) exercise that policy unchanged.
        tools = self.tmp / "fake-clis"
        tools.mkdir(exist_ok=True)
        controls = {"FAKE_GH_STATE": str(self.state), "FAKE_LOG": str(self.log),
                    "FAKE_SCENARIO": str(self.scenario), "FAKE_RED_FLAG": str(self.red), **extra}
        exports = "\n".join(f"export {k}={shlex.quote(v)}" for k, v in controls.items() if k.startswith("FAKE_"))
        # setup-python on the self-hosted runner needs its own shared library to execute
        # these two Python fakes. Restore its search path only inside the fake launchers.
        if "LD_LIBRARY_PATH" in os.environ:
            exports += "\nexport LD_LIBRARY_PATH=" + shlex.quote(os.environ["LD_LIBRARY_PATH"])
        for name in ("gh", "claude", "codex"):
            wrapper = tools / name
            command = shlex.join([sys.executable, str(FAKES / name)])
            wrapper.write_text(f'#!/bin/sh\n{exports}\nexec {command} "$@"\n')
            wrapper.chmod(0o755)
        # The test folder is the home folder and the loop's temp space, wherever pytest put it (CI uses
        # --basetemp under RUNNER_TEMP). A session reaches of it what BASE_BUILD names and its own checkout.
        return {**os.environ, "HOME": str(self.tmp), "TMPDIR": str(self.tmp),
                "PATH": f"{tools}:{os.environ['PATH']}", **controls}

    def codex(self, allowed: bool = True, login: dict | None = None) -> None:
        """The owner's side of a Codex build: a subscription login (next to a key that is billed per use,
        which no session may get) and the repository on the owner's list."""
        folder = self.tmp / ".codex"
        (folder / "packages").mkdir(parents=True, exist_ok=True)
        login = {"auth_mode": "chatgpt", "OPENAI_API_KEY": "sk-billed-per-use", "last_refresh": "2026-12-25",
                 "tokens": {"access_token": "codex-login"}} if login is None else login
        (folder / "auth.json").write_text(json.dumps(login))
        (folder / "config.toml").write_text("# the owner's settings: not a session's\n")
        skill = self.tmp / ".agents/skills/dev"
        skill.mkdir(parents=True, exist_ok=True)
        (skill / "SKILL.md").write_text("---\nname: dev\ndescription: another way of building\n---\n")
        if allowed:
            consent = self.tmp / ".config/claude-build/codex-sessions"
            consent.parent.mkdir(parents=True, exist_ok=True)
            consent.write_text("# the repositories whose builds may start Codex\nrepo\n")
            consent.chmod(0o600)

    # ---- read-back

    def github(self) -> dict:
        return json.loads(self.state.read_text())

    def labels(self, n: int) -> set[str]:
        return set(self.github()["issues"][str(n)]["labels"])

    def comments(self, n: int) -> list[str]:
        return self.github()["issues"][str(n)].get("comments", [])

    def tracking_comments(self) -> list[str]:
        tracking = next(i for i in self.github()["issues"].values() if i["title"] == "Build: m1")
        return tracking["comments"]

    def events(self) -> list[dict]:
        return [json.loads(l) for l in self.log.read_text().splitlines()] if self.log.exists() else []

    def starts(self, role: str) -> int:
        return sum(1 for e in self.events() if e["event"] == "start" and e.get("role") == role)

    def main_files(self) -> list[str]:
        return git("ls-tree", "--name-only", "origin/main", "work/", cwd=self.repo).split()
