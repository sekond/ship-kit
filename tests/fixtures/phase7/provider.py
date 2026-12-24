"""Disposable offline executable. Emit the real adapters' two different line protocols."""
import json
import os
from pathlib import Path
import sys


def offline(event, args):
    if event.startswith("socket.") or event in ("subprocess.Popen", "os.system"):
        raise AssertionError("external transport or tool")


sys.addaudithook(offline)
mode, provider, *args = sys.argv[1:]
assert not {"OPENAI_API_KEY", "GH_TOKEN", "ANTHROPIC_API_KEY", "SSH_AUTH_SOCK"} & os.environ.keys()
assert not os.listdir()
envelope = json.load(sys.stdin)
req = envelope["request"]
assert set(envelope["files"]) == {"app.txt"}
if req["role"] == "review":
    assert envelope["writes"] == []
    assert envelope["trusted_base"]["before"]["app.txt"] != envelope["files"]["app.txt"]
assert req["requested"]["provider"] == provider
model = req["requested"]["model"]
assert args[args.index("--model") + 1] == model
assert "CANARY" not in repr(envelope)
assert not (Path.home() / ".session").exists()
(Path.home() / ".session").write_text("private CANARY")
worker = req["role"] == "implementation"
if mode == "mid-edit":
    # Even a failed fixture can only create files in its disposable test directory.
    Path("app.txt").write_text("interrupted")
    sys.exit(2)
answer = {k: req[k] for k in ("issue", "attempt", "run", "base", "head")}
decision = "implemented" if worker else "changes" if mode == "changes" else "approve"
if req["role"] == "advice":
    decision = "reject"
files = [{"path": "app.txt", "content": f"issue {req['issue']} attempt {req['attempt']}"}] if worker else []
if mode == "broaden":
    files.append({"path": "deploy.sh", "content": "unapproved"})
answer.update(decision=decision, files=files, summary="private CANARY")
usage = dict(input_tokens=20, output_tokens=8)
if provider == "claude":
    assert args[args.index("--tools") + 1] == "" and "--no-session-persistence" in args
    print(json.dumps(dict(type="result", model=model, usage=usage, is_error=mode == "capacity",
                          subtype="success", result="rate limit" if mode == "capacity" else json.dumps(answer))))
else:
    assert provider == "codex" and "--ephemeral" in args and args[args.index("--sandbox") + 1] == "read-only"
    print(json.dumps(dict(type="thread.started", thread_id=f"fresh-{req['attempt']}", model=model)))
    print(json.dumps(dict(type="turn.started")))
    print(json.dumps(dict(type="item.completed", item=dict(type="agent_message", text=json.dumps(answer)))))
    print(json.dumps(dict(type="turn.completed", usage=usage)))
