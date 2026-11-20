#!/usr/bin/env python3
"""File the validation milestone of the serial build loop in a repository (standard library and `gh` only).

    python3 tests/validation/file_milestone.py --repo sekond/playground --dry-run
    python3 tests/validation/file_milestone.py --repo sekond/playground
    python3 tests/validation/file_milestone.py --repo sekond/playground --title "validation 1 replay 2"
    python3 tests/validation/file_milestone.py --repo sekond/playground --data tests/validation/validation_2.json

Reads tests/validation/validation_1.json (or --data), checks everything first (no milestone of that title,
open or closed; every label exists; the repository's default branch does not already contain what the
issues add, and does contain what the data file's `requires` names), then creates the milestone and files the issues blockers first, each `#{KEY}` in a body replaced by the
number of the issue filed for that key, with the `ready` label when the repository has it. `--dry-run` does
the same reads, prints exactly what it would create, and writes nothing. Afterwards it prints the command
that starts the loop on the milestone.
"""
from __future__ import annotations

import argparse
import json
import re
import shlex
import subprocess
import sys
from pathlib import Path

DATA = Path(__file__).resolve().parent / "validation_1.json"
KEY_REF = re.compile(r"#\{([A-Za-z0-9_-]+)\}")


class Refused(Exception):
    pass


def gh(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *args], capture_output=True, text=True, timeout=120)


def json_values(text: str) -> list:
    """Every JSON value in `text`, lists flattened: `gh api --paginate` may print one array per page."""
    out, dec, i = [], json.JSONDecoder(), 0
    while True:
        while i < len(text) and text[i].isspace():
            i += 1
        if i >= len(text):
            return out
        value, i = dec.raw_decode(text, i)
        out.extend(value if isinstance(value, list) else [value])


def keys_blocking(issue: dict) -> list[str]:
    return KEY_REF.findall("\n".join(issue["body"]))


def filing_order(issues: list[dict]) -> list[dict]:
    """Blockers before the issues that name them, otherwise the order of the file. Unknown key or cycle: refused."""
    by_key = {i["key"]: i for i in issues}
    done: list[str] = []

    def visit(key: str, path: tuple) -> None:
        if key in done:
            return
        if key in path:
            raise Refused(f"`Blocked by` cycle: {' -> '.join(path + (key,))}")
        for dep in keys_blocking(by_key[key]):
            if dep not in by_key:
                raise Refused(f"{key} names #{{{dep}}}, which is not a key in the data file")
            visit(dep, path + (key,))
        done.append(key)

    for issue in issues:
        visit(issue["key"], ())
    return [by_key[k] for k in done]


def body_text(issue: dict, numbers: dict[str, str]) -> str:
    return KEY_REF.sub(lambda m: f"#{numbers.get(m.group(1), '<' + m.group(1) + '>')}", "\n".join(issue["body"]))


def check_milestone(repo: str, title: str) -> str | None:
    """Refused when a milestone of that title exists (GitHub rejects a second one, closed or not); a failed
    read is returned as a warning."""
    r = gh("api", "--paginate", f"repos/{repo}/milestones?state=all&per_page=100")
    if r.returncode:
        return f"could not read the milestones of {repo}: {(r.stderr or r.stdout).strip()[-200:]}"
    for m in json_values(r.stdout):
        if m.get("title") == title:
            state = m.get("state", "open")
            how = f'File it again under a new title: --title "{title} replay 2" (or the next free number).'
            if state == "open":
                raise Refused(f"an OPEN milestone `{title}` already exists in {repo} (#{m.get('number')}); "
                              f"this script never adds to one. {how}")
            raise Refused(f"a closed milestone `{title}` exists in {repo}; GitHub refuses a second one of the "
                          f"same title. {how}")
    return None


def repo_labels(repo: str) -> set[str] | None:
    r = gh("label", "list", "-R", repo, "--limit", "500", "--json", "name")
    if r.returncode:
        return None
    return {row["name"] for row in json_values(r.stdout)}


def baseline_problems(repo: str, issues: list[dict]) -> tuple[list[str], list[str]]:
    """(already there, unreadable): the default branch must not contain what an issue adds, or the replay
    would test nothing (see README, Replay)."""
    there, unreadable, cache = [], [], {}
    for issue in issues:
        for cond in issue.get("baseline_absent", []):
            path = cond["path"]
            if path not in cache:
                r = gh("api", "-H", "Accept: application/vnd.github.raw+json", f"repos/{repo}/contents/{path}")
                if r.returncode == 0:
                    cache[path] = r.stdout
                elif "404" in (r.stderr + r.stdout):
                    cache[path] = None                       # no such file
                else:
                    cache[path] = False
                    unreadable.append(f"{path}: {(r.stderr or r.stdout).strip()[-120:]}")
            content = cache[path]
            if content is False:
                continue
            text = cond.get("text")
            if text is None and content is not None:
                there.append(f"{issue['key']}: {path} exists")
            elif text is not None and content and text in content:
                there.append(f"{issue['key']}: {path} already contains {text!r}")
    return there, unreadable


def missing_requirements(repo: str, requires: list[dict]) -> tuple[list[str], list[str]]:
    """(missing, unreadable): what the default branch must already contain before the milestone tests
    anything, such as validation 2's preparation PR (see README)."""
    missing, unreadable = [], []
    for cond in requires:
        r = gh("api", "-H", "Accept: application/vnd.github.raw+json", f"repos/{repo}/contents/{cond['path']}")
        if r.returncode and "404" not in (r.stderr + r.stdout):
            unreadable.append(f"{cond['path']}: {(r.stderr or r.stdout).strip()[-120:]}")
        elif r.returncode or cond.get("text", "") not in r.stdout:
            missing.append(cond["path"] + (f" with {cond['text']!r}" if cond.get("text") else ""))
    return missing, unreadable


def start_command(repo: str, title: str) -> str:
    """The installed system unit first (#243: it hides Docker, ~/server and the rest), the fallback after."""
    name = repo.split("/", 1)[1]
    quoted = title.replace("\\", "\\\\").replace('"', '\\"')
    return (f"# with claude-config's system unit claude-build-serial@ installed (the normal start since #243):\n"
            f"mkdir -p ~/.config/claude-build\n"
            f"printf 'MILESTONE=\"%s\"\\n' {shlex.quote(quoted)} > ~/.config/claude-build/{name}.env\n"
            f"systemctl start claude-build-serial@{name}\n"
            f"journalctl -u claude-build-serial@{name} -f\n"
            f"# without it (nothing hidden):\n"
            f"mkdir -p ~/.cache/tmp ~/.cache/claude-tmp\n"
            f"systemd-run --user --collect --unit claude-build-serial-{name} --working-directory ~/repos/{name} \\\n"
            f"  --setenv=PATH=\"$PATH\" --setenv=TMPDIR=\"$HOME/.cache/tmp\" \\\n"
            f"  --setenv=CLAUDE_CODE_TMPDIR=\"$HOME/.cache/claude-tmp\" python3 scripts/build_serial.py "
            f"{shlex.quote(title)}\n"
            f"journalctl --user -u claude-build-serial-{name} -f")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--repo", required=True, help="owner/name")
    ap.add_argument("--title", help="milestone title (default: the data file's)")
    ap.add_argument("--data", type=Path, default=DATA)
    ap.add_argument("--dry-run", action="store_true", help="read and print, create nothing")
    a = ap.parse_args(argv)
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", a.repo):
        ap.error("--repo must be owner/name")
    data = json.loads(a.data.read_text())
    title = a.title or data["milestone"]["title"]
    dry = a.dry_run
    warnings: list[str] = []
    try:
        order = filing_order(data["issues"])
        warn = check_milestone(a.repo, title)
        if warn:
            if not dry:
                raise Refused(warn)
            warnings.append(warn)
        labels = repo_labels(a.repo)
        wanted = sorted({lb for i in order for lb in i["labels"]})
        if labels is None:
            if not dry:
                raise Refused(f"could not read the labels of {a.repo}")
            warnings.append(f"could not read the labels of {a.repo}; `ready` is shown as if it exists")
            ready = True
        else:
            missing = [lb for lb in wanted if lb not in labels]
            if missing:
                raise Refused(f"{a.repo} has no label(s) {', '.join(missing)}; create them first "
                              "(scripts/sync_labels.py in a ship-kit repository)")
            ready = "ready" in labels
        there, unreadable = baseline_problems(a.repo, order)
        if there:
            raise Refused(f"the default branch of {a.repo} already has what these issues add, so the run would "
                          "test nothing:\n  " + "\n  ".join(there) +
                          "\nRevert the previous validation's merges first (tests/validation/README.md, Replay).")
        missing, unread_req = missing_requirements(a.repo, data.get("requires", []))
        if missing:
            msg = (f"the default branch of {a.repo} lacks what this milestone needs first: " + ", ".join(missing)
                   + " (tests/validation/README.md: merge the preparation PR first)")
            if not dry:
                raise Refused(msg)
            warnings.append(msg)
        unreadable += unread_req
        if unreadable:
            msg = "could not read some baseline files: " + "; ".join(unreadable)
            if not dry:
                raise Refused(msg)
            warnings.append(msg)
    except Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1

    for w in warnings:
        print(f"warning: {w}")
    head = "DRY RUN: nothing is created." if dry else "Creating:"
    print(f"{head}\nmilestone `{title}` in {a.repo}: {data['milestone']['description']}\n")
    numbers: dict[str, str] = {}
    if not dry:
        r = gh("api", "-X", "POST", f"repos/{a.repo}/milestones", "-f", f"title={title}",
               "-f", f"description={data['milestone']['description']}")
        if r.returncode:
            print(f"refused: creating the milestone failed: {(r.stderr or r.stdout).strip()[-300:]}", file=sys.stderr)
            return 1
    for k, issue in enumerate(order, 1):
        issue_labels = issue["labels"] + (["ready"] if ready else [])
        body = body_text(issue, numbers)
        print(f"--- issue {k}/{len(order)} [{issue['key']}, case {issue['case']}]: {issue['title']}\n"
              f"labels: {','.join(issue_labels)}\nmilestone: {title}\nexpected: {issue['expected']}\n"
              f"body:\n{body}\n")
        if dry:
            continue
        r = gh("issue", "create", "-R", a.repo, "--title", issue["title"], "--body", body,
               "--label", ",".join(issue_labels), "--milestone", title)
        url = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""
        if r.returncode or not re.search(r"/issues/\d+$", url):
            filed = ", ".join(f"{key} #{n}" for key, n in numbers.items()) or "none"
            print(f"failed to file {issue['key']}: {(r.stderr or r.stdout).strip()[-300:]}\n"
                  f"Filed so far: {filed}. Milestone `{title}` exists now, so a rerun refuses: close those "
                  f"issues and the milestone, then file again with --title \"{title} replay 2\".", file=sys.stderr)
            return 1
        numbers[issue["key"]] = url.rsplit("/", 1)[1]
        print(f"filed {issue['key']} as #{numbers[issue['key']]}\n")
    if not dry:
        print("Filed: " + ", ".join(f"{key} #{n}" for key, n in numbers.items()))
    print(f"\nStart the loop on it (the owner, on the build machine; see tests/validation/README.md first):\n"
          f"{start_command(a.repo, title)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
