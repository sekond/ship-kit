"""Execute the Python embedded in the actual rendered Actions workflow."""
import json
import os
import subprocess
import sys

import pytest
import yaml

from rendered import ROOT

workflow = yaml.safe_load((ROOT / ".github/workflows/issue-link.yml").read_text(encoding="utf-8"))
script = workflow["jobs"]["check"]["steps"][0]["run"].split("\n", 1)[1].rsplit("\nPY", 1)[0]
proof = "Red: pytest tests/test_add failed with KeyError\nGreen: pytest tests/test_add passed"


def test_rechecks_after_push():
    assert workflow["jobs"]["check"]["name"] == "ship-kit-issue-link"
    events = workflow[True]["pull_request"]["types"]
    assert {"opened", "edited", "ready_for_review", "synchronize"} <= set(events)


@pytest.mark.parametrize("kind,verification,ok", [
    ("feature", "", False),
    ("feature", "Red: not run\nGreen: not run", False),
    ("feature", "Red: test was skipped\nGreen: pytest passed", False),
    ("feature", "Red: pytest failed\nGreen: not tested yet", False),
    ("feature", "Red: pytest tests/test_add passed\nGreen: pytest tests/test_add failed", False),
    ("feature", "Red: pytest failed\nGreen: pytest failed", False),
    ("feature", "Red: pytest passed\nGreen: pytest passed", False),
    ("feature", "Red: pytest -q failed (1 failed, 43 passed)\nGreen: pytest -q passed (44 passed)", True),
    ("feature", "Red: pytest -q failed (1 failed)\nGreen: pytest -q passed (44 passed)\n"
                "Not checked: the page on a phone, because no device is attached", True),       # #401: the line is free text
    ("feature", "Red: pytest -q failed (1 failed)\nGreen: pytest -q passed (44 passed)\nNot checked: nothing", True),
    ("feature", "Not checked: the tests were not run, because there are none", False),          # it replaces no evidence
    ("bug", proof, True),
    ("feature", proof, True),
    ("feature", proof.replace("Green:", "After:"), False),
    ("bug", "Not applicable: text only", False),
    ("feature", "Red: TBD\nGreen: none", False),
    ("feature", "<!--\n" + proof + "\n-->", False),
    ("feature", "## Deploy impact\n" + proof, False),
    ("docs", "Not applicable: documentation wording only", True),
    ("docs", "Not applicable: N/A", False),
    ("chore", "Not applicable: Regenerated kit files only", True),
    ("chore", "", False),
])
def test_verification_format(kind, verification, ok):
    body = "Closes #7\n## Changelog line\nNew calculation\n## Verification\n" + verification
    env = {**os.environ, "BODY": body, "HEAD": "issue-7", "BASE": "main",
           "LABELS": json.dumps([kind]), "REPO": "o/r", "PR": "9", "PATH": ""}
    result = subprocess.run([sys.executable, "-c", script], env=env, text=True, capture_output=True)
    assert (result.returncode == 0) == ok, (result.stdout, result.stderr)


def test_wrong_or_ambiguous_closing_link_is_refused():
    for link in ("Closes #10", "Closes #7\nCloses #10", "Refs #7", "<!-- Closes #7 -->"):
        body = f"{link}\n## Changelog line\nNew calculation\n## Verification\n{proof}"
        env = {**os.environ, "BODY": body, "HEAD": "issue-7", "BASE": "main",
               "LABELS": "[]", "REPO": "o/r", "PR": "9", "PATH": ""}
        assert subprocess.run([sys.executable, "-c", script], env=env, capture_output=True).returncode == 1
