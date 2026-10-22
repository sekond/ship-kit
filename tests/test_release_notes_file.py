"""The release notes file lives under $RUNNER_TEMP (#19).

The runner users on the owner's PC share /tmp. A notes file one user left there could not be
overwritten by the other, and Wattlas v2.4.0 stopped at "publish" with "Permission denied".
$RUNNER_TEMP is private to a runner and cleaned between jobs.
"""
from __future__ import annotations

import re

from rendered import render


def test_release_notes_are_written_and_read_under_runner_temp() -> None:
    text = (render() / ".github/workflows/release.yml").read_text(encoding="utf-8")
    assert not re.search(r"(?<![\w.])/tmp/", text), "release.yml names a fixed /tmp path"
    assert text.count('"$RUNNER_TEMP/notes.md"') == 3, "the extract step and both publish commands use it"
