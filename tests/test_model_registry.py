"""Exercise the rendered client without calling either provider."""
import copy
import os
from types import SimpleNamespace

import pytest

from test_build_client import client
from test_routing import NOW, evidence, observed, route


def setup_policy():
    models, grants = {}, {}
    for provider, rank in (("claude", 10), ("codex", 20)):
        r = route(provider, rank)
        name = r.pop("model")
        del r["inputs"]
        models[name] = dict(r, qualified=["implementation", "review"])
        grants[name] = dict(inputs=["issue", "app.css"], roles=["implementation", "review"])
    cfg = dict(files=["app.css"], writes=["app.css"], models=grants)
    conf = dict(repo="example/app", enabled=True, registry=1, repository={}, tasks={"1": cfg},
                owner=["claude", "codex"], allowed=["claude", "codex"], approvals={},
                proofs=[evidence("claude"), evidence("codex")])
    return conf, dict(version=1, defaults={}, models=models)


def test_preview_and_dispatch_revalidate(monkeypatch):
    conf, registry = setup_policy()
    loop = client.load("build_serial")
    loop.REPO = conf["repo"]
    loop.CONFIG["required_checks"] = ["tests"]
    row = dict(number=1, title="CSS", body="change color", reopened=False)
    loop.gh = lambda *a, **k: dict(row, state="open", labels=[], milestone={"number": 7})
    loop.scope.snapshot = lambda *a: ({}, [row])
    loop.sh = lambda args: SimpleNamespace(stdout="a"*40)
    monkeypatch.setattr(client, "policy", lambda loop: copy.deepcopy(conf))
    monkeypatch.setattr(client, "_private", lambda path: copy.deepcopy(registry))
    monkeypatch.setattr(client, "now", lambda: NOW)
    monkeypatch.setattr(client, "observe", observed)
    def preview(name="codex", *argv):
        return client.request(loop, [name, "preview", "7", *argv])
    out = preview()
    assert out == preview("claude")
    routes = out["plan"]["tasks"][0]["routes"]
    assert routes["implementation"][0]["provider"] == "codex"
    assert routes["review"][0]["provider"] == "claude"
    assert not routes["planning"] and not routes["advice"]
    registry["defaults"] = {"prefer": "claude"}
    assert preview()["plan"]["tasks"][0]["routes"]["implementation"][0]["provider"] == "claude"
    assert preview("claude", "--only", "codex")["plan"]["tasks"][0]["routes"]["review"][0]["provider"] == "codex"
    conf["approvals"]["7"] = out["approval"]
    monkeypatch.setattr(client.routing, "read_pin", lambda *a: (out["plan"], "b"*40))
    client.approved(loop, 7)
    model = registry["models"]["gpt-5.5"]
    model["ranks"]["implementation"] += 1
    with pytest.raises(ValueError, match="permitted"):
        client.approved(loop, 7)
    model["ranks"]["implementation"] -= 1
    model["qualified"] = []
    with pytest.raises(ValueError, match="permitted"):
        client.approved(loop, 7)
    with pytest.raises(ValueError, match="no verified"):
        preview("claude", "--only", "codex")
    conf["tasks"]["1"]["models"]["claude-opus-5-6"]["inputs"].remove("app.css")
    with pytest.raises(ValueError, match="no verified"):
        preview()


@pytest.mark.parametrize("change", [
    lambda c, r: c.update(registry=True),
    lambda c, r: c["tasks"]["1"].update(routes=[]),
    lambda c, r: c.update(defaults={"prefer": "codex"}),
    lambda c, r: r.update(version=True),
    lambda c, r: r.update(defaults={"only": "unknown"}),
    lambda c, r: r["models"].update({"latest": r["models"]["gpt-5.5"]}),
    lambda c, r: r["models"].pop("gpt-5.5"),
    lambda c, r: r["models"]["gpt-5.5"].update(qualified=["review", "review"]),
    lambda c, r: r["models"]["gpt-5.5"].update(qualified=["all"]),
    lambda c, r: r["models"]["gpt-5.5"].update(effort="auto"),
    lambda c, r: r["models"]["gpt-5.5"].update(ranks={"review": True}),
    lambda c, r: c["tasks"]["1"]["models"]["gpt-5.5"].update(roles="review"),
])
def test_bad_registry(change):
    conf, registry = setup_policy()
    change(conf, registry)
    with pytest.raises(ValueError):
        client._expand(conf, registry)


@pytest.mark.skipif(os.name != "posix", reason="owner configuration runs on POSIX")
def test_private_owner_file(tmp_path, monkeypatch):
    path = tmp_path / "models.json"
    path.write_text('{"a":1}')
    path.chmod(0o600)
    assert client._private(path) == {"a": 1}
    with monkeypatch.context() as m:
        m.setattr(os, "getuid", lambda: -1)
        with pytest.raises(ValueError):
            client._private(path)
    link = tmp_path / "link"
    link.symlink_to(path)
    with pytest.raises(ValueError):
        client._private(link)
    path.chmod(0o640)
    with pytest.raises(ValueError):
        client._private(path)
    path.chmod(0o600)
    path.write_text('{"a":{"k":1,"k":2}}')
    with pytest.raises(ValueError):
        client._private(path)
