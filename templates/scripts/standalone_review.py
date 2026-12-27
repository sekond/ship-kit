#!/usr/bin/env python3
"""Screen /issue work and merge only a fresh, independently reviewed revision."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import build_provider
import build_review
import build_risk
import build_scope

ROOT = Path(__file__).resolve().parent.parent
REPO, INTEGRATION = "@@REPO@@", "@@INTEGRATION_BRANCH@@"
CONFIG = json.loads(r'''@@BUILD_JSON@@''')


def run(cmd, *, check=True, timeout=120, cwd=None):
    return subprocess.run(cmd, check=check, timeout=timeout, cwd=cwd or ROOT, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, encoding="utf-8")


def git(*args, check=True):
    return run(["git", *args], check=check)


def gh(*args, js=False, read=False):
    text = run(["gh", *args]).stdout
    return json.loads(text) if js else text


LISTED = CONFIG.get("sensitive_paths")           # the repository's sensitive paths; None: it keeps no list


def route(args):
    """Small work: one or two issues, a test job, a named area, nothing sensitive and no decision left open.
    What is sensitive the paths say where the repository lists them, else the two word signals (#399)."""
    said, (area, only) = f"{args.change}\n{args.area}", build_risk.named(args.area)
    if (not set(CONFIG.get("required_checks") or []) - {build_review.METADATA}
            or args.assessment != "low" or not re.search(r"[a-zA-Z]{2}", args.change)
            or not re.search(r"[a-zA-Z]{2}", args.area) or args.issues not in (1, 2)
            or build_risk.judged(area, said, LISTED, only)[0]):
        return "/build"
    return "/issue"


def lane(args):
    """What /build prints before it starts anything (#402): the lane of the named issues and why."""
    rows = [{**issue(n), "number": n} for n in dict.fromkeys(args.numbers)]
    found, why = build_risk.lane(rows, LISTED, args.asked)
    # `planned` asks whether a worker can start from the issue as it reads. Where the change is written, that
    # question is answered: /issue handed its pull request over (#412), or an earlier run left it ready.
    # Only where the loop goes on with it (build_scope.refused): labelled, not blocked, no `Needs:` line, no open
    # blocker, no workflow file and no unnamed sensitive path in the pull request, which closes this issue alone.
    if found == "planned" and args.asked == "direct" and len(rows) == 1 and written(rows[0]):
        found, why = "direct", (f"#{rows[0]['number']} has a ready pull request and a recorded author: the review "
                                "and the merge are left")
    return f"Lane: {found}, because {why}"


def written(row):
    """Whether the issue's pull request is open and ready, the build's record names who wrote it, and a direct
    run would go on with it. Anything that cannot be read says no."""
    try:
        n = row["number"]
        pr = pull_request(n)
        if pr["state"] != "OPEN" or pr["isDraft"] is not False or recorded(n, main_checkout()) not in build_provider.NAMES:
            return False
        files = build_scope.pages(gh, f"repos/{REPO}/pulls/{pr['number']}/files?per_page=100")
        # Both names of a renamed file: GitHub lists the new one, and the loop compares without renames.
        changed = [name for file in files for name in (file["filename"], file.get("previous_filename")) if name]
        return not build_scope.refused(row, LISTED, changed, completed, build_review.closes(pr["body"], n))
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        return False


def completed(n):
    """Whether issue n is closed as completed: what the loop asks of a blocker. None when it cannot be read (a
    number that names no issue, or GitHub does not answer): the loop does not go on with such an issue either."""
    try:
        row = gh("api", f"repos/{REPO}/issues/{n}", js=True)
        return row.get("state") == "closed" and row.get("state_reason") == "completed"
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        return None


def issue(n):
    build_scope.identity(gh, REPO)
    row = gh("api", f"repos/{REPO}/issues/{n}", js=True)
    if (row["number"] != n or not row["title"].strip() or row["state"] != "open"
            or "pull_request" in row):
        raise ValueError("expected an open issue")
    return row


def worker_parent():
    """The main checkout when this is its build checkout (.claude/worktrees/serial, whose origin it is)."""
    main = ROOT.parents[2] if ROOT.parts[-3:] == (".claude", "worktrees", "serial") else None
    if main is None or git("remote", "get-url", "origin", check=False).stdout.strip() != str(main):
        return None
    return main


def screen(args):
    if route(args) != "/issue":
        raise ValueError("sensitive or unclear request or affected area")
    if worker_parent() is not None:
        raise ValueError("the serial worktree is reserved for approved workers")
    row = issue(args.number)
    comments = build_scope.pages(gh, f"repos/{REPO}/issues/{args.number}/comments?per_page=100")
    scope = row["title"] + "\n" + (row["body"] or "")
    labels = [label["name"] for label in row["labels"]]
    discussion = [comment["body"] for comment in comments]
    said = "\n".join([scope, *discussion])
    (files, exact), (area, only) = build_risk.files_of(row["body"] or ""), build_risk.named(args.area)
    if len(comments) != row["comments"] or build_risk.judged(files + area, said, LISTED, exact and only, labels)[0]:
        raise ValueError("sensitive, incomplete or unclear issue")
    return scope, labels, discussion


def worker(n):
    """The loop checks dependencies and inputs. Verify this is its approved issue and worktree."""
    main = worker_parent()
    if main is None or git("branch", "--show-current").stdout.strip() != f"issue-{n}":
        raise ValueError("outside the serial worker checkout")
    direct = os.environ.get("BUILD_DIRECT", "").split()   # the loop's word for a direct run: the issues the owner named
    if direct:
        if str(n) not in direct:
            raise ValueError("issue is not part of this direct run")
        return True
    row = issue(n)
    milestone = row["milestone"]
    approved = build_scope.Approval(None, run, gh, REPO, milestone, INTEGRATION)   # the loop checked the main checkout
    approved.check_worktree(None, ROOT)
    task = approved.tasks[n]
    if (task["title"] != row["title"] or task["body_sha256"] != build_scope.digest((row["body"] or "").encode())
            or (row.get("state_reason") == "reopened" and n not in approved.data["reopened"])):
        raise ValueError("issue differs from the approved task")


def pull_request(n):
    fields = ("number,title,body,state,isDraft,isCrossRepository,headRefName,headRefOid,"
              "baseRefName,baseRefOid")
    pr = gh("pr", "view", f"issue-{n}", "--json", fields, js=True)
    if (pr["headRefName"] != f"issue-{n}" or pr["baseRefName"] != INTEGRATION
            or pr["isCrossRepository"] is not False or type(pr["number"]) is not int
            or re.findall(r"(?im)^closes #(\d+)[ \t\r]*$", pr["body"]) != [str(n)]
            or not all(re.fullmatch(r"[a-f0-9]{40}", pr[key]) for key in ("baseRefOid", "headRefOid"))):
        raise ValueError("wrong repository, branch, issue link or revision")
    return pr


def main_checkout():
    """The checkout the build runs from: this one, or the one this is a worktree of. The build's records are
    kept under its folder's name."""
    first = re.match(r"worktree (.+)", git("worktree", "list", "--porcelain").stdout)
    return Path(first[1]) if first else ROOT


def recorded(n, main):
    """The provider the build's own record names as the writer of issue n, or None. Read by the loop's reader:
    a record that cannot be relied on stops the merge, as it stops the loop."""
    try:
        import build_session
    except Exception:  # noqa: BLE001 — a machine the build does not run on has no record
        return None
    try:
        return build_session.authors(argparse.Namespace(ROOT=main)).get(str(n))
    except build_session.Lost as lost:
        raise ValueError(f"{lost}. {build_session.LOST}") from None


def codex_cannot(main):
    """Why no Codex session reviews from here, or "". Codex runs with its own command sandbox off, which the
    owner allows inside the build's unit and nowhere else (build_provider.problem): never in this session."""
    try:
        import build_isolation
    except Exception:  # noqa: BLE001
        return "the build does not run on this machine"
    return build_provider.problem(CONFIG, {}, Path.home(), main.name, build_isolation.owner_list, {"codex"})


class Owner(ValueError):
    """A stop the build does not resolve either: the owner decides."""


def reviewer(n, pr, author, changed=()):
    """(the provider that reviews here, or None when the pull request went to the build; the line that says so).
    The loop's rule (build_provider.reviewer): the provider that did not write the change, unless the build
    block names one. Claude reviews in this session. Codex reviews in the build's unit, so the author is
    recorded as the loop records it and the owner starts a direct run, which reviews and merges. Where that
    run would not reach its review (build_scope.refused), Claude reviews here, as it did before #412."""
    rule, name, main = CONFIG.get("reviewer_provider") or "other", build_provider.reviewer(CONFIG, author), main_checkout()
    known = recorded(n, main) if rule == "other" else None
    if known and known != author:
        # No `/build N` here: the loop goes by its record, so the program that wrote part of it would review it.
        raise Owner(f"the build recorded #{n} as written by {known}, and this merge was told {author}. With two "
                    "authors neither program reviews what it did not write, so who reviews is the owner's "
                    "decision: with `reviewer_provider: claude` in the build block Claude reviews it in this "
                    "session. Naming `codex` there does not get past this stop where Codex can review, "
                    "because the hand-over to the build asks the same record")
    if name == "claude":
        return name, ""
    why = codex_cannot(main)
    if why:
        return "claude", f"Claude reviews, although {author} wrote this change: Codex cannot review here ({why})."
    stands = build_scope.refused({**issue(n), "number": n}, LISTED, changed, completed,
                                 build_review.closes(pr["body"], n))
    if stands:                                    # the direct run would stop before its review: no dead end
        return "claude", (f"Claude reviews, although {author} wrote this change: Codex reviews in the build only, and "
                          f"a direct run does not take #{n} ({stands.split('. ')[0]}).")
    done = run([sys.executable, "-B", "scripts/build_session.py", "wrote", str(n), author], check=False, cwd=main)
    if done.returncode:
        raise ValueError("the author could not be recorded for the build: " + (done.stderr or done.stdout).strip()[-400:])
    return None, (f"Not merged here: Codex reviews what {author} wrote, and a Codex session runs in the build's unit "
                  f"only. The author is recorded. In the main checkout ({main}), on `{INTEGRATION}`, start "
                  f"`/build {n}`: the build has Codex review pull request #{pr['number']} and merges it.")


def green(head):
    names = CONFIG["required_checks"]
    if not names:
        raise ValueError("configure build.required_checks before merging")
    runs = gh("api", f"repos/{REPO}/commits/{head}/check-runs?per_page=100", js=True)
    status, jobs, _ = build_review.checks(runs, head, names)
    if status != "green":
        raise ValueError(f"{status} checks on {head}: {', '.join(jobs)}")


def review_and_merge(args):
    n = args.number
    scope = screen(args)
    pr = pull_request(n)
    review = build_review.Review(pr, gh, git, REPO)
    if not review.unchanged(pr):
        raise ValueError("need a ready PR and clean checkout containing the current base")
    # Any change to the review machinery needs the full build path. The build's own scripts are part of it:
    # a pull request handed over is reviewed and merged by them (#412).
    git("diff", "--quiet", review.base, review.head, "--", ".claude/skills/review", ".ship-kit.yml",
        "scripts/standalone_review.py", "scripts/build_*.py")
    # The files it changed, by name; -z, or git quotes and escapes a name with an umlaut and the list misses it.
    changed = [name for name in git("diff", "--no-ext-diff", "--no-renames", "--name-only", "-z", review.base,
                                    review.head).stdout.split("\0") if name]
    said = f"{pr['title']}\n{pr['body']}"
    if not changed or build_risk.judged(changed, said, LISTED, written=False)[0]:
        raise ValueError("sensitive or unclear PR scope")
    green(review.head)
    review.rules()
    name, line = reviewer(n, pr, args.author, changed)
    if line:
        print(line)
    if name is None:                              # the build reviews and merges; nothing was merged here
        return
    prompt = ("Standalone /issue. Reject any sensitive or uncertain change. Check the issue, actual diff "
              "and affected area. No PRD or milestone is required for standalone work.\n" + review.prompt())
    cmd = ["claude", "-p", f"/review {pr['number']}", "--model", CONFIG["reviewer_model"],
           "--permission-mode", "auto", "--max-turns", str(CONFIG["max_turns"]),
           "--max-budget-usd", str(CONFIG["max_budget_usd"]), "--output-format", "json",
           "--append-system-prompt", prompt]
    result = json.loads(run(cmd, timeout=60 * float(CONFIG["reviewer_timeout_min"])).stdout)
    if not isinstance(result, dict) or result.get("type") != "result":
        raise ValueError("missing or ambiguous reviewer result")
    review.record([result])
    decision, body = review.submitted()
    if decision != "approve":
        raise ValueError(f"no verified approval for PR #{pr['number']}. Check the review findings")
    if scope != screen(args):
        raise ValueError("issue changed during review")
    green(review.head)
    if review.submitted() != ("approve", body) or not review.unchanged(pull_request(n)):
        raise ValueError("approval, PR or tested checkout changed during review")
    merged = gh("api", "-X", "PUT", f"repos/{REPO}/pulls/{pr['number']}/merge",
                "-f", "merge_method=squash", "-f", f"sha={review.head}", js=True)
    if merged.get("merged") is not True:
        raise ValueError("merge unconfirmed. Verify the PR state before retrying")
    print(f"Merged PR #{pr['number']} at reviewed head {review.head}.")
    tidy(n, review.head)


def tidy(n, head):
    """After a confirmed merge (#417): `in-progress` leaves the issue, as the loop takes it off its own issues,
    and the branch goes when it still points at the reviewed head. What fails is named in one line; the merge
    stands."""
    branch, left = f"issue-{n}", []

    def call(*args, js=False):
        """The answer, or None where GitHub says the thing is not there: then nothing is left to do. A label or
        a ref that is absent answers 404; a ref deleted between the read and the delete (GitHub removes a
        merged branch itself where the repository says so) answers 422 "Reference does not exist"."""
        try:
            return gh("api", *args, js=js)
        except subprocess.CalledProcessError as err:
            said = err.stderr or ""
            if "HTTP 404" in said or ("HTTP 422" in said and "Reference does not exist" in said):
                return None
            raise
    try:
        call("-X", "DELETE", f"repos/{REPO}/issues/{n}/labels/in-progress")
    except (OSError, ValueError, subprocess.SubprocessError):
        left.append(f"remove `in-progress` from #{n}")
    try:
        ref = call(f"repos/{REPO}/git/ref/heads/{branch}", js=True)
        if ref is not None and ref["object"]["sha"] == head:
            call("-X", "DELETE", f"repos/{REPO}/git/refs/heads/{branch}")
        elif ref is not None:
            print(f"The branch {branch} moved after the review and stays.")
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        left.append(f"delete the branch {branch}")
    if left:
        print(f"The merge stands. Left to do by hand: {' and '.join(left)}.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    for mode in ("route", "screen", "worker", "merge", "lane"):
        command = modes.add_parser(mode)
        if mode == "lane":
            command.add_argument("numbers", type=int, nargs="+")
            command.add_argument("--asked", choices=build_risk.LANES, default="direct")   # the owner's word: it only raises
            continue
        if mode == "route":
            command.add_argument("--issues", required=True, type=int)
        else:
            command.add_argument("number", type=int)
            command.set_defaults(issues=1)
        if mode == "merge":                       # the program that wrote the change: the session says which it is
            command.add_argument("--author", choices=build_provider.NAMES, required=True)
        if mode != "worker":
            command.add_argument("--assessment", choices=["low", "sensitive", "unknown"], required=True)
            command.add_argument("--change", required=True)
            command.add_argument("--area", required=True)
    args = parser.parse_args(argv)
    try:
        if args.mode in ("route", "lane"):
            print(route(args) if args.mode == "route" else lane(args))
        elif args.mode == "worker":
            print("Direct run: the issue is the plan, there is no PRD. Leave review and merge to the build loop."
                  if worker(args.number) else "Approved worker scope only. Leave review and merge to the build loop.")
        elif args.mode == "screen":
            screen(args)
            print("Low risk. Proceed to the /issue plan gate.")
        else:
            review_and_merge(args)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, build_scope.Hold, subprocess.SubprocessError) as e:
        # A failed command can contain the review marker and private project instructions.
        why = type(e).__name__ if isinstance(e, subprocess.SubprocessError) else str(e)
        way = "" if isinstance(e, Owner) else " Use /build for sensitive or uncertain work."
        print(f"Stop: {why}.{way} Never bypass review.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
