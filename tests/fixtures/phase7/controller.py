"""Offline fixture for the skill-kit client wire boundary. The harness drives the real loop."""
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
from types import SimpleNamespace


def guard():
    """Regression tripwire for the trusted test code, including caught transport failures."""
    allowed = []
    if sys.argv[1] == "--archived-client":
        client, action, number, *opts = sys.argv[3:]
        base = [sys.executable, "-B", "scripts/build_client.py", client]
        allowed = [["git", "rev-parse", "--show-toplevel"], ["git", "show", "HEAD:scripts/build_client.py"],
                   [*base, action, number, *opts], [*base, "verify", number], [*base, "status", number]]
    commands = [(None, subprocess.list2cmdline(cmd)) if os.name == "nt" else (cmd[0], cmd)
                for cmd in allowed]
    sentinel = Path(os.environ["OFFLINE_SENTINEL"])

    def audit(event, args):
        if event in ("subprocess.Popen", "os.posix_spawn") and args[:2] in commands:
            return
        if event.startswith(("socket.", "os.exec", "os.spawn", "os.posix_spawn", "os.startfile")) or event in (
                "subprocess.Popen", "os.system"):
            sentinel.write_text("blocked " + event)
            os._exit(79)

    sys.addaudithook(audit)


def archived_client():
    """Keep the archived validators intact. Replace only the service and gh read transports."""
    sys.argv = sys.argv[2:]
    sys.path[0] = str(Path(sys.argv[0]).parent)
    import build_status
    service = json.loads(os.environ.pop("FIXTURE_SERVICE"))

    def invocation(root, *, expected_states):
        assert root == Path.cwd() and root.name == "repo"
        assert expected_states == (("inactive", "failed") if sys.argv[2] == "recover" or not service["comments"]
                                   else ("inactive",))
        return service["invocation"]

    def read(*args):
        assert args[:4] == ("gh", "api", "--hostname", "github.com")
        issue, = service["tracking"]
        path = f"repos/sekond/repo/issues/{issue['number']}"
        url = f"https://api.github.com/{path}"
        if args[4:] == (path,):
            return json.dumps(dict(issue, url=url, comments=len(service["comments"])))
        assert args[4:] == (path + "/comments?per_page=100", "--paginate", "--slurp")
        return json.dumps([[dict(c, issue_url=url) for c in service["comments"]]])

    build_status.latest_invocation = invocation
    build_status.read = read
    runpy.run_path(sys.argv[0], run_name="__main__")


guard()
if sys.argv[1] == "--archived-client":
    archived_client()
    sys.exit(0)

from build_contract import launch

client, action, number, *args = sys.argv[1:]
root = Path(".build")
approved = json.loads((root / "fixture.json").read_bytes())
pin = approved["plan"]
assert number == "7"
if action in ("preview", "verify"):
    if action == "preview":
        assert pin["launch"] == launch(client, 7, args, routing=True)
    reply = approved
else:
    reply = dict(version=1, repo=pin["repo"], run="d"*32, approval=approved["approval"], phase="starting")
    if action == "status":
        from fixture_status import status
        reply = status(SimpleNamespace(ROOT=Path.cwd(), REPO=pin["repo"]), int(number))
    else:
        assert action in ("start", "recover") and args[:2] == ["--approval", approved["approval"]]
        if action == "recover":
            assert args[2:] == ["--run", reply["run"]]
print(json.dumps(reply))
