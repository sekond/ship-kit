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
    events = workflow[True]["pull_request"]["types"]
    assert {"opened", "edited", "ready_for_review", "synchronize"} <= set(events)


@pytest.mark.parametrize("kind,verification,ok", [
    ("feature", "", False),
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
