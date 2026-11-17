"""CI shards: with TEST_SHARD set, run only this shard's share of the suite.

TEST_SHARD=name and TEST_SHARDS="self:2,h1:1,h2:1" (name:weight, comma-separated). Tests are packed
greedily by their measured duration (tests/durations.json, node id -> seconds; unknown tests count
as the median) into shards of size proportional to their weight, longest first. The packing
depends only on the collected node ids and the durations file, so every job computes the same
split and each test runs in exactly one shard. Without TEST_SHARD nothing changes.

Regenerate the durations after the suite changed a lot (runner idle, else the numbers are inflated):
    python -m pytest -q -n 8 -p no:cacheprovider --durations=0 --durations-min=0 tests > durations.txt
    python tests/update_durations.py durations.txt
"""
from __future__ import annotations

import json
import os
from pathlib import Path

DURATIONS = Path(__file__).with_name("durations.json")


def shard_of(node_ids: list[str], shards: list[tuple[str, float]], durations: dict[str, float]) -> dict[str, str]:
    """node id -> shard name. Longest first, each to the shard with the least load per weight."""
    known = sorted(durations.values())
    default = known[len(known) // 2] if known else 1.0
    load = {name: 0.0 for name, _ in shards}
    weight = dict(shards)
    out = {}
    for nid in sorted(node_ids, key=lambda n: (-durations.get(n, default), n)):
        name = min(load, key=lambda s: (load[s] / weight[s], s))
        out[nid] = name
        load[name] += durations.get(nid, default)
    return out


def parse_shards(spec: str) -> list[tuple[str, float]]:
    """`self:2,h1:1,h2:1` -> [("self", 2.0), ...]; a malformed spec is a clear error."""
    shards = []
    for part in (p.strip() for p in spec.split(",") if p.strip()):
        name, _, weight = part.partition(":")
        try:
            w = float(weight)
        except ValueError:
            raise SystemExit(f"TEST_SHARDS: {part!r} is not name:weight") from None
        if not name.strip() or w <= 0:
            raise SystemExit(f"TEST_SHARDS: {part!r} needs a name and a positive weight")
        shards.append((name.strip(), w))
    if len({n for n, _ in shards}) != len(shards):
        raise SystemExit(f"TEST_SHARDS: a name appears twice in {spec!r}")
    return shards


def pytest_collection_modifyitems(config, items):
    me = os.environ.get("TEST_SHARD")
    if not me:
        return
    spec = os.environ.get("TEST_SHARDS", "self:2,h1:1,h2:1")
    shards = parse_shards(spec)
    if me not in dict(shards):
        raise SystemExit(f"TEST_SHARD={me} is not one of {spec}")
    try:
        durations = json.loads(DURATIONS.read_text())
    except (OSError, ValueError):
        durations = {}
    mine = shard_of([i.nodeid for i in items], shards, durations)
    keep = [i for i in items if mine[i.nodeid] == me]
    deselected = [i for i in items if mine[i.nodeid] != me]
    if deselected:
        config.hook.pytest_deselected(items=deselected)
    items[:] = keep
