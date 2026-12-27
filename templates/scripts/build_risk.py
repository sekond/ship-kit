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
PATH = re.compile(r"[\w.@+$\[\]()-]+(?:/[\w.@+$\[\]()-]*)*")                # one path, no blank, no URL
PIECE = re.compile(r"[\w.@+$-]+(?:/[\w.@+$-]*)*")                           # what looks like a path inside other text
WHOLE = re.compile(r"(?<![\w.@+$\[\]()/*?{}-])" + PIECE.pattern)              # such a part from its first character
GLOB = re.compile(r"[\w.@+$\[\]()*?-]+(?:/[\w.@+$\[\]()*?-]*)*")              # a path with `*` or `?` in it
LINK = re.compile(r"\[([^\]\n]*)\]\(([^)\s]*)\)")                           # [text](target)
NOTE = re.compile(r"\s+\([^()]*\)$")                                        # src/a.py (new)
TAIL = re.compile(r"(?::\d+(?:[-:]\d+)*|#L?\d[\w-]*)$")                     # a.py:12, a.py#L10
BOLD = re.compile(r"\*{1,3}([^*/].*[^*])\*{1,3}")                           # **a.py**, **a/**, and no glob such as **/a/**
ELSEWHERE = re.compile(r"(?<![^/])(?:\.{2,}|@)(?:/+|$)")                    # ../a.py, .../a.py, @/a.py, lib/../a.py


# A direct run's issue reads as open only by the words for a decision nobody took (#433). "unknown" and "sensitive"
# also describe an ordinary error case ("an unknown family prints an error"), and a worker's question has the advisor.
# Labels are read by the same list: one named `unknown` or `high-risk` no longer asks for a plan, `tbd` does.
UNDECIDED = r"uncertain|unclear|ambiguous|undecided|tbd|to\s+be\s+(?:decided|determined|defined)|open\s+questions?"   # a body wraps its lines


def spaced(text: str) -> str:
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text).replace("_", " ").replace("-", " ")


def triggers(text: str) -> list[str]:
    words = spaced(text)
    return [label for label, pattern in SIGNALS.items() if re.search(rf"\b(?:{pattern})(?!\w)", words, re.I)]


def open_decision(text: str, narrow: bool = False) -> bool:
    """Whether the wording leaves a decision open. `narrow`: by `UNDECIDED` alone, as the lane of `/build` reads."""
    if narrow:
        return bool(re.search(rf"\b(?:{UNDECIDED})(?!\w)", spaced(text), re.I))
    return "uncertain" in triggers(text)


def expand(text: str) -> list[str]:
    """`a/{b,c}.py` as `a/b.py` and `a/c.py`: braces as a shell reads them."""
    group = re.search(r"\{([^{}]*)\}", text)
    if not group:
        return [text]
    return [one for part in group[1].split(",")
            for one in expand(text[:group.start()] + part.strip() + text[group.end():])]


def bare(word: str) -> str:
    """A word without what stands around a path in running text: quotes, emphasis, brackets around all of it,
    a line number behind it."""
    while True:
        new = TAIL.sub("", word.strip(" \t\r\n`'\"<>;,").rstrip(".:"))
        new = BOLD.fullmatch(new)[1] if BOLD.fullmatch(new) else new
        new = re.sub(r"(?<=[^*/])/\*{1,2}(?:/\*)?$", "/", new)        # src/styles/* and public/img/** are the folder
        for first, last in ("()", "[]"):
            depth = [new[:i + 1].count(first) - new[:i + 1].count(last) for i in range(len(new))]
            if len(new) > 1 and new[0] == first and 0 not in depth[:-1] and depth[-1] == 0:
                new = new[1:-1]
            elif new[:1] == first and new.count(first) > new.count(last):       # (src/a.py, src/b.py): the first
                new = new[1:]
            elif new[-1:] == last and new.count(last) > new.count(first):       # and the last of them
                new = new[:-1]
        if new == word:
            return new.lstrip("/")
        word = new


def after(name: str):
    """What follows the last folder `..`, `...` or `@` of a name, None when it has none. Such a name does not
    say where the file lies from the repository's root (`../src/a.py`, `lib/../src/a.py`, `@/src/a.py`)."""
    found = list(ELSEWHERE.finditer(name))
    return name[found[-1].end():] if found else None


def typed(path: str) -> bool:
    """Clearly a path: a folder with its slash or a file with an extension. `src/auth`, `Dockerfile`, `e.g` and
    `v1.2` may be a path or a word."""
    stem, dot, ext = path.rstrip("/").rsplit("/", 1)[-1].rpartition(".")
    return path.endswith("/") or bool(dot and ext.isalnum() and ext[:1].isalpha() and (len(stem) != 1 or "/" in path))


def named(text: str, files: bool = False) -> tuple[list[str], bool]:
    """(paths, clear): what an `--area` or the value of a `Files:` line names, and whether it names nothing but
    paths. Every word that can be a path is given back, to be compared with the list. `clear` holds while each
    item is one path that is clearly one (see `typed`), on a `Files:` line also with a note in brackets behind
    it (`src/a.py (new)`). Braces are written out (`a/{b,c}.py`), and `src/styles/*` is the folder. Any other
    glob is given back as it is, and of a URL or text with other characters the parts that look like a path;
    `clear` is false for those: then the wording is judged as well. So it is for a name that does not start
    at the repository's root (`../a.py`, `.../a.py`, `@/a.py`, `lib/../a.py`): the rest is given back too (#414). A
    file named in full is given back wherever it stands, unless a `*`, `?` or bracket follows it directly."""
    paths, clear = [], True
    for item in re.split(r"[,;](?![^{]*\})" if files else r"\s+|[,;](?![^{]*\})", LINK.sub(r"\1 \2", text)):
        note = NOTE.search(item.strip()) if files else None
        if note:                                  # set aside, but a path in it is compared: (see src/b.py)
            inside = note[0].strip()[1:-1]        # (+src/b.py), (src/b.py.), (see app/[id].ts), (needs Dockerfile)
            said = [form for kind in (PIECE, PATH) for found in kind.finditer(inside)     # as it stands: +page.ts is a name
                    for form in (found[0], found[0].lstrip("+-").rstrip(".-"), found[0].strip("_"))]     # and _a/b.py_
            said = [one for one in dict.fromkeys(said) if re.search(r"[/.]", one) or not re.fullmatch(r"[a-z]*", one)]
            wide = [one for word in map(bare, re.split(r"\s+|[,;](?![^{]*\})", inside)) for one in expand(word)
                    if one not in said and GLOB.fullmatch(one) and (re.search(r"[*?]", one) or one != word)]   # (a/m*.ts), ({a,b}.ts)
            paths += said + wide + [after(one) for one in said + wide if after(one)]
            clear = clear and all(after(one) is None for one in said + wide) and not any(re.search(r"[*?]", one) for one in wide)
        words = [w for w in map(bare, (item.strip()[:note.start()] if note else item).split()) if w]
        for word in words:
            for one in expand(word):
                even = all(part.count("(") == part.count(")") and part.count("[") == part.count("]")
                           for part in one.split("/"))
                less = one.lstrip("+-").rstrip("-")              # +src/a.py, a line of a diff: with the sign and without
                if after(less) is not None:       # where it lies is not said: the rest is compared, the wording read
                    paths += [after(less)] if after(less) else []
                    clear = False
                if PATH.fullmatch(one) and even:
                    paths.append(one)
                    paths += [less] * (less not in ("", one))
                    clear = clear and len(words) == 1 and typed(one)
                    if re.fullmatch(r"_+[^_].*_+", one):      # `_a/b.py_` is emphasis, `__init__.py` a name: both
                        paths.append(one.strip("_"))
                        clear = False
                    elif not typed(one) and re.search(r"[()\[\]]", one):      # a.py(new)
                        paths += [found[0] for found in PIECE.finditer(one)]
                elif re.search(r"[*?]", one) and GLOB.fullmatch(one) and even:
                    paths += [one] + [less] * (less not in ("", one))
                    clear = False
                else:
                    paths += [found[0].rstrip("-") for found in PIECE.finditer(one) if found[0].rstrip("-")]
                    clear = False
    # Whatever stands around it: a file named in full anywhere in the text is compared.
    seen = [found[0].rstrip(".") for found in WHOLE.finditer(text) if text[found.end():found.end() + 1] not in tuple("*?{[(")]
    return paths + [one for one in dict.fromkeys(seen) if one not in paths and typed(one) and not one.endswith("/")], clear


def files_of(body: str) -> tuple[list[str], bool]:
    """What an issue's `Files:` lines name, and whether those lines name nothing but paths."""
    found = [named(line, files=True) for line in FILES.findall(body or "")]
    return [p for paths, _ in found for p in paths], all(clear for _, clear in found)


def plain(path: str) -> str:
    path = re.sub(r"/(?:\.?/)+", "/", path.strip())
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
    return re.compile("".join(parts.get(p) or re.escape(p) for p in re.split(r"(\*\*/|\*|\?)", entry)) + "(?:/.*)?",
                      re.S)                      # a file's name may hold a line break


def holds(start: str, entry: str):
    """Whether a path that begins with `start` can match the rule `entry`: True, False, or None where a `*`
    leaves it open."""
    for i, char in enumerate(entry):
        if i >= len(start):
            return True
        if char == "*":
            return None
        if char not in ("?", start[i]):
            return False
    return False


def listed(path: str, globs, written: bool = False):
    """Whether `path` is on the list: an entry names a file, a folder (with or without its slash) or a glob, see
    `rule` and `pattern`; braces in an entry are written out. A folder named with its slash is on the list also
    when a listed path lies below it. `written`: someone wrote the name, so a `*` or `?` in it is a glob
    (`src/mid*.ts`), on the list when a listed path begins as it does, and a name without any folder (`mw.ts`,
    `Dockerfile`) may be a file somewhere below: it is on the list when an entry ends in that name (#414);
    `./mw.ts` says the root and is compared as it is. A file's real name is compared as it is. None: a folder or a glob of which a `*` in an entry, or its own
    leading `*`, leaves that open."""
    path = path.strip()
    glob = re.search(r"[*?]", path) if written else None
    name = plain(path[:glob.start()].rpartition("/")[0] if glob else path)       # of a glob: its folder
    begin = glob and path[:glob.start()]
    start = (plain(begin) + "/" * (begin.endswith("/") and bool(plain(begin))) if glob
             else name + "/" if path.endswith("/") else None)
    rules = [entry for entry in (rule(one) for one in globs for one in expand(one)) if entry]
    same = re.compile(r"(?:/\*{1,2})+$")                                          # a/** names what a/ names
    samples = [plain(re.sub(r"[*?]+", put, path)) for put in ("x", "")] if glob else []   # the `*` as text, as nothing
    if not (name or glob):
        return False
    if written and not glob and "/" not in path.rstrip("/"):                     # ./mw.ts says the root
        if any(pattern(same.sub("", entry).rpartition("/")[2]).fullmatch(name) for entry in rules):
            return True
    state = None if rules and glob and not start else False
    for entry in rules:
        if (name and (pattern(entry).fullmatch(name) or pattern(entry).fullmatch(name + "/"))
                or (glob and (same.sub("", rule(path)) == same.sub("", entry)                # the entry itself, or
                             or any(pattern(entry).fullmatch(one) or pattern(entry).fullmatch(one + "/")
                                    for one in samples if one)))                                 # a file it names
                or (start is None and entry.startswith(name + "/"))):
            return True
        held = holds(start, entry) if start else False
        if held:
            return True
        state = None if held is None else state
    return state


def sensitive(paths, text: str, globs, clear: bool = True, written: bool = True) -> list[str]:
    """Why a change is sensitive; [] when it is not.

    With the repository's list (`build.sensitive_paths`, also an empty one) the paths decide and the wording
    does not: a page text about logins is no change to the login. The two word signals decide over the text and
    the path names when there is no list, when no path is known, and as well when what was named is not clearly
    a list of paths (`clear` of `named`) or holds a folder the list cannot be compared with (`listed`).
    `written` is false for the names of real files."""
    paths = list(paths)
    states = [(path, listed(path, globs, written)) for path in paths] if globs is not None else []
    found = sorted({f"sensitive path {path}" for path, on in states if on})
    if globs is None or not paths or not clear or any(on is None for _, on in states):
        found += [label for label in triggers("\n".join([text, *paths])) if label in SENSITIVE]
    return found


def names(labels) -> list[str]:
    """Label names, from rows that carry them as text or as GitHub's objects."""
    return [label["name"] if isinstance(label, dict) else str(label) for label in labels or []]


def touched(paths, text: str, globs, clear: bool = True, labels=(), written: bool = True) -> list[str]:
    """Why one change is sensitive, for the plan's council, the lane and /issue alike (#402): `sensitive`, and a
    label that names one of the two subjects. A label is a deliberate classification, so its words count with
    or without a list."""
    found = sensitive(paths, text, globs, clear, written)
    return found + [why for why in sensitive([], "\n".join(names(labels)), None) if why not in found]


def reasons(milestone, prd, issues, advisor, globs=None):
    """Why a milestone goes to the council: a sensitive issue (by its paths, its wording or a label, see
    `touched`), more than eight issues, or the advisor's word."""
    found = []
    for issue in issues:
        text = f"{issue['title']}\n{issue['body'] or ''}"
        paths, clear = files_of(issue["body"] or "")
        for why in touched(paths, text, globs, clear, issue.get("labels")):
            if why not in found:
                found.append(why)
    if globs is None:                             # without a list the plan's own wording counts too
        found += [w for w in sensitive([], f"{milestone['title']}\n{prd}", None) if w not in found]
    if len(issues) > 8:
        found.append("more than eight issues")
    if re.search(r"COUNCIL:\s*yes\b", advisor, re.I):
        found.append("advisor")
    return found


WORKFLOWS = (".github/workflows/", ".github/actions/")     # as build_session: pushed only when the approved issue names it


def workflow(path: str) -> bool:
    """Whether a `Files:` entry names a workflow or action file, a folder that holds them, or a glob that can
    match a file below one of the two folders, whatever its ending (#429). The entry is read as `pattern` reads
    a rule; a path that begins with the folder can match when the folder's own characters can be read by the
    entry, since any rest of an entry is met by some name. Never too few: `.github/workflows?` is held too,
    though the one character it asks for there can only be the `/`."""
    parts = [p for p in re.split(r"(\*\*/|\*|\?)", plain(path)) if p]
    tokens = [t for p in parts for t in ([p] if p in ("**/", "*", "?") else p)]
    end, below = len(tokens), len(tokens) + 1               # the whole entry read; and a `/` after it: what lies below

    def skipped(states):                                     # `*` and `**/` also stand for nothing
        todo = list(states)
        while todo:
            i = todo.pop()
            if i < end and tokens[i] in ("*", "**/") and i + 1 not in states:
                states.add(i + 1)
                todo.append(i + 1)
        return states

    def reads(folder):
        states = skipped({0})
        for char in folder:
            after = set()
            for i in states:
                if i >= end:
                    after |= {below} if i == below or char == "/" else set()
                elif tokens[i] in ("*", "**/"):
                    after |= {i, i + 1} if tokens[i] == "**/" and char == "/" else {i}
                elif tokens[i] in ("?", char):
                    after.add(i + 1)
            states = skipped(after)
        return bool(states)
    return any(reads(folder) for folder in WORKFLOWS)


def starred(body: str) -> list[str]:
    """The `Files:` entries in backticks that begin and end with `*`, as written (#429). `bare` reads such a
    word as emphasis and gives it back without its stars, which loses a glob such as `*deploy*` or `*.yml*`.
    In backticks the stars are the entry's own; outside them GitHub shows the word in italics, and so it is
    read."""
    spans = [span for line in FILES.findall(body or "") for span in re.findall(r"`([^`\n]+)`", line)]
    return [word for span in spans for word in re.split(r"[\s,;]+", span) if BOLD.fullmatch(word)]


NEEDS = re.compile(r"^[ \t]*(?:[-*+][ \t]+)?\**Needs\**:\**[ \t]*\S", re.I | re.M)   # the line the loop reads inputs from


LANES = ("direct", "planned", "sensitive")


def judged(paths, text: str, globs, clear: bool = True, labels=(), written: bool = True,
           narrow: bool = False) -> tuple[str, str]:
    """The lane's judgement of one change, whatever its size, and why: `sensitive` when `touched` says so,
    `planned` when a decision is left open, else "". /build and /issue both decide by this call (#402);
    only /build's lane reads the open decision by the narrow word list (#433)."""
    why = touched(paths, text, globs, clear, labels, written)
    if why:
        return "sensitive", f"is sensitive ({', '.join(why)})"
    said = "\n".join([text, *names(labels)])
    return ("planned", "leaves a decision open") if open_decision(said, narrow) else ("", "")


def lane(issues, globs, asked: str = "direct") -> tuple[str, str]:
    """The lane a request takes and why (#402). `issues`: rows with number, title, body and label names.

    sensitive  an issue touches what is sensitive here, by the call the plan's screen makes (`reasons`), or
               carries a label that names one of the two subjects: planned, with the council.
    planned    more than three issues, or one a worker cannot start from as it reads: no `Files:` line, a
               decision left open (`UNDECIDED`), a `Needs:` line, a workflow file, no `ready` label.
    direct     everything else: worker, checks, review by the other provider, merge.
    `asked` is the owner's word. It raises the lane and lowers none."""
    rows = [(i["number"], f"{i['title']}\n{i.get('body') or ''}", i.get("body") or "", names(i.get("labels")))
            for i in issues]
    found = {}
    for n, text, body, labels in rows:
        paths, clear = files_of(body)
        found[n] = judged(paths, text, globs, clear, labels, narrow=True)
    for n, (kind, why) in found.items():
        if kind == "sensitive":
            return "sensitive", f"#{n} {why}"
    if asked == "sensitive":
        return "sensitive", "the owner asked for the council"
    if not rows:
        return "planned", "there is no issue yet"
    if len(rows) > 3:
        return "planned", f"{len(rows)} issues, and a direct run takes one to three"
    for n, text, body, labels in rows:
        paths = files_of(body)[0]
        entries = [*paths, *starred(body)]             # a glob in backticks also as it is written
        limit = ("has no `Files:` line" if not paths else found[n][1] if found[n][0] else
                 "has a `Needs:` line" if NEEDS.search(body) else
                 "changes a workflow file" if any(workflow(p) and not re.search(r"[*?]", p) for p in entries) else
                 "names files by a pattern that can match a workflow file" if any(workflow(p) for p in entries) else
                 "is not labelled `ready`" if "ready" not in labels else "")
        if limit:
            return "planned", f"#{n} {limit}"
    if asked == "planned":
        return "planned", "a plan was asked for or is under way"
    return "direct", f"{len(rows)} issue{'s' * (len(rows) > 1)}, nothing sensitive, no decision left open"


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
