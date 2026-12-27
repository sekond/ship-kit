"""A product repository may run detect-secrets in pre-commit: what the kit renders passes it (#424)."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys

import pytest

from rendered import PROMOTING, ROOT, render

# Release on merge renders lines no other configuration has (#403): a job that names the Firebase secret.
ON_MERGE = {"release_on_merge": True, "deploy_workflow": "", "firebase_project": "demo",
            "version_file": "site/version.txt", "live_version_url": "https://example.org/version.txt"}


def findings(root) -> dict:
    files = sorted(str(path.relative_to(root)) for path in root.rglob("*") if path.is_file())
    done = subprocess.run([sys.executable, "-m", "detect_secrets", "scan", *files], cwd=root,
                          capture_output=True, text=True, check=True)
    return {name: [(row["type"], row["line_number"]) for row in rows]
            for name, rows in json.loads(done.stdout)["results"].items()}


def test_the_rendered_files_pass_detect_secrets() -> None:
    """A finding here turns a sync pull request red in a repository with the hook, and its owner cannot
    fix a rendered line there. A false positive gets `# pragma: allowlist secret` in the template."""
    if importlib.util.find_spec("detect_secrets") is None:
        if os.environ.get("CI"):
            pytest.fail("detect-secrets is not installed: test.yml pins it beside pytest")
        pytest.skip("detect-secrets is not installed (uv run --with detect-secrets==1.5.0 ...)")
    for root in (ROOT, render(PROMOTING), render(ON_MERGE)):
        assert sum(1 for path in root.rglob("*") if path.is_file()) > 40
        assert findings(root) == {}


def test_the_scan_sees_a_secret_without_the_allowlist_comment(tmp_path) -> None:
    """The test above proves nothing if the scan finds nothing at all: the two template lines without
    their comment are found, the workflow's at the line its step's `run:` block starts."""
    pytest.importorskip("detect_secrets")
    for rel in (".github/workflows/issue-link.yml", "scripts/release_candidate.py"):
        text = (ROOT / rel).read_text()
        assert text.count("# pragma: allowlist secret") == 1, rel
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text.replace("# pragma: allowlist secret", ""))
    found = findings(tmp_path)
    assert [kind for kind, _ in found[".github/workflows/issue-link.yml"]] == ["Hex High Entropy String"]
    assert [kind for kind, _ in found["scripts/release_candidate.py"]] == ["Secret Keyword"]
