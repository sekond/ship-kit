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
                   r"saved|(?:save|write|clear|purge|delete|update|remove|retain)\w* (?:\w+ ){0,3}"
                   r"(?:preferences|settings|data|rows|accounts?|addresses|history|profiles?)",
    "new source": r"(?:new|external|third party|add|integrate) (?:\w+ ){0,3}(?:sources?|api|feeds?|providers?|services?|datasets?)|"
                  r"data ?sources?|source\s*:|(?:new|csv|json|xml|data) imports?|importers?|"
                  r"scrap(?:e|es|er|ers|ing)|ingest\w*|connectors?|webhooks?",
    "uncertain": r"unknown|uncertain|unclear|ambiguous|undecided|tbd|sensitive|high risk",
}


def triggers(text: str) -> list[str]:
    words = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text).replace("_", " ").replace("-", " ")
    return [label for label, pattern in SIGNALS.items() if re.search(rf"\b(?:{pattern})(?!\w)", words, re.I)]


COSMETIC = re.compile(r"\b(?:typos?|cosmetic|spacing|padding|margin|colou?rs?|font|typography|"
                      r"alignment|spelling|punctuation|wording|documentation|readme)\b", re.I)
CLAUSE = re.compile(r"[,;.!?](?=\s|$)|[&+]|\b(?:and|or|also|then|plus|while|but|as well as)\b", re.I)
METADATA = re.compile(
    r"#{1,4} (?:summary|priority|area|done when|links|how to reproduce|problem / motivation|"
    r"proposed solution|changelog line)|P[0-3]|Issue #?\d+|Refs \S+|Files:\s*[^,\s]+(?:,\s*[^,\s]+)*|"
    r"- \*\*(?:Claude Chat|Claude Design|Review doc):\*\*(?: https?://\S+)?|"
    r"- \[[ x]\] A test fails against current code and passes against the fix|_No response_", re.I)


def clear_low_risk(text: str) -> bool:
    """Every requested change needs its own positive signal. Scan metadata for risks too."""
    if triggers(text):
        return False
    found = area = False
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if area and re.fullmatch(r"[\w./-]+", line):
            area = False
            continue
        area = line.casefold() == "### area"
        if METADATA.fullmatch(line):
            continue
        for clause in CLAUSE.split(line):
            clause = clause.strip()
            if not clause or re.fullmatch(r"Done when: it \w+", clause, re.I):
                continue
            if not COSMETIC.search(clause):
                return False
            found = True
    return found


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
