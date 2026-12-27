"""Claude Code transport and one-attempt decoding. No routing, GitHub or merge authority."""
import copy
import importlib.util
import json
import math
import os
import re
import subprocess
import tempfile
from pathlib import Path

_spec = importlib.util.spec_from_file_location("build_contract", Path(__file__).with_name("build_contract.py"))
contract = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(contract)

USAGE_LIMIT = re.compile(r"usage limit|rate limit|out of extra usage|limit reached|hit your [\w -]*limit|"
                         r"\d+-hour limit|weekly limit|resets? (?:at|in) |resets \d", re.I)
REFUSAL = re.compile(
    r"requires usage credits|insufficient credits|model (?:is )?(?:unavailable|not found|not available)|"
    r"model.{0,80}(?:does not exist|do not have access)|overloaded|no access to (?:the )?model", re.I)
DENIED = re.compile(r"credits?|permission denied|access denied|unauthorized|forbidden|not logged in|"
                    r"authenticat|(?:token|login|session).{0,30}expired|invalid api key|no access", re.I)
ASSESSMENT = re.compile(r"(?:SAFE_TO_RESUME|ESCALATE|REJECT|CHANGES)\b|\[owner\]|\[answer\]|\{", re.I)


def unavailable(message):
    return not ASSESSMENT.match(message.strip()) and bool(REFUSAL.search(message))


def legacy_command(prompt, model, config):
    """Keep the original permission mode and limits for pinned Claude-only builds."""
    return ["claude", "-p", prompt, "--model", model, "--permission-mode", "auto",
            "--max-turns", str(config.get("max_turns", 200)),
            "--max-budget-usd", str(config.get("max_budget_usd", 25)),
            "--output-format", "stream-json", "--verbose"]


def capture(cmd, cwd, env, minutes, kill_group):
    """Legacy private capture. Always reap descendants, including on controller cancellation."""
    with tempfile.TemporaryFile() as fh:
        proc = subprocess.Popen(cmd, cwd=cwd, stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                start_new_session=True, env=env)
        try:
            code = proc.wait(timeout=minutes * 60)
        except subprocess.TimeoutExpired:
            code = None
        finally:
            kill_group(proc)
        fh.seek(0)
        return fh.read().decode(errors="replace"), code


def recovery(prompt, model, config):
    """One tool-free legacy interruption assessment, separate from the worktree."""
    cmd = ["claude", "-p", "--model", model, "--tools", "", "--strict-mcp-config",
           "--disable-slash-commands", "--no-session-persistence", "--max-turns", "1",
           "--max-budget-usd", str(config["max_budget_usd"]), "--output-format", "json"]
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "TMPDIR", "CLAUDE_CODE_TMPDIR") if k in os.environ}
    with tempfile.TemporaryDirectory() as cwd:
        return subprocess.run(cmd, input=prompt, cwd=cwd, env=env, text=True, capture_output=True,
                              timeout=min(120, float(config["advisor_timeout_min"]) * 60))


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("ambiguous response")
    return obj


def recovery_answer(proc, model):
    """None permits the bounded advisor fallback. A verdict or ambiguous assessment never does."""
    if proc.returncode < 0:
        raise ValueError("advisor interrupted")
    if not proc.stdout.strip():
        return None
    result = json.loads(proc.stdout, object_pairs_hook=_unique)
    if not isinstance(result, dict):
        raise ValueError("invalid advisor response")
    answer = str(result.get("result") or "").strip()
    if proc.returncode or result.get("is_error"):
        failure = " ".join(str(result.get(key) or "") for key in ("result", "error", "errors"))
        if (not ASSESSMENT.match(answer) and not result.get("permission_denials")
                and (REFUSAL.search(failure) or re.search(r"usage limit|rate limit|timed out|connection error", failure, re.I))):
            return None
    elif not answer:
        return None
    elif (result.get("is_error") is False and isinstance(result.get("modelUsage"), dict)
          and set(result["modelUsage"]) == {model} and not result.get("permission_denials")
          and answer.splitlines()[0] in ("SAFE_TO_RESUME", "ESCALATE")):
        return answer
    return ""


class Stream:
    """Keep provider errors separate from assistant text, tool output and successful answers."""
    def __init__(self, raw):
        self.results, self.text, self.stderr, self.models = [], [], [], set()
        self.synthetic = []
        self.invalid = self.acted = self.assessed = self.reported = False
        for line in raw.splitlines():
            if not line.strip():
                continue
            try:
                event = json.loads(line, object_pairs_hook=_unique)
            except (ValueError, RecursionError):
                self.invalid = True
                self.text.append(line)
                if not line.lstrip().startswith("{"):
                    self.stderr.append(line)
                continue
            try:
                if self.results:
                    self.invalid = True
                if not isinstance(event, dict):
                    raise ValueError
                self.event(event)
            except ValueError:
                self.invalid = True
                if isinstance(event, dict) and event.get("type") == "result":
                    self.results.append({})  # even a malformed second result invalidates a review receipt
        self.result = result = self.results[-1] if self.results else {}
        self.denials = len(result.get("permission_denials") or [])
        self.cost = result.get("total_cost_usd")  # what the session says it cost; build_ceiling.py judges it
        self.failed = ""
        if result.get("is_error"):
            errors = " ".join(str(e) for e in result.get("errors") or [])
            self.failed = f"{result.get('result') or ''} {result.get('error') or ''} {errors}".strip()
        self.assessed |= bool(ASSESSMENT.match(str(result.get("result") or "").strip()))
        if self.synthetic and (not self.failed or self.synthetic != [self.failed]):
            self.invalid = True

    def model(self, name, reported=True):
        if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9._:\[\]-]{1,160}", name):
            raise ValueError
        self.models.add(name)
        self.reported |= reported

    def event(self, event):
        kind = event.get("type")
        if "model" in event:
            self.model(event["model"], reported=kind == "result")
        if kind == "result":
            if (type(event.get("is_error")) is not bool
                    or not isinstance(event.get("permission_denials", []), list)
                    or not isinstance(event.get("errors", []), list)
                    or not isinstance(event.get("modelUsage", {}), dict)):
                raise ValueError
            for name, usage in event.get("modelUsage", {}).items():
                if not isinstance(usage, dict):
                    raise ValueError
                self.model(name)
            self.results.append(event)
            self.text.append(str(event.get("result")))
        elif kind == "assistant":
            message = event.get("message")
            if not isinstance(message, dict) or not isinstance(message.get("content"), list):
                raise ValueError
            blocks = message["content"]
            if (message.get("model") == "<synthetic>" and event.get("error")
                    and len(blocks) == 1 and isinstance(blocks[0], dict)
                    and blocks[0].get("type") == "text" and isinstance(blocks[0].get("text"), str)):
                self.synthetic.append(blocks[0]["text"].strip())
                return
            if "model" in message:
                self.model(message["model"])
            for block in message["content"]:
                if (not isinstance(block, dict) or not isinstance(block.get("input", {}), dict)
                        or block.get("type") not in ("text", "thinking", "redacted_thinking", "tool_use")
                        or (block["type"] == "text" and not isinstance(block.get("text"), str))):
                    raise ValueError
                command = block.get("input", {}).get("command") or block.get("name")
                self.acted |= block.get("type") == "tool_use"
                self.assessed |= bool(block.get("text"))
                self.text.append(str(block.get("text") or f"$ {command}"))
        elif kind in ("user", "tool_progress"):
            self.acted = True
        elif kind not in ("system", "rate_limit_event"):
            raise ValueError

    def diagnostics(self, code, minutes, redact):
        """Legacy error, reset signal and masked tail. Never replay a session after a tool call."""
        error = (f"timed out after {minutes:g} min" if code is None else
                 self.failed or (f"exited with {code}" if code else ""))
        said = self.failed or ("\n".join(self.stderr[-60:]) if code and not self.results else "")
        retry = (code is not None and code >= 0 and not self.acted and not self.assessed and not self.denials
                 and (not self.invalid or (not self.results and self.stderr)))
        limit = said if retry and USAGE_LIMIT.search(said) else ""
        tail = "\n".join(redact("\n".join(self.text)).splitlines()[-40:])[-6000:]
        return redact(error), limit, tail, self.denials

    def refused(self, code):
        return (code is not None and code > 0 and not self.invalid and not self.acted and not self.assessed
                and not self.denials and bool(REFUSAL.search(self.failed)))


def _target(request):
    contract.validate_request(request)
    target = request["requested"]
    if target["provider"] != "claude" or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:\[\]-]*", target["model"]):
        raise ValueError("invalid Claude target")
    return target["model"]


def command(request, config):
    """Routed argv only. An isolated controller supplies approved context on stdin and enforces the timeout."""
    model = _target(request)
    if request["role"] == "advice" and not config.get("advisor_model"):
        raise ValueError("advisor disabled")
    turns, budget = config["max_turns"], config["max_budget_usd"]
    if (type(turns) is not int or turns < 1 or type(budget) not in (int, float)
            or not math.isfinite(budget) or budget <= 0):
        raise ValueError("invalid Claude limits")
    effort = config.get("effort")
    if effort is not None and (not isinstance(effort, str) or not re.fullmatch("[a-z]+", effort)):
        raise ValueError("invalid effort")
    return ["claude", "-p", "--tools", "", "--permission-mode", "dontAsk", "--strict-mcp-config",
            "--mcp-config", '{"mcpServers":{}}', "--disable-slash-commands", "--setting-sources", "",
            "--no-session-persistence", "--model", model, *(["--effort", effort] if effort else []),
            "--max-turns", str(turns), "--max-budget-usd", str(budget), "--output-format", "stream-json", "--verbose"]


def _failure(stream, code):
    if code is None:
        return "timeout"
    if code < 0:
        return "interrupted"
    if stream.acted or stream.denials:
        return "access_denied"
    if stream.invalid or not stream.results:
        return "invalid_response"
    result = stream.result
    if result["is_error"] and not stream.assessed:
        if DENIED.search(stream.failed):
            return "access_denied"
        if USAGE_LIMIT.search(stream.failed):
            return "capacity"
        if REFUSAL.search(stream.failed):
            return "unavailable"
    if (code or result["is_error"] or result.get("subtype") != "success"
            or result.get("errors") or result.get("error")):
        return "invalid_response"
    return None


def normalize(request, raw, code, *, head, evidence):
    """Decode one isolated stdout stream. Keep proposals and free text out of the v1 evidence envelope."""
    model = _target(request)
    if isinstance(raw, bytes):
        try:
            raw = raw.decode("utf-8")
        except UnicodeDecodeError:
            raw = ""
    if not isinstance(raw, str) or (code is not None and type(code) is not int):
        raise ValueError("invalid capture")
    if not isinstance(evidence, list) or not evidence:
        raise ValueError("missing evidence references")
    stream = Stream(raw)
    failure = _failure(stream, code)
    refs = list(evidence)
    actual = dict(request["requested"]) if stream.reported and stream.models == {model} else None
    if stream.models - {model}:
        refs.append("model-mismatch")
        if failure not in ("timeout", "interrupted"):
            failure = "invalid_response"
    usage = stream.result.get("usage")
    if usage is not None:
        keys = ("input_tokens", "output_tokens")
        if isinstance(usage, dict) and all(type(usage.get(k)) is int and usage[k] >= 0 for k in keys):
            usage = {k: usage[k] for k in keys}
        else:
            usage = None
            if failure not in ("timeout", "interrupted"):
                failure = "invalid_response"
    payload = None
    if not failure:
        try:
            answer = stream.result.get("result")
            if actual is None or not isinstance(answer, str):
                raise ValueError
            payload = json.loads(answer, object_pairs_hook=_unique)
            contract.validate_payload(request, payload)
        except (ValueError, RecursionError):
            payload, failure = None, "invalid_response"
    result = dict(version=contract.VERSION, request=copy.deepcopy(request), head=head, actual=actual,
                  evidence=refs, usage=usage, failure=failure, decision=payload["decision"] if payload else "failed")
    contract.validate_result(request, result)
    return result, payload
