"""Wire contract for build clients and provider adapters. No discovery, approvals or dispatch."""
import re

VERSION = 1
PROVIDERS = ("claude", "codex")
DECISIONS = {
    "planning": ("planned", "escalate"),
    "implementation": ("implemented", "escalate"),
    "review": ("approve", "changes", "escalate"),
    "advice": ("recommend", "reject", "escalate"),
}
FAILURES = ("unavailable", "capacity", "timeout", "access_denied", "invalid_response",
            "interrupted", "council_unavailable", "gate_failed")


def _fields(value, keys):
    if not isinstance(value, dict) or value.keys() != set(keys):
        raise ValueError("missing or unexpected contract fields")


def _positive(value):
    if type(value) is not int or value < 1:
        raise ValueError("expected a positive integer")


def _options(argv):
    if not isinstance(argv, (list, tuple)) or not all(isinstance(s, str) for s in argv):
        raise ValueError("expected launch arguments")
    options = {}
    args = iter(argv)
    for flag in args:
        if flag not in ("--prefer", "--only", "--challenge") or flag[2:] in options:
            raise ValueError("unknown or repeated launch option")
        options[flag[2:]] = True if flag == "--challenge" else next(args, None)
    return options


def launch(client, milestone, argv, *, routing=False, defaults=None, repository=None):
    """Normalize intent only. The controller supplies the owner's opt-in separately from client input."""
    if client not in PROVIDERS or type(routing) is not bool:
        raise ValueError("invalid client or routing opt-in")
    _positive(milestone)
    request = dict(version=VERSION, milestone=milestone, mode="auto", provider=None, challenge=False)
    if not routing:
        request.update(mode="only", provider="claude")
    for layer in (defaults, repository, _options(argv)):
        if layer is None:
            continue
        if not isinstance(layer, dict) or layer.keys() - {"prefer", "only", "challenge"}:
            raise ValueError("invalid routing options")
        if not routing and layer:
            raise ValueError("routing requires owner opt-in")
        if "prefer" in layer and "only" in layer:
            raise ValueError("choose either prefer or only")
        for mode in ("prefer", "only"):
            if mode in layer:
                if layer[mode] not in PROVIDERS:
                    raise ValueError("invalid provider")
                request.update(mode=mode, provider=layer[mode])
        if "challenge" in layer:
            if type(layer["challenge"]) is not bool:
                raise ValueError("expected a boolean challenge option")
            request["challenge"] = layer["challenge"]
    return request


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _commit(value):
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{40}", value):
        raise ValueError("expected a full commit SHA")


def _version(data):
    if type(data["version"]) is not int or data["version"] != VERSION:
        raise ValueError("unsupported contract version")


def validate_request(request):
    """Check one resolved attempt before handing it to an adapter."""
    _fields(request, ("version", "repo", "milestone", "issue", "run", "attempt", "role",
                      "base", "head", "requested"))
    _version(request)
    for key in ("milestone", "issue", "attempt"):
        _positive(request[key])
    for key in ("base", "head"):
        _commit(request[key])
    if not _text(request["repo"]) or not _text(request["run"]) or request["role"] not in tuple(DECISIONS):
        raise ValueError("invalid session identity")
    target = request["requested"]
    _fields(target, ("provider", "model"))
    if target["provider"] not in PROVIDERS or not _text(target["model"]):
        raise ValueError("invalid provider or model")


def validate_payload(request, payload):
    """Validate a proposed answer. The controller still checks every file against the approved scope."""
    validate_request(request)
    identity = ("issue", "attempt", "run", "base", "head")
    _fields(payload, (*identity, "decision", "summary", "files"))
    if any(type(payload[k]) is not type(request[k]) or payload[k] != request[k] for k in identity):
        raise ValueError("answer belongs to another task or revision")
    if payload["decision"] not in DECISIONS[request["role"]] or not _text(payload["summary"]):
        raise ValueError("invalid provider answer")
    files = payload["files"]
    if not isinstance(files, list) or (files and payload["decision"] != "implemented"):
        raise ValueError("unexpected file proposals")
    seen = set()
    for row in files:
        _fields(row, ("path", "content"))
        path = row["path"]
        if (not _text(path) or not isinstance(row["content"], str) or path in seen
                or any(c in path for c in ("\\", ":", "\0")) or set(path.split("/")) & {"", ".", ".."}):
            raise ValueError("invalid file proposal")
        seen.add(path)


def validate_result(request, result):
    """Verify a response against the controller's original request, including the exact revision."""
    validate_request(request)
    _fields(result, ("version", "request", "head", "decision", "actual", "evidence", "usage", "failure"))
    _version(result)
    validate_request(result["request"])
    if request != result["request"]:
        raise ValueError("response belongs to another attempt")
    role = request["role"]
    _commit(result["head"])
    if role != "implementation" and result["head"] != request["head"]:
        raise ValueError("unexpected head change")
    actual = result["actual"]
    if actual is not None and actual != request["requested"]:
        raise ValueError("unexpected provider or model")
    evidence = result["evidence"]
    if not isinstance(evidence, list) or not evidence or not all(map(_text, evidence)):
        raise ValueError("expected evidence references")
    usage = result["usage"]
    if usage is not None:
        _fields(usage, ("input_tokens", "output_tokens"))
        if any(type(n) is not int or n < 0 for n in usage.values()):
            raise ValueError("invalid token counts")
    failure = result["failure"]
    if result["decision"] == "failed":
        if failure not in FAILURES or (failure == "council_unavailable" and role != "advice"):
            raise ValueError("invalid failure for role")
    elif failure is not None or actual is None or result["decision"] not in DECISIONS[role]:
        raise ValueError("invalid verdict or missing provider")
