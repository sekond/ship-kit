"""Shared screening and validation for the local council service result. No network calls."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path


# What makes a change sensitive, by the owner's decision of 2026-12-26 (#399): authentication and secrets, money
# and payments. `uncertain` marks a decision left open; it sends a change to planning and calls no council.
SIGNALS = {
    "money": r"money|payments?|pay|paid|payouts?|billing|charges?|refunds?|checkout|invoices?|stripe|"
             r"paypal|banking|transactions?|pricing|prices?|subscriptions?|currency|tax(?:es)?|revenue",
    "auth/security": r"auth(?:n|z|entic\w*|ori[sz]\w*)?|oauth\w*|sso|sign ?(?:in|out|up)|log ?(?:in|out)|sessions?|security|"
                     r"permissions?|access control|roles?|passwords?|passkeys?|credentials?|tokens?|"
                     r"secrets?|api keys?|mfa|2fa|jwt|cookies?|encryption|csrf|xss|cors|rbac|acl|vulnerabilit\w*",
    "uncertain": r"unknown|uncertain|unclear|ambiguous|undecided|tbd|(?<!case )sensitive|high risk",
}
SENSITIVE = ("money", "auth/security")
FILES = re.compile(r"^[ \t>*-]*\**Files\**:\**[ \t]*(.+)$", re.I | re.M)      # the line shapes build_preflight reads
PATH = re.compile(r"[\w.@~+\[\]()-]+(?:/[\w.@~+\[\]()-]*)*")                # one path, no blank, no URL


def triggers(text: str) -> list[str]:
    words = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text).replace("_", " ").replace("-", " ")
    return [label for label, pattern in SIGNALS.items() if re.search(rf"\b(?:{pattern})(?!\w)", words, re.I)]


def open_decision(text: str) -> bool:
    return "uncertain" in triggers(text)


def named(text: str, files: bool = False) -> tuple[list[str], bool]:
    """(paths, clear): the paths an `--area` or the value of a `Files:` line names, and whether it names nothing
    but paths. Clearly a path is a folder with its slash and a file with an extension (`src/auth/`, `site/a.html`,
    `.env`), on a `Files:` line also with a note in brackets behind it (`src/a.py (new)`). A name that may be a
    path or a word (`src/auth`, `and/or`, `Dockerfile`, `e.g`, `v1.2`) is compared with the list and leaves the
    naming unclear, as prose and a URL do: then the wording is judged as well. So it is for a glob
    (`functions/*.ts`), which counts as the folder before its first `*`."""
    paths, clear = [], True
    for item in (text.split(",") if files else text.split()):
        item = re.sub(r"\s+\([^()]*\)$", "", item.strip(" \t\r\n`'\"<>;,").rstrip(".")).rstrip("`'\"").lstrip("/")
        if not item:
            continue
        whole = bool(PATH.fullmatch(item))
        for word in [item] if whole else [w.strip("`'\"<>;,").rstrip(".").lstrip("/") for w in item.split()]:
            stem, dot, ext = word.rstrip("/").rsplit("/", 1)[-1].rpartition(".")
            typed = word.endswith("/") or bool(dot and ext[:1].isalpha() and (len(stem) != 1 or "/" in word))
            folder = re.split(r"[*?]", word)[0].rpartition("/")[0] + "/"
            if PATH.fullmatch(word) and (typed or "/" in word or "." in word or (files and whole)):
                paths.append(word)
            elif re.search(r"[*?]", word) and PATH.fullmatch(folder):
                paths.append(folder)
            clear = clear and whole and typed
    return paths, clear


def files_of(body: str) -> tuple[list[str], bool]:
    """The paths on an issue's `Files:` lines, and whether those lines name nothing but paths."""
    found = [named(line, files=True) for line in FILES.findall(body or "")]
    return [p for paths, _ in found for p in paths], all(clear for _, clear in found)


def plain(path: str) -> str:
    path = path.strip()
    while path.startswith("./"):
        path = path[2:]
    return path.rstrip("/")


def rule(entry: str) -> str:
    """An entry of the list as `pattern` reads it. As in `.gitignore`, a name without a slash (`.env*`, `auth/`)
    is meant in every folder and an entry with one (`src/auth/`, `/Dockerfile`) from the repository's root."""
    entry = entry.strip().rstrip("/")
    return plain(entry).lstrip("/") if "/" in entry else "**/" + entry if entry else ""


def pattern(entry: str) -> re.Pattern:
    """A rule as a pattern over the whole path: `*` is any text, also across folders, as in the kit's other path
    lists; `**/` is any folders or none; `?` is one character. Everything else is the name as written, so the
    brackets of `app/[id]/` are part of the name. A rule also covers what lies below it."""
    parts = {"**/": "(?:.*/)?", "*": ".*", "?": "."}
    return re.compile("".join(parts.get(p) or re.escape(p) for p in re.split(r"(\*\*/|\*|\?)", entry)) + "(?:/.*)?")


def holds(folder: str, entry: str) -> bool:
    """Whether a file below `folder` can match the rule `entry`."""
    below = folder + "/"
    for i, char in enumerate(entry):
        if char == "*" or i >= len(below):
            return True
        if char not in ("?", below[i]):
            return False
    return False


def listed(path: str, globs) -> bool:
    """Whether `path` is on the list: an entry names a file, a folder (with or without its slash) or a glob, see
    `rule` and `pattern`. A folder named with its slash is on the list when a listed path can lie below it."""
    folder, path = path.strip().endswith("/"), plain(path)
    for entry in map(rule, globs if path else ()):
        if entry and (pattern(entry).fullmatch(path)
                      or (holds(path, entry) if folder else entry.startswith(path + "/"))):
            return True
    return False


def sensitive(paths, text: str, globs, clear: bool = True) -> list[str]:
    """Why a change is sensitive; [] when it is not.

    With the repository's list (`build.sensitive_paths`, also an empty one) the paths decide and the wording
    does not: a page text about logins is no change to the login. The two word signals decide over the text and
    the path names when there is no list, when no path is known, and as well when what was named is not clearly
    a list of paths (`clear` of `named`)."""
    paths = list(paths)
    found = sorted({f"sensitive path {p}" for p in paths if listed(p, globs)}) if globs is not None else []
    if globs is None or not paths or not clear:
        found += [label for label in triggers("\n".join([text, *paths])) if label in SENSITIVE]
    return found


def reasons(milestone, prd, issues, advisor, globs=None):
    """Why a milestone goes to the council: a sensitive issue, more than eight issues, or the advisor's word."""
    found = []
    for issue in issues:
        text = f"{issue['title']}\n{issue['body'] or ''}"
        paths, clear = files_of(issue["body"] or "")
        for why in sensitive(paths, text, globs, clear):
            if why not in found:
                found.append(why)
    if globs is None:                             # without a list the plan's own wording counts too
        found += [w for w in sensitive([], f"{milestone['title']}\n{prd}", None) if w not in found]
    if len(issues) > 8:
        found.append("more than eight issues")
    if re.search(r"COUNCIL:\s*yes\b", advisor, re.I):
        found.append("advisor")
    return found


def report(root: Path, slug: str):
    path = root / ".build" / f"council-{slug}.json"
    raw = path.read_bytes() if path.exists() else None
    return raw, hashlib.sha256(raw).hexdigest() if raw is not None else "none"


def complete(result, proposal) -> bool:
    return (isinstance(result, dict) and result.get("scope", proposal) == proposal and not result.get("error")
            and result.get("verdict", "SOUND") == "SOUND"
            and result.get("status", "complete") in ("complete", "completed", "success"))


SERVICE_FAILURE = re.compile(
    r"^\s*(?:(?:chair(?:man)?|model|service|provider|assessment|council|response|summary)\s+)*(?:is\s+)?"
    r"(?:error|failed|timeout|timed out|pending|unavailable|no response|missing|revise)"
    r"(?:\s*[:.!-]|\s*$)", re.I | re.M)


def valid_summary(chair, proposal):
    if not complete(chair, proposal) or not isinstance(chair.get("response"), str):
        return False
    text = chair["response"].strip()
    if not text or SERVICE_FAILURE.search(text):
        return False
    # A chairman can summarize in prose. Any supplied scope or verdict must agree.
    scopes = re.findall(r"\bscope\s*:\s*([^\r\n]*)", text, re.I)
    verdicts = re.findall(r"\bverdict\s*:\s*([^\r\n]*)", text, re.I)
    statuses = re.findall(r"\bstatus\s*:\s*([^\r\n]*)", text.casefold())
    return (scopes in ([], [proposal]) and verdicts in ([], ["SOUND"])
            and statuses in ([], ["complete"], ["completed"], ["success"]))


def assessments(raw: bytes, proposal: str) -> list[str]:
    try:
        data = json.loads(raw, object_pairs_hook=unique_fields)
    except ValueError as exc:
        raise ValueError("invalid council result") from exc
    if not complete(data, proposal) or not isinstance(data.get("stage1"), list):
        raise ValueError("missing council assessments")
    if "stage3" in data and not valid_summary(data["stage3"], proposal):
        raise ValueError("unresolved council summary")
    models, replies = set(), set()
    for member in data["stage1"]:
        if (not complete(member, proposal) or not isinstance(member.get("model"), str)
                or not re.fullmatch(r"(?:[a-z0-9._-]+/)?[a-z0-9][a-z0-9._-]*(?::[a-z0-9._-]+)?", member["model"], re.I)
                or not isinstance(member.get("response"), str)):
            raise ValueError("invalid council member")
        model = member["model"].casefold().split("/")[-1].split(":")[0]
        lines = member["response"].strip().splitlines()
        answer = " ".join(" ".join(lines[:-2]).casefold().split())
        if (model in models or answer in replies
                or not re.search(r"\w+\s+\w+", answer)
                or SERVICE_FAILURE.search(member["response"]) or re.search(r"\b(?:verdict|scope)\s*:", answer)
                or lines[-2:] != [f"Scope: {proposal}", "VERDICT: SOUND"]):
            raise ValueError("duplicate, stale, incomplete or unresolved council assessment")
        models.add(model)
        replies.add(answer)
    if len(models) < 3:
        raise ValueError("council needs three distinct models")
    return sorted(models)


def unique_fields(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("duplicate council field")
    return dict(pairs)


def unavailable(root, slug, proposal, raw, receipt):
    """Distinguish a finished attempt with no review from missing or disputed evidence."""
    base = root / ".build" / f"council-{slug}"
    failure = base.with_suffix(".failure")
    if failure.exists():
        evidence = failure.read_bytes()
        try:
            record = json.loads(evidence, object_pairs_hook=unique_fields)
        except ValueError as exc:
            raise ValueError("invalid council failure receipt") from exc
        reason = record.get("reason") if isinstance(record, dict) else None
        if (raw is not None or not isinstance(reason, str)
                or not re.fullmatch(r"timeout|unreachable|no response|HTTP (?:408|429|5[0-9]{2})", reason)
                or record != {"scope": proposal, "reason": reason}):
            raise ValueError("conflicting or stale council failure")
        receipt = hashlib.sha256(evidence).hexdigest()
    elif raw is not None:
        try:
            result = json.loads(raw, object_pairs_hook=unique_fields)
        except ValueError as exc:
            raise ValueError("invalid council report") from exc
        # The council's specific all-models-down envelope. Never discard even one opinion.
        if result != {"stage1": [], "stage2": [], "metadata": {},
                      "stage3": {"model": "error", "response": "All models failed to respond. Please try again."}}:
            return None
        reason = "no assessments"
    else:
        return None
    try:
        request = base.with_suffix(".in.json").read_bytes()
        content = json.loads(request, object_pairs_hook=unique_fields)["content"]
        brief, marker, _ = content.partition("\n\n===== PRD =====\n")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError("missing or invalid council request") from exc
    if not marker or not brief.endswith(f"\nScope: {proposal}"):
        raise ValueError("stale council request")
    return {"kind": "unavailable", "reason": reason, "report": receipt,
            "request": hashlib.sha256(request).hexdigest()}


def decision(root: Path, slug: str, proposal: str, risks: list[str], note: str | None) -> dict:
    """Keep raw assessments local. Persist their digest with the reviewed decision in Git."""
    if any((root / ".build" / f"council-{slug}.{ext}").exists() for ext in ("pending", "part")):
        raise ValueError("council pending")
    raw, receipt = report(root, slug)
    if note is None:
        outage = unavailable(root, slug, proposal, raw, receipt)
        if outage:
            return outage
        if risks or raw is not None:
            raise ValueError("council decision required")
        return {"kind": "low"}
    if (root / ".build" / f"council-{slug}.failure").exists():
        raise ValueError("conflicting council decisions")
    key = f"{proposal} report {receipt}"
    exception = f"Owner exception: waive council for {key} because "
    if note.startswith(exception) and len(note[len(exception):].strip().splitlines()) == 1:
        reason = note[len(exception):].strip()
        generic = {"go", "ahead", "approve", "approved", "ok", "yes", "just", "no", "council", "pending",
                   "skip", "waive", "i", "said", "so", "it", "do", "for", "please", "proceed", "now", "the",
                   "with", "this", "that", "and", "as", "a", "an", "to", "of", "on", "me", "we", "you",
                   "review", "necessary", "required", "planned", "let", "us", "owner", "continue", "anyway"}
        if len(set(re.findall(r"[^\W\d_]{3,}", reason.casefold())) - generic) >= 3:
            return {"kind": "owner", "report": receipt}
    prefix = f"Council complete: {key}\n"
    reply = note.partition("\n## Orchestrator response\n")[2].strip()
    if (raw is None or not note.startswith(prefix) or not reply
            or re.search(r"\b(pending|unresolved|left for the owner|tbd)\b", reply, re.I)):
        raise ValueError("missing, incomplete or stale council decision")
    return {"kind": "council", "report": receipt, "models": assessments(raw, proposal)}
