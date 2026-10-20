"""Every kit job takes its runner from the repository's RUNNER variable (#13).

A repository whose GitHub-hosted minutes run out moves to a self-hosted runner by setting one
Actions variable; one that never sets it keeps ubuntu-latest. A hard-coded runner in a
generated file could only be changed by an edit the next sync overwrites.
"""
from __future__ import annotations

import pytest
import yaml

from rendered import PROMOTING, render

SWITCH = "${{ vars.RUNNER || 'ubuntu-latest' }}"


@pytest.mark.parametrize("overrides", [None, PROMOTING], ids=["main", "promoting"])
def test_every_job_takes_its_runner_from_the_switch(overrides: dict | None) -> None:
    workflows = sorted((render(overrides) / ".github" / "workflows").glob("*.yml"))
    assert {p.name for p in workflows} >= {"release.yml", "issue-link.yml"}
    for path in workflows:
        for name, job in yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"].items():
            assert job.get("runs-on") == SWITCH, f"{path.name} job {name}: {job.get('runs-on')!r}"
