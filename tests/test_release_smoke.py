"""The version check runs independently of repository-specific smoke commands."""
from unittest.mock import patch

import pytest

from rendered import ROOT, render
from test_release_deploy_check import _jobs, _load

URL = "https://example.org/build"


@pytest.mark.parametrize("response,expected", [
    ((200, b"1.2.2\n"), 1),
    ((200, b"1.2.3\n"), 0),
    ((200, b'{"version":"1.2.3","name":"demo"}'), 0),
    ((200, b'{"version":"1.2.2"}'), 1),
    ((200, b'{"other":"1.2.3"}'), 1),
    ((200, b""), 1),
    ((200, b"<html>1.2.3</html>"), 1),
    ((301, b"1.2.3"), 1),
    ((404, b""), 1),
    ((503, b"1.2.3"), 1),
    (("error: timeout", b""), 1),
])
def test_live_identity_from_http_response(response, expected):
    smoke = _load(ROOT, "smoke_check")
    with patch.object(smoke, "fetch", return_value=response) as fetch:
        assert smoke.main(["--live-version-url", URL, "--expect-version", "1.2.3"]) == expected
        fetch.assert_called_once_with(URL)


@pytest.mark.parametrize("workflow,command", [("deploy.yml", ""), ("deploy.yml", "true"), ("", "true")])
def test_live_identity_is_an_unconditional_step_before_custom_smoke(workflow, command):
    job = _jobs(render({"deploy_workflow": workflow, "smoke_command": command, "live_version_url": URL}))["smoke"]
    assert job["env"]["LIVE_VERSION_URL"] == URL
    assert job["env"]["VERSION"] == "${{ needs.tag.outputs.version }}"
    steps = job["steps"]
    assert steps[0]["with"]["ref"] == "${{ needs.tag.outputs.sha }}"
    marker = next(step for step in steps if "--live-version-url" in step.get("run", ""))
    assert marker["run"] == 'python3 scripts/smoke_check.py --live-version-url "$LIVE_VERSION_URL" --expect-version "$VERSION"'
    assert "if" not in marker and "continue-on-error" not in marker
    assert steps.index(marker) < steps.index(next(step for step in steps if "SMOKE_COMMAND" in step.get("run", "")))


def test_publication_only_makes_no_production_claim():
    root = render({"publication_only": True, "deploy_workflow": "", "smoke_command": "", "live_version_url": ""})
    steps = _jobs(root)["smoke"]["steps"]
    assert len(steps) == 1 and "Publication only" in steps[0]["run"]


def test_sitemap_and_relative_version_url_remain_supported():
    smoke = _load(ROOT, "smoke_check")
    with patch.object(smoke, "fetch", side_effect=[(200, b"<loc>https://example.org/</loc>"),
                                                  (200, b"ok"), (200, b"1.2.3")]) as fetch:
        assert smoke.main(["--base", "https://example.org", "--version-url", "/build", "--expect-version", "1.2.3"]) == 0
        assert fetch.call_count == 3 and fetch.call_args.args == (URL,)
