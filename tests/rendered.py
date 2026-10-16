"""Render the templates once with the example config, so tests read what a repo gets."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import yaml

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT))
import sync  # noqa: E402

_cfg = {**sync.OPTIONAL, **yaml.safe_load((Path(__file__).parent / "example.ship-kit.yml").read_text())}
ROOT = Path(tempfile.mkdtemp(prefix="ship-kit-rendered-"))
for rel, text in sync.rendered_files(_cfg).items():
    (ROOT / rel).parent.mkdir(parents=True, exist_ok=True)
    (ROOT / rel).write_text(text)
