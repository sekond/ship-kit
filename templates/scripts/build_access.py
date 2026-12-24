"""Read-only provider observations. Never authorize spending from login or a plan label."""
import datetime
import json
import os
import re
import selectors
import signal
import subprocess
import tempfile
import time

TTL = 60
TARGET = ("provider", "model", "effort")
WEEKLY_PLANS = ("prolite", "pro", "promax")


def messages():
    return [
        {"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "ship-kit", "version": "1"}}},
        {"method": "initialized"},
        {"id": 2, "method": "account/read", "params": {"refreshToken": False}},
        {"id": 3, "method": "model/list", "params": {"limit": 100}},
        {"id": 4, "method": "account/rateLimits/read"},
    ]


def _rpc(args, *, env, cwd, timeout):
    """Bound time and bytes even for a server that keeps stdout open."""
    end = time.monotonic() + timeout
    with subprocess.Popen(args, env=env, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, start_new_session=True) as p, selectors.DefaultSelector() as sel:
        def send(rows):
            p.stdin.write(b"".join(json.dumps(row).encode() + b"\n" for row in rows))
            p.stdin.flush()

        data, buf, size = {}, b"", 0
        try:
            sel.register(p.stdout, selectors.EVENT_READ)
            send(messages()[:1])
            while len(data) < 4:
                left = end - time.monotonic()
                if left <= 0 or not sel.select(left):
                    raise TimeoutError
                block = os.read(p.stdout.fileno(), 65536)
                size += len(block)
                if not block or size > 2000000:
                    raise ValueError
                buf += block
                while b"\n" in buf:
                    row, buf = buf.split(b"\n", 1)
                    msg = json.loads(row)
                    if "id" not in msg or "method" in msg:
                        continue
                    key = msg["id"]
                    if type(key) is not int or key not in (1, 2, 3, 4) or key in data:
                        raise ValueError
                    data[key] = msg.get("result") or {}
                    if key == 1:
                        if not data[1]:
                            raise ValueError
                        send(messages()[1:])
            return data
        finally:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def _execute(args, **kw):
    return subprocess.run(args, **kw, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True).stdout


def _window(obj):
    if isinstance(obj, dict):
        used, reset = obj.get("usedPercent"), obj.get("resetsAt")
        if type(used) is int and 0 <= used <= 100 and (reset is None or type(reset) is int):
            return dict(used=used, reset=reset)


def _codex_models(account, body, models, observed):
    """Require one unambiguous included pool and a complete set of live windows."""
    limits = body.get("rateLimits") or {}
    plan = account.get("planType")
    if plan in WEEKLY_PLANS:
        durations = (10080, None)
    elif plan == "plus":
        durations = (300, 10080)
    else:
        return {}
    if (plan != limits.get("planType") or limits.get("limitId") != "codex"
            or limits["individualLimit"] is not None or body.get("ordinaryUsageAllowed") is not True
            or limits["rateLimitReachedType"] is not None or limits["spendControlReached"] is not False
            or limits["credits"]["hasCredits"] is not False or limits["credits"]["unlimited"] is not False
            or json.dumps(body.get("rateLimitsByLimitId"), sort_keys=True) != json.dumps({"codex": limits}, sort_keys=True)):
        return {}
    for key, minutes in zip(("primary", "secondary"), durations):
        slot = limits[key]
        if minutes is None:
            if slot is not None:
                return {}
            continue
        window = _window(slot)
        if (not window or type(slot.get("windowDurationMins")) is not int
                or slot["windowDurationMins"] != minutes or window["reset"] is None
                or not observed < window["reset"] <= observed + minutes * 60):
            return {}
    supported = {}
    for row in models:
        name = row["model"]
        if not re.fullmatch(r"(?:gpt-\d|codex-)[a-z0-9.-]{1,48}", name):
            continue
        if name in supported:
            return {}
        supported[name] = []
        if row.get("hidden") is False and row["defaultServiceTier"] in (None, "default", "standard"):
            supported[name] = [e["reasoningEffort"] for e in row["supportedReasoningEfforts"]
                               if e.get("reasoningEffort") in ("low", "medium", "high", "xhigh", "max")]
    return supported


def probe(provider, *, execute=_execute, rpc=_rpc):
    if provider not in ("claude", "codex"):
        raise ValueError("unknown provider")
    result = dict(provider=provider, version=None, auth="unavailable", observed=int(time.time()),
                  models=None, windows=[None, None])
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG") if k in os.environ}
    try:
        with tempfile.TemporaryDirectory() as cwd:
            kw = dict(env=env, cwd=cwd, timeout=8)
            version = execute([provider, "--version"], **kw).strip()
            match = re.fullmatch(r"(?:codex-cli )?(\d+\.\d+\.\d+)(?: \(Claude Code\))?", version)
            v = tuple(map(int, match[1].split("."))) if match else ()
            if match:
                result["version"] = match[1]
            if not ((2, 1, 318) <= v < (3,) if provider == "claude" else (0, 169, 0) <= v < (1,)):
                return dict(result, auth="unsupported")
            if provider == "claude":
                info = json.loads(execute(["claude", "auth", "status", "--json"], **kw))
                expiry = info.get("loginExpiresAt")
                expired = expiry and datetime.datetime.fromisoformat(expiry.replace("Z", "+00:00")).timestamp() <= time.time()
                if info.get("loggedIn") is not True or expired:
                    return dict(result, auth="expired")
                return dict(result, auth="subscription" if info.get("authMethod") == "claude.ai" else "unverified")
            results = rpc(["codex", "app-server"], **kw)
            account = results[2].get("account")
            auth = "expired" if not account else "subscription" if account.get("type") == "chatgpt" else "unverified"
            models = results[3].get("data")
            if isinstance(models, list):
                result["models"] = sorted({m["model"] for m in models if
                                           re.fullmatch(r"(?:gpt-\d|codex-)[a-z0-9.-]{1,48}", m.get("model", ""))})
            limits = results[4].get("rateLimits") or {}
            windows = [_window(limits.get(k)) for k in ("primary", "secondary")]
            if auth == "subscription":
                result["codex_models"] = _codex_models(account, results[4], models, result["observed"])
            return dict(result, auth=auth, windows=windows, limited=bool(limits.get("rateLimitReachedType")))
    except FileNotFoundError:
        return dict(result, auth="missing")
    except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError):
        return result


class Cache:
    """Process-local preview only. Never reuse an earlier observation to start work."""
    def __init__(self, read=probe):
        self.read, self.rows = read, {}

    def get(self, provider, phase, now):
        row = self.rows.get(provider)
        if phase != "preview" or not row or not 0 <= now - row["observed"] < TTL:
            self.rows[provider] = self.read(provider)
        return self.rows[provider]


def assess(route, obs, proof, now):
    """proof is a short-lived owner observation outside the repo, scoped to one model/mode."""
    def verdict(state, retry="refresh", reset=None):
        return dict(state=state, retry=retry, reset=reset, age=age)

    age = now - obs["observed"]
    if age < 0:
        return verdict("clock_skew", "check_clock")
    if age >= TTL:
        return verdict("stale")
    if obs["provider"] != route["provider"] or obs["auth"] != "subscription":
        return verdict(obs["auth"] if obs["provider"] == route["provider"] else "unverified", "check_login")
    if obs["models"] is not None and route["model"] not in obs["models"]:
        return verdict("not_listed", "check_model")
    if (not proof or any(proof.get(k) != route[k] for k in TARGET)
            or type(proof.get("expires")) is not int or not now < proof["expires"] <= now + 86400):
        return verdict("unverified", "verify_coverage")
    if proof.get("entitled") is not True:
        return verdict("denied", "check_entitlement")
    if proof.get("overage") is True or proof.get("coverage") == "chargeable":
        return verdict("chargeable", "owner_required")
    if proof.get("overage") is not False or proof.get("coverage") != "included":
        return verdict("unverified", "verify_coverage")
    windows = list(obs["windows"])
    if len(windows) != 2:
        return verdict("unverified")
    live_pool = "codex_models" in obs
    capacity = proof.get("capacity")
    if not live_pool and capacity and 0 <= now - capacity["observed"] < TTL:
        for i, key in enumerate(("primary", "secondary")):
            windows[i] = windows[i] or _window(capacity.get(key))
    full = [w["reset"] for w in windows if w and w["used"] >= 100
            and (w["reset"] is None or w["reset"] > now)]
    if full or obs.get("limited"):
        return verdict("exhausted", "wait", None if None in full else max(full, default=None))
    if any(w and w["reset"] is None for w in windows):
        return verdict("partial")
    if any(w and w["reset"] <= now for w in windows):
        return verdict("refresh")
    if live_pool:
        if (route["provider"] != "codex" or not windows[0]
                or route["effort"] not in obs["codex_models"].get(route["model"], [])):
            return verdict("unverified")
        if windows[1] is None:  # _codex_models confirmed the sole 10,080-minute window.
            return verdict("included", None, windows[0]["reset"])
    if not all(windows):
        return verdict("partial" if any(windows) else "unknown")
    return verdict("included", None, min(w["reset"] for w in windows))


def diagnostics():
    rows = []
    for provider in ("claude", "codex"):
        obs = probe(provider)
        rows.append(dict(obs, age=int(time.time()) - obs["observed"], billing="unverified"))
    return rows
