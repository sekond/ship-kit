"""Decode one fresh codex exec --json session. Only the controller can apply a proposal."""
import copy
import importlib.util
import json
from pathlib import Path
import re

_spec = importlib.util.spec_from_file_location("build_contract", Path(__file__).with_name("build_contract.py"))
contract = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(contract)


def schema(request):
    """The host installs this file read-only for --output-schema. Revalidate locally too."""
    contract.validate_request(request)
    def obj(props):
        return dict(type="object", properties=props, required=list(props), additionalProperties=False)
    text = {"type": "string"}
    file = obj({"path": text, "content": text})
    return obj(dict(issue={"type": "integer"}, attempt={"type": "integer"}, run=text, base=text,
                    head=text, decision={"type": "string", "enum": list(contract.DECISIONS[request["role"]])},
                    summary=text, files={"type": "array", "items": file}))


def _unique(items):
    if len(dict(items)) != len(items):
        raise ValueError("duplicate event field")
    return dict(items)


def _classify(message):
    if re.search(r"login|sign in|unauthori[sz]ed|permission|credit|billing|401|403", message, re.I):
        return "access_denied"
    if re.search(r"usage limit|rate limit|429|quota exceeded", message, re.I):
        return "capacity"
    if re.search(r"model not available|service unavailable|503", message, re.I):
        return "unavailable"
    return "invalid_response"


def _parse(request, raw, code):
    if code is None or code < 0:
        return ("timeout" if code is None else "interrupted"), None, None, None
    rows = [json.loads(line, object_pairs_hook=_unique) for line in raw.splitlines() if line.strip()]
    kinds = [r["type"] for r in rows]
    if (kinds[:2] != ["thread.started", "turn.started"]
            or not isinstance(rows[0]["thread_id"], str) or not rows[0]["thread_id"].strip()):
        raise ValueError
    # Some CLI versions omit the model. The isolated bridge must attest it from transport
    # metadata in that case. Neither a requested flag nor the model's own text suffices.
    models = {r["model"] for r in rows if "model" in r}
    if models and models != {request["requested"]["model"]}:
        raise ValueError
    actual = dict(request["requested"]) if "model" in rows[0] else None
    if len(rows) == 3 and kinds[2] == "turn.failed":
        return _classify(rows[2]["error"]["message"]), actual, None, None
    if code != 0 or kinds[-1] != "turn.completed" or not actual:
        raise ValueError
    answer = None
    for event in rows[2:-1]:
        if event["type"] not in ("item.started", "item.completed"):
            raise ValueError
        item = event["item"]
        if item["type"] not in ("reasoning", "agent_message"):
            return "access_denied", actual, None, None
        if item["type"] == "agent_message" and event["type"] == "item.completed":
            if answer is not None:
                raise ValueError
            answer = json.loads(item["text"], object_pairs_hook=_unique)
            contract.validate_payload(request, answer)
    if answer is None:
        raise ValueError
    usage = rows[-1].get("usage")
    if usage is not None:
        usage = {k: usage[k] for k in ("input_tokens", "output_tokens")}
        if any(type(n) is not int or n < 0 for n in usage.values()):
            raise ValueError
    return None, actual, usage, answer


def normalize(request, raw, code, *, head, evidence):
    contract.validate_request(request)
    if request["requested"]["provider"] != "codex":
        raise ValueError("wrong adapter")
    try:
        failure, actual, usage, payload = _parse(request, raw, code)
    except (ValueError, KeyError, TypeError, RecursionError, AttributeError):
        failure, actual, usage, payload = "invalid_response", None, None, None
    result = dict(version=contract.VERSION, request=copy.deepcopy(request), actual=actual, usage=usage,
                  head=head, evidence=list(evidence), decision=payload["decision"] if payload else "failed",
                  failure=failure)
    contract.validate_result(request, result)
    return result, payload
