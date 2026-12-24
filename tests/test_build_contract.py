"""Shared launch and session examples, exercised against the files sync actually installs."""
import copy
import importlib.util
import json
import shutil
import subprocess
import sys

import pytest

from harness import EXAMPLE, KIT

CASES = json.loads((KIT / "tests/fixtures/build-contract-v1.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def contract(tmp_path_factory):
    repo = tmp_path_factory.mktemp("repo")
    shutil.copy(EXAMPLE, repo / ".ship-kit.yml")
    subprocess.run([sys.executable, str(KIT / "sync.py"), str(repo)], check=True)
    spec = importlib.util.spec_from_file_location("build_contract", repo / "scripts/build_contract.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("case", CASES["launches"])
def test_launch_is_independent_of_entry_point(contract, case):
    for client in ("claude", "codex"):
        assert contract.launch(client, 7, case["argv"], routing=True, defaults=case["defaults"],
                               repository=case["repository"]) == case["expected"]


def test_no_implicit_opt_in(contract):
    for client in ("claude", "codex"):
        assert contract.launch(client, 7, []) == dict(version=1, milestone=7, mode="only",
                                                      provider="claude", challenge=False)
    for kwargs in ({"routing": "true"}, {"repository": {"only": "codex"}}, {}):
        with pytest.raises(ValueError):
            contract.launch("claude", 7, ["--prefer", "codex"], **kwargs)
    with pytest.raises(ValueError):
        contract.launch("other", 7, [], routing=True)
    with pytest.raises(ValueError):
        contract.launch("codex", 7, [], repository={"only": "codex"})


@pytest.mark.parametrize("argv", [
    ["--only", "other"], ["--prefer", "codex", "--only", "claude"], ["--prefer"],
    ["--only", "codex", "--only", "claude"], ["--challenge", "--challenge"], ["--pay"],
])
def test_bad_flags(contract, argv):
    with pytest.raises(ValueError):
        contract.launch("claude", 7, argv, routing=True)


@pytest.mark.parametrize("bad", [{"prefer": "other"}, {"only": "codex", "prefer": "claude"},
                                 {"challenge": 1}, {"allow_paid": True}, []])
def test_invalid_defaults_even_when_shadowed(contract, bad):
    with pytest.raises(ValueError):
        contract.launch("codex", 7, ["--only", "claude"], defaults=bad, routing=True)


def session(**request):
    req = dict(CASES["request"], **request)
    return req, copy.deepcopy(dict(CASES["result"], request=req))


@pytest.mark.parametrize("role,decision", [("planning", "planned"), ("implementation", "implemented"),
                                           ("review", "approve"), ("advice", "escalate")])
def test_session_roundtrip(contract, role, decision):
    req, result = session(role=role, requested={"provider": "codex", "model": "model-a"})
    result.update(actual=req["requested"], decision=decision)
    if role == "implementation":
        result["head"] = "c" * 40
    contract.validate_result(req, json.loads(json.dumps(result)))


@pytest.mark.parametrize("case", CASES["outcomes"])
def test_distinct_outcomes(contract, case):
    req, result = session(role=case["role"])
    result.update(decision=case["decision"], failure=case["failure"])
    if case["failure"] in ("unavailable", "council_unavailable"):
        result.update(actual=None, usage=None)
    contract.validate_result(req, result)


@pytest.mark.parametrize("bad", [
    {"version": True}, {"attempt": 0}, {"issue": False}, {"head": "main"}, {"base": "123"},
    {"run": ""}, {"role": "merge"}, {"paid": True}, {"requested": {"provider": "other", "model": "m"}},
    {"requested": {"provider": "claude", "model": "m", "tools": ["push"]}},
])
def test_bad_request(contract, bad):
    req, result = session(**bad)
    with pytest.raises(ValueError):
        contract.validate_result(req, result)


@pytest.mark.parametrize("bad", [
    {"version": 1.0}, {"approve": True}, {"request": dict(CASES["request"], attempt=True)},
    {"request": dict(CASES["request"], run="other")}, {"head": "c" * 40}, {"decision": "planned"},
    {"actual": None}, {"actual": {"provider": "codex", "model": "review-model"}},
    {"actual": {"provider": "claude", "model": "other"}}, {"evidence": []}, {"evidence": [""]},
    {"usage": {"input_tokens": -1, "output_tokens": 0}}, {"decision": "failed"},
    {"failure": "unavailable"}, {"decision": "failed", "failure": "council_unavailable"},
    {"decision": "failed", "failure": "other"},
])
def test_malformed_or_misattributed_result(contract, bad):
    req, result = session()
    with pytest.raises(ValueError):
        contract.validate_result(req, dict(result, **bad))
