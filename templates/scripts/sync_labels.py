#!/usr/bin/env python3
"""Make the repo's labels match .github/labels.yml. Requires the gh CLI.

Additive by design: it creates what is missing and corrects colour and description on
what exists. It never deletes a label — a label you added by hand is data, and this
script is not entitled to throw it away. Remove one with `gh label delete` yourself.

Usage: sync_labels.py [--dry-run]
"""
import json
import subprocess
import sys
from pathlib import Path

import yaml

LABELS_FILE = Path(__file__).resolve().parent.parent / ".github" / "labels.yml"


def gh(*args: str) -> str:
    return subprocess.run(["gh", *args], capture_output=True, text=True, check=True).stdout


def main() -> int:
    dry = "--dry-run" in sys.argv
    wanted = yaml.safe_load(LABELS_FILE.read_text(encoding="utf-8"))
    # GitHub treats label names case-insensitively for uniqueness: creating "chore" where
    # "CHORE" exists is a 422, not a duplicate. Match the same way, and rename the existing
    # label to the canonical casing — a rename keeps every issue already carrying it.
    existing = {label["name"].lower(): label for label in json.loads(gh("label", "list", "--json", "name,color,description", "--limit", "200"))}

    for label in wanted:
        # str() and zero-pad defensively: an unquoted all-digit colour in labels.yml
        # arrives here as an int, and the API rejects it with a 422.
        name = label["name"]
        color = str(label["color"]).zfill(6)
        desc = label.get("description", "")
        current = existing.get(name.lower())
        if (
            current
            and current["name"] == name
            and current["color"].lower() == color.lower()
            and (current.get("description") or "") == desc
        ):
            continue
        print(f"{'edit' if current else 'create'} {name}")
        if dry:
            continue
        if current:
            gh("label", "edit", current["name"], "--name", name, "--color", color, "--description", desc)
        else:
            gh("label", "create", name, "--color", color, "--description", desc, "--force")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
