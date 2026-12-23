"""Shared screening and validation for the local council service result. No network calls."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path


SIGNALS = {
    "money": r"money|payments?|pay|paid|payouts?|billing|charges?|refunds?|checkout|invoices?|stripe|"
             r"paypal|banking|transactions?|pricing|prices?|subscriptions?|currency|tax(?:es)?|revenue",
    "auth/security": r"auth(?:n|z|entic\w*|ori[sz]\w*)?|oauth\w*|sso|sign ?(?:in|out|up)|log ?(?:in|out)|sessions?|security|"
                     r"permissions?|access control|roles?|passwords?|passkeys?|credentials?|tokens?|"
                     r"secrets?|api keys?|mfa|2fa|jwt|cookies?|encryption|csrf|xss|cors|rbac|acl|vulnerabilit\w*",
    "stored data": r"stor(?:e|es|ed|ing|age)|persist\w*|user data|personal data|records?|databases?|db|"
                   r"sql\w*|schemas?|migrat\w*|backfill\w*|localstorage|indexed ?db|firestore|postgres\w*|"
                   r"(?:save|write|delete|update|remove|retain)\w* (?:\w+ ){0,3}(?:preferences|settings|data|rows|accounts?)",
    "new source": r"(?:new|external|third party|add|integrate) (?:\w+ ){0,3}(?:sources?|api|feeds?|providers?|services?|datasets?)|"
                  r"data ?sources?|source\s*:|importers?|scrap(?:e|es|er|ers|ing)|ingest\w*|connectors?|webhooks?",
    "uncertain": r"unknown|uncertain|unclear|ambiguous|undecided|tbd|sensitive|high risk",
}


def triggers(text: str) -> list[str]:
    words = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text).replace("_", " ").replace("-", " ")
    return [label for label, pattern in SIGNALS.items() if re.search(rf"\b(?:{pattern})(?!\w)", words, re.I)]


def clear_low_risk(text: str) -> bool:
    return bool(re.search(r"\b(?:typos?|cosmetic|spacing|padding|margin|colou?rs?|font|typography|"
                          r"alignment|spelling|punctuation|wording|documentation|readme)\b", text, re.I)
                and not triggers(text))


def reasons(milestone, prd, issues, advisor):
    changes = [f"{i['title']}\n{i['body'] or ''}" for i in issues]
    found = triggers("\n".join([milestone["title"], prd, *changes]))
    if not found and not all(clear_low_risk(t) for t in [prd, *changes]):
        found.append("uncertain")
    if len(issues) > 8:
        found.append("more than eight issues")
    if re.search(r"COUNCIL:\s*yes\b", advisor, re.I):
        found.append("advisor")
    return found


def report(root: Path, slug: str):
    path = root / ".build" / f"council-{slug}.json"
    raw = path.read_bytes() if path.exists() else None
    return raw, hashlib.sha256(raw).hexdigest() if raw is not None else "none"


def complete(result) -> bool:
    return (isinstance(result, dict) and not result.get("error")
            and result.get("status", "complete") in ("complete", "completed", "success"))


def assessments(raw: bytes, proposal: str) -> list[str]:
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise ValueError("invalid council result") from exc
    if not complete(data) or not isinstance(data.get("stage1"), list):
        raise ValueError("missing council assessments")
    if "stage3" in data:
        chair = data["stage3"]
        if (not complete(chair) or not isinstance(chair.get("response"), str) or not chair["response"].strip()
                or re.search(r"\bVERDICT:\s*REVISE\b", chair["response"], re.I)):
            raise ValueError("unresolved council summary")
    models, replies = set(), set()
    for member in data["stage1"]:
        if (not complete(member) or not isinstance(member.get("model"), str)
                or not re.fullmatch(r"(?:[a-z0-9._-]+/)?[a-z0-9][a-z0-9._-]*(?::[a-z0-9._-]+)?", member["model"], re.I)
                or not isinstance(member.get("response"), str)):
            raise ValueError("invalid council member")
        model = member["model"].casefold().split("/")[-1].split(":")[0]
        lines = member["response"].strip().splitlines()
        answer = " ".join(" ".join(lines[:-2]).casefold().split())
        if (model in models or answer in replies
                or not re.search(r"\w+\s+\w+", answer)
                or re.search(r"\b(?:verdict|scope)\s*:|\b(?:pending|timeout|failed|error)\b", answer)
                or lines[-2:] != [f"Scope: {proposal}", "VERDICT: SOUND"]):
            raise ValueError("duplicate, stale, incomplete or unresolved council assessment")
        models.add(model)
        replies.add(answer)
    if len(models) < 3:
        raise ValueError("council needs three distinct models")
    return sorted(models)


def decision(root: Path, slug: str, proposal: str, risks: list[str], note: str | None) -> dict:
    """Keep raw assessments local. Persist their digest with the reviewed decision in Git."""
    if any((root / ".build" / f"council-{slug}.{ext}").exists() for ext in ("pending", "part")):
        raise ValueError("council pending")
    raw, receipt = report(root, slug)
    if note is None:
        if risks or raw is not None:
            raise ValueError("council decision required")
        return {"kind": "low"}
    key = f"{proposal} report {receipt}"
    exception = f"Owner exception: waive council for {key} because "
    if note.startswith(exception) and len(note[len(exception):].strip().splitlines()) == 1:
        reason = note[len(exception):].strip()
        generic = {"go", "ahead", "approve", "approved", "ok", "yes", "just", "no", "council", "pending", "skip", "waive"}
        if len(set(re.findall(r"\w+", reason.casefold())) - generic) >= 2:
            return {"kind": "owner", "report": receipt}
    prefix = f"Council complete: {key}\n"
    reply = note.partition("\n## Orchestrator response\n")[2].strip()
    if (raw is None or not note.startswith(prefix) or not reply
            or re.search(r"\b(pending|unresolved|left for the owner|tbd)\b", reply, re.I)):
        raise ValueError("missing, incomplete or stale council decision")
    return {"kind": "council", "report": receipt, "models": assessments(raw, proposal)}
