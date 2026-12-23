#!/usr/bin/env python3
"""Check staged Git blobs, or every changed version in a pull request."""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path


# Scan bytes, including files Git treats as binary. Never print a matching line.
CREDENTIAL = re.compile(
    rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----"
    rb"|gh[pousr]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{40,}"
    rb"|(?:AKIA|ASIA)[A-Z0-9]{16}|AIza[A-Za-z0-9_-]{35}"
    rb"|\bsk[-_][A-Za-z0-9_-]{20,}|xox[baprs]-[A-Za-z0-9-]{20,}"
    rb"""|(?i:\b(?:api[_-]?key|access[_-]?token|password|client[_-]?secret|secret[_-]?key|aws_secret_access_key)\b"""
    rb"""['"]?[ \t]*[:=][ \t]*['"]?[a-z0-9_+./=-]{20,})"""
)
CONFLICT = re.compile(rb"^(?:<{7}|>{7})(?:[ \t]|\r?$)", re.M)


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args], stderr=subprocess.DEVNULL)


def install() -> None:
    # A configured path may be global or shared with unrelated repositories.
    configured = subprocess.run(["git", "config", "--get", "core.hooksPath"], capture_output=True)
    if configured.returncode != 1:
        sys.exit("Cannot install with a custom hooks path. See docs/agents/commit-checks.md.")
    hook = Path(os.fsdecode(git("rev-parse", "--git-path", "hooks/pre-commit").rstrip(b"\n")))
    hook.parent.mkdir(exist_ok=True, parents=True)
    try:
        with hook.open("x", newline="\n") as out:
            out.write("#!/bin/sh\nexec python3 -I scripts/check_commit.py\n")
    except FileExistsError:
        sys.exit("Existing pre-commit hook preserved. See docs/agents/commit-checks.md.")
    hook.chmod(0o755)
    print("Installed ship-kit pre-commit hook.")


def changes(commits: list[str] | None) -> dict[bytes, bytes]:
    # --raw -z gives pairs of object metadata and literal filenames. Renames
    # become delete + add. Scan each unique blob once, skipping submodule links.
    options = ["--raw", "-z", "--no-abbrev", "--no-renames", "--diff-filter=AMTU", "--no-color"]
    if commits:
        base, head = commits
        if not all(re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", oid) for oid in commits):
            sys.exit("Expected full base and head commit IDs.")
        if git("rev-parse", "--is-shallow-repository").strip() != b"false":
            sys.exit("Commit checks need full pull request history.")
        data = git("log", "--format=", "--root", "-m", *options, f"{base}..{head}", "--")
    else:
        data = git("diff", "--cached", *options, "--")
    result = {}
    records = iter(data.split(b"\0"))
    for metadata in records:
        if not metadata:
            continue
        _, mode, _, oid, status = metadata.split()
        name = next(records)
        if status == b"U":
            sys.exit("Resolve staged conflicts before committing.")
        if mode != b"160000":
            result[oid] = name
    return result


def check(blobs: dict[bytes, bytes]) -> int:
    failed = False
    with subprocess.Popen(["git", "cat-file", "--batch"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as reader:
        for oid, name in blobs.items():
            reader.stdin.write(oid + b"\n")
            reader.stdin.flush()
            actual, kind, size = reader.stdout.readline().split()
            if actual != oid or kind != b"blob":
                sys.exit("Unexpected Git object. Commit check incomplete.")
            data = reader.stdout.read(int(size))
            if reader.stdout.read(1) != b"\n":
                sys.exit("Incomplete Git object. Commit check incomplete.")
            for pattern, reason in ((CREDENTIAL, "possible credential"), (CONFLICT, "conflict marker")):
                match = pattern.search(data)
                if match:
                    line = data.count(b"\n", 0, match.start()) + 1
                    path = CREDENTIAL.sub(b"[redacted]", name).decode("utf-8", "replace")
                    print(f"{reason} in {ascii(path)}, line {line} (blob {oid[:12].decode()})", file=sys.stderr)
                    failed = True
        reader.stdin.close()
        if reader.wait():
            sys.exit("Git could not finish reading the requested objects.")
    if failed:
        print("Resolve findings before committing. See docs/agents/commit-checks.md.", file=sys.stderr)
    return int(failed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--install", action="store_true", help="install only if no hook is configured")
    mode.add_argument("--range", nargs=2, metavar=("BASE", "HEAD"), help="scan PR commits")
    args = parser.parse_args()
    try:
        if args.install:
            install()
        else:
            sys.exit(check(changes(args.range)))
    except (OSError, ValueError, StopIteration, subprocess.CalledProcessError):
        sys.exit("Commit checks could not complete. Check repository, hooks path and Git objects.")
