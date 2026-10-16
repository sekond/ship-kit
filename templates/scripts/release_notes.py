#!/usr/bin/env python3
"""Print the release-notes section for one version, read from the repo's notes file.

Used by .github/workflows/release.yml so the GitHub Release body and the committed
notes file can never drift: there is one text, stored in the repo, quoted at publish
time. Handles both house styles:

    ## [1.4.0] - 2026-07-12          (Keep a Changelog)
    # StockScore v1.17.15 Release Notes

Exits non-zero if the version has no section — a release with no notes is a bug, and
failing here is cheaper than publishing an empty release.

Usage: release_notes.py <notes-file> <version>
"""
import re
import sys


def extract(text: str, version: str) -> str:
    lines = text.splitlines()
    start = None
    level = 0
    for i, line in enumerate(lines):
        m = re.match(r"^(#{1,3})\s+(.*)$", line)
        if not m:
            continue
        # Match the version as a whole token: 1.2.3 must not match 1.2.30.
        if re.search(r"(?<![\d.])" + re.escape(version) + r"(?![\d.])", m.group(2)):
            start, level = i + 1, len(m.group(1))
            break
    if start is None:
        return ""

    body = []
    for line in lines[start:]:
        m = re.match(r"^(#{1,3})\s+", line)
        if m and len(m.group(1)) <= level:
            break
        if line.strip() == "---":
            break
        body.append(line)
    return "\n".join(body).strip()


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    path, version = sys.argv[1], sys.argv[2].lstrip("v")
    with open(path, encoding="utf-8") as fh:
        notes = extract(fh.read(), version)
    if not notes:
        print(f"no section for version {version} in {path}", file=sys.stderr)
        return 1
    print(notes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
