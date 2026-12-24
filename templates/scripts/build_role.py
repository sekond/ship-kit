"""Contain a single routed CLI attempt. The controller owns grants, Git and all mutations."""
import hashlib
import importlib.util
import json
import os
import re
import selectors
import signal
import stat
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from functools import wraps
from pathlib import Path


def _helper(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


contract = _helper("build_contract")
isolation = _helper("build_isolation")
CONFIG = json.loads(r'''@@BUILD_JSON@@''')
TEMP = "/tmp"
RUNTIME = isolation.ROOT.parent.parent / ".config/claude-build/roles"
LIMIT = 4 * 1024 * 1024


class BoundaryError(Exception):
    """Only these fixed failure codes may reach diagnostics."""

    def __init__(self, code="access_denied"):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Capture:
    returncode: int
    stdout: bytes = field(repr=False)


def _guard(function):
    @wraps(function)
    def run(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except BoundaryError:
            raise
        except KeyboardInterrupt:
            raise BoundaryError("interrupted") from None
        except (OSError, ImportError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
            raise BoundaryError() from None
    return run


def _path(name):
    # No hidden files, dot components, drive letters, backslashes, options or CLI instructions.
    if not isinstance(name, str) or len(name) > 512 or any(
        not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_. -]*", part)
        or part.endswith((".", " "))
        or part.lower() in {"agents.md", "agents.override.md", "claude.md", "claude.local.md"}
        for part in name.split("/")
    ):
        raise BoundaryError()


def _authorize(request, grant):
    contract.validate_request(request)
    if type(grant) is not dict or set(grant) != {"request", "prompt_sha256", "files", "writes"}:
        raise BoundaryError()
    contract.validate_request(grant["request"])
    files, writes = grant["files"], grant["writes"]
    if (request != grant["request"] or type(files) is not dict or type(writes) is not list
            or len(files) + len(writes) > 512 or len(set(writes)) != len(writes)
            or (writes and request["role"] != "implementation")):
        raise BoundaryError()
    for digest in [grant["prompt_sha256"], *files.values()]:
        if not re.fullmatch("[0-9a-f]{64}", digest):
            raise BoundaryError()
    for name in [*files, *writes]:
        _path(name)


def _snapshot(work, grant, dest=None):
    """Check all reads and write preimages. Only the private copy is mounted in the sandbox."""
    remaining = LIMIT
    for name in set(grant["files"]) | set(grant["writes"]):
        source = work / name
        if source.resolve() != source or source.is_symlink():
            raise BoundaryError()
        if name not in grant["files"]:
            if os.path.lexists(source):  # A create-only grant must still be a creation.
                raise BoundaryError()
            continue
        meta = source.stat()
        if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1 or meta.st_size > remaining:
            raise BoundaryError()
        with source.open("rb") as stream:
            data = stream.read(remaining + 1)
        remaining -= len(data)
        if remaining < 0 or hashlib.sha256(data).hexdigest() != grant["files"][name]:
            raise BoundaryError()
        if dest is not None:
            target = dest / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as stream:
                stream.write(data)


@_guard
def proposals(request, grant, changes):
    """After adapter validation, accept only whole UTF-8 replacements at granted paths."""
    _authorize(request, grant)
    if (type(changes) is not dict or changes.keys() - set(grant["writes"])
            or any(type(s) is not str or "\0" in s for s in changes.values())
            or sum(len(s.encode()) for s in changes.values()) > LIMIT):
        raise BoundaryError()
    _snapshot(isolation.role_worktree(request), grant)
    return changes.copy()


@_guard
def cli_argv(request, effort):
    contract.validate_request(request)
    if request["role"] == "advice" and not CONFIG.get("advisor_model"):
        raise BoundaryError()
    model = request["requested"]["model"]
    if (not re.fullmatch("[A-Za-z0-9][A-Za-z0-9._-]{0,127}", model)
            or effort not in ("low", "medium", "high", "xhigh", "max")):
        raise BoundaryError()
    if request["requested"]["provider"] == "claude":
        return _helper("build_claude").command(request, CONFIG | {"effort": effort})
    return ["codex", "exec", "--ignore-user-config", "--ignore-rules", "--ephemeral",
            "--sandbox", "read-only", "--output-schema", "/schema.json", "--json",
            "--skip-git-repo-check", "--model", model, "-c", f'model_reasoning_effort="{effort}"', "-"]


def _check_host(provider):
    # Owner-maintained package outside the checkout. The host operator pins every executable.
    uid = os.getuid()
    if not uid or RUNTIME.resolve(strict=True) != RUNTIME:
        raise BoundaryError()
    for path in (RUNTIME, *RUNTIME.parents):
        info = path.stat()
        if (info.st_uid not in (0, uid) or info.st_mode & 0o022
                or path == RUNTIME and (info.st_uid != uid or info.st_mode & 0o077)):
            raise BoundaryError()
    endpoint = (RUNTIME / f"{provider}.sock").lstat()
    if not stat.S_ISSOCK(endpoint.st_mode) or endpoint.st_uid != uid:
        raise BoundaryError()
    _check_binaries(provider, uid)


def _check_binaries(provider, uid):
    pins = RUNTIME / f"{provider}.sha256"
    info = pins.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != uid or info.st_mode & 0o077
            or info.st_size > 512 or info.st_nlink != 1):
        raise BoundaryError()
    names = ("bwrap", "bridge", provider)
    lines = pins.read_text(encoding="ascii").splitlines()
    if len(lines) != len(names):
        raise BoundaryError()
    for name, line in zip(names, lines):
        path = RUNTIME / name
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid not in (0, uid)
                or info.st_mode & 0o6022 or not os.access(path, os.X_OK)):
            raise BoundaryError()
        hasher = hashlib.sha256()
        with path.open("rb") as source:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                hasher.update(block)
        if line != f"{hasher.hexdigest()}  {name}":
            raise BoundaryError()


def _sandbox(request, cli, stage, mode):
    provider = request["requested"]["provider"]
    if cli[0] != provider:
        raise BoundaryError()
    identity = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
    # No host /proc, /etc, shell, git, auth profile, daemon or network. The only transport
    # is the host-approved model broker for this provider via a single Unix socket.
    return [
        str(RUNTIME / "bwrap"), "--unshare-all", "--unshare-user", "--disable-userns", "--die-with-parent",
        "--new-session", "--cap-drop", "ALL", "--clearenv", "--setenv", "PATH", "/bin",
        "--setenv", "HOME", "/home", "--setenv", "LANG", "C.UTF-8",
        "--setenv", "CODEX_HOME", "/home/.codex", "--setenv", "CLAUDE_CONFIG_DIR", "/home/.claude",
        "--tmpfs", "/home", "--tmpfs", "/tmp", "--dev", "/dev", "--proc", "/proc",
        "--ro-bind", "/usr/lib", "/usr/lib", "--symlink", "usr/lib", "/lib",
        "--ro-bind", "/usr/lib64", "/usr/lib64", "--symlink", "usr/lib64", "/lib64",
        "--ro-bind", str(RUNTIME / "bridge"), "/bin/bridge",
        "--ro-bind", str(RUNTIME / provider), "/bin/" + provider,
        "--ro-bind", str(RUNTIME / f"{provider}.sock"), "/model.sock",
        "--ro-bind", str(stage / "work"), "/work",
        "--ro-bind", str(stage / "schema.json"), "/schema.json",
        "--remount-ro", "/", "--chdir", "/work", "--", "/bin/bridge",
        mode, identity, request["role"], "--", *cli,
    ]


def _run(argv, data, deadline, cancelled):
    """Drain bounded output privately. Kill the namespace on timeout, cancellation or error."""
    if cancelled():
        raise BoundaryError("interrupted")
    if time.monotonic() >= deadline:
        raise BoundaryError("timeout")
    with tempfile.TemporaryFile(dir=TEMP) as prompt, selectors.DefaultSelector() as selector:
        prompt.write(data)
        prompt.seek(0)
        proc = subprocess.Popen(argv, cwd="/", env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
                                stdin=prompt, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                start_new_session=True, close_fds=True)
        try:
            selector.register(proc.stdout, selectors.EVENT_READ)
            result = bytearray()
            while True:
                if cancelled():
                    raise BoundaryError("interrupted")
                if time.monotonic() >= deadline:
                    raise BoundaryError("timeout")
                if not selector.select(0.1):
                    continue
                chunk = os.read(proc.stdout.fileno(), 65536)
                if not chunk:
                    if proc.poll() is not None:
                        return Capture(proc.returncode, bytes(result))
                    time.sleep(0.01)
                result.extend(chunk)
                if len(result) > LIMIT:
                    raise BoundaryError("invalid_response")
        finally:
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            proc.wait()
            proc.stdout.close()


def _probe(request, cli, schema, stage, deadline, cancelled):
    _check_host(request["requested"]["provider"])
    if type(schema) is not dict or schema.get("type") != "object":
        raise BoundaryError()
    encoded = json.dumps(schema, allow_nan=False).encode()
    if len(encoded) > 65536:
        raise BoundaryError()
    (stage / "schema.json").write_bytes(encoded)
    (stage / "work").mkdir()
    result = _run(_sandbox(request, cli, stage, "probe"), b"", min(deadline, time.monotonic() + 5), cancelled)
    if result != Capture(0, b"ship-kit-role-v1 ready\n"):
        raise BoundaryError()


@_guard
def preflight(request, *, effort, schema):
    """Verify active service identity, CLI flags and transport without an inference request."""
    cli = cli_argv(request, effort)
    isolation.role_worktree(request)
    with tempfile.TemporaryDirectory(dir=TEMP) as folder:
        _probe(request, cli, schema, Path(folder), time.monotonic() + 5, lambda: False)


@_guard
def execute(request, grant, prompt, schema, *, effort, timeout, cancelled=lambda: False):
    """Return private adapter input. The caller must never log raw provider bytes."""
    _authorize(request, grant)
    if (type(prompt) is not str or not prompt or len(prompt.encode()) > LIMIT
            or hashlib.sha256(prompt.encode()).hexdigest() != grant["prompt_sha256"]
            or type(timeout) not in (int, float) or not 0 < timeout <= 86400):
        raise BoundaryError()
    deadline = time.monotonic() + timeout
    cli = cli_argv(request, effort)
    work = isolation.role_worktree(request)
    with tempfile.TemporaryDirectory(dir=TEMP) as folder:
        stage = Path(folder)
        _probe(request, cli, schema, stage, deadline, cancelled)
        _snapshot(work, grant, stage / "work")
        return _run(_sandbox(request, cli, stage, "run"), prompt.encode(), deadline, cancelled)
