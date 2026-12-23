"""Render the templates once with the example config, so tests read what a repo gets."""
from __future__ import annotations

import atexit
import shutil
import sys
import tempfile
from pathlib import Path

import yaml

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT))
import sync  # noqa: E402

EXAMPLE = yaml.safe_load((Path(__file__).parent / "example.ship-kit.yml").read_text())

# A repository with an integration branch and a staging hop, two path-filtered deploy
# workflows, a JSON version file and its own notes heading: StockScore's shape.
PROMOTING = {
    **EXAMPLE,
    "integration_branch": "develop",
    "staging_branch": "staging",
    "staging_check": "gh workflow run deploy-staging.yml --ref staging\ngh run watch\n",
    "deploy_workflow": ["deploy-backend.yml", "deploy-frontend.yml"],
    "deploy_paths": {"deploy-backend.yml": ["backend"], "deploy-frontend.yml": ["frontend"]},
    "version_file": "frontend/package.json",
    "notes_file": "RELEASE_NOTES.md",
    "notes_heading": "# Demo vX.Y.Z Release Notes",
    "issue_preflight": "4. **Confirm you are in a worktree.**\n",
    "issue_rules": "- Never bypass a pre-commit hook.\n",
}


def render(overrides: dict | None = None) -> Path:
    """Render the templates with the example config plus `overrides` into a fresh directory."""
    cfg = sync.derive({**sync.OPTIONAL, **EXAMPLE, **(overrides or {})})
    root = Path(tempfile.mkdtemp(prefix="ship-kit-rendered-"))
    # Removed when the test process ends: left behind, one per run, they filled the host's /tmp
    # (a small RAM disk) until every build loop in the tests paused for a full disk.
    atexit.register(shutil.rmtree, root, ignore_errors=True)
    for rel, text in sync.rendered_files(cfg).items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return root


ROOT = render()
