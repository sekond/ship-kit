"""The kit's own CI and the runner setup it ships (#15).

ship-kit's Tests job was refused with the rest of the account's jobs in October 2026, because
its own workflow hard-coded `ubuntu-latest` while the templates it renders already read the
RUNNER switch. `runner/` sets up the PC's runners for any repository, one Linux user per
area, so work and private jobs never share a home directory.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

KIT = Path(__file__).resolve().parent.parent
SWITCH = "${{ vars.RUNNER || 'ubuntu-latest' }}"
SETUP = KIT / "runner" / "setup-runner.sh"


def test_the_kits_own_jobs_take_their_runner_from_the_switch() -> None:
    workflows = sorted((KIT / ".github" / "workflows").glob("*.yml"))
    assert workflows
    for path in workflows:
        for name, job in yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"].items():
            if name == "shard-hosted":
                # The suite's hosted half runs on GitHub's runners on purpose; the `test` job runs
                # it on the switch's runner when GitHub refuses it (test.yml).
                assert job.get("runs-on") == "ubuntu-latest", job.get("runs-on")
                continue
            assert job.get("runs-on") == SWITCH, f"{path.name} job {name}: {job.get('runs-on')!r}"


def test_each_area_has_its_own_user_and_label() -> None:
    script = SETUP.read_text(encoding="utf-8")
    users = dict(re.findall(r"^\s*(work|private)\) RUNNER_USER=\"([a-z-]+)\"", script, re.M))
    assert users == {"work": "ghrunner", "private": "ghrunner-private"}
    assert 'LABEL="pc-$AREA"' in script
    assert 'chmod 0750 "$home"' in script, "a home other users can read would mix the areas"


def test_docker_is_rootless_only() -> None:
    script = SETUP.read_text(encoding="utf-8")
    assert "dockerd-rootless-setuptool.sh install" in script
    assert "usermod -aG docker" not in script and "--groups docker" not in script
    assert "systemctl disable --now docker.service docker.socket" in script


def test_node_is_pinned_and_checked_before_it_is_unpacked() -> None:
    # FirebaseExtended/action-hosting-deploy calls npx, which GitHub's images ship and the
    # runner lacked: the first hosting deploy on the PC failed with "Unable to locate
    # executable file: npx" (#17).
    script = SETUP.read_text(encoding="utf-8")
    version = re.search(r'^NODE_VERSION="(\d+\.\d+\.\d+)"$', script, re.M)
    assert version and version.group(1).startswith("24."), "pin a Node 24 release"
    assert re.search(r'^NODE_SHA256="[0-9a-f]{64}"$', script, re.M)
    assert "https://nodejs.org/dist/v$NODE_VERSION/node-v$NODE_VERSION-linux-x64.tar.xz" in script
    check = script.index('echo "$NODE_SHA256  $node_tarball" | sha256sum -c -')
    unpack = script.index('tar -xJf "$node_tarball" -C /usr/local ')
    assert check < unpack, "the checksum is verified before anything is unpacked"
    assert 'rm -f "$node_tarball"' in script[check:unpack], "a bad download is removed"
    # Top level, outside the base mark: a PC set up before this change installs it on its next run.
    assert re.search(r'^if \[\[ "\$\(/usr/local/bin/node --version', script, re.M)


def _bash() -> str:
    exe = shutil.which("bash")
    if not exe:  # pragma: no cover
        pytest.skip("bash not available")
    return exe


def test_the_wsl_conf_check_is_stable_once_written(tmp_path: Path) -> None:
    # `$(cat file)` drops the trailing newline; comparing against a value that ends in one
    # rewrote the file on every run, so the setup never got past its first pass.
    lines = SETUP.read_text(encoding="utf-8").splitlines()
    want = next(l for l in lines if l.startswith("want_conf="))
    check = next(l for l in lines if l.startswith('if [[ "$(cat /etc/wsl.conf'))
    conf = tmp_path.as_posix() + "/wsl.conf"
    snippet = "\n".join([
        want,
        f"printf '%s' \"$want_conf\" > '{conf}'",
        check.replace("/etc/wsl.conf", conf) + " echo rewrite; else echo stable; fi",
    ])
    out = subprocess.run([_bash(), "-c", snippet], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "stable"


def test_a_token_piped_from_powershell_loses_its_line_ending() -> None:
    # PowerShell pipes CRLF; a token with a CR in it fails registration with no clear error.
    line = next(l for l in SETUP.read_text(encoding="utf-8").splitlines() if l.strip().startswith('token="${token'))
    out = subprocess.run([_bash(), "-c", f"read -r token; {line.strip()}; printf '[%s]' \"$token\""],
                         input="AB12CD\r\n", capture_output=True, text=True, timeout=30)
    assert out.stdout == "[AB12CD]"


def test_the_setup_script_parses() -> None:
    out = subprocess.run([_bash(), "-n", str(SETUP)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
