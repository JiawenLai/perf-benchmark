"""AgentX 1.0.7 SPAWN offsets at the source and causal-gate boundaries."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from perf_benchmark.core.causal import CausalNode, validate_graph
from perf_benchmark.corpus.trace_sources import source_requests
from perf_benchmark.pipeline.scheduling.causal import Graph


def request(at, *, duration=1, model="opus", hashes=(1,)):
    return {"type": "n", "t": at, "api_time": duration, "model": model,
            "in": 64 * len(hashes), "out": 8, "hash_ids": list(hashes)}


def replay(tmp_path, requests):
    path = tmp_path / "agentx.jsonl"
    path.write_text(json.dumps({"id": "root", "models": ["opus", "haiku"],
                                "block_size": 64, "hash_id_scope": "local",
                                "requests": requests}) + "\n")
    rows = list(source_requests("agentx", path, root_interval_s=1, mode="causal"))
    validate_graph(CausalNode.decode(row["causal"]) for row in rows)
    return {tuple(row["metadata"]["source_request_path"]): row for row in rows}


def subagent(at, first, *, status="completed"):
    return {"type": "subagent", "t": at, "agent_id": "child", "status": status,
            "requests": [request(first, hashes=(10,))]}


@pytest.mark.parametrize("status", ["completed", "async_launched"])
def test_real_explicit_spawn_does_not_replay_parent_to_spawn_gap(tmp_path, status):
    # Real root 13b532...: parent [1] ends at 4.061s; marker/child [2,0] is 5.012s.
    rows = replay(tmp_path, [request(.081, duration=3.98), subagent(5.012, 5.012, status=status),
                             request(10, hashes=(1, 2))])
    parent, child, following = rows[(0,)], rows[(1, 0)], rows[(2,)]
    assert child["causal"]["dependencies"] == [
        {"node_id": parent["id"], "event": "completed", "delay_ns": 0}]
    assert child["metadata"]["source_relative_s"] == 5.012
    assert child["metadata"]["source_spawn_s"] == 5.012
    assert child["metadata"]["join"] is (status != "async_launched")
    join_ids = {edge["node_id"] for edge in following["causal"]["dependencies"]}
    assert (child["id"] in join_ids) is (status != "async_launched")


def test_real_flat_spawn_does_not_replay_long_parent_to_spawn_gap(tmp_path):
    # Real root d44966...: [39] ends at 1691.338s; flat child [40] is 1873.314s.
    rows = replay(tmp_path, [request(1685.894, duration=5.444),
                             request(1873.314, duration=4.964, model="haiku"),
                             request(1984.859, hashes=(1, 2))])
    parent, child = rows[(0,)], rows[(1,)]
    assert parent["session"] != child["session"]
    assert child["causal"]["dependencies"] == [
        {"node_id": parent["id"], "event": "completed", "delay_ns": 0}]


@pytest.mark.parametrize("spawn,first,event,delay_ns", [
    (0, 2, "started", 2_000_000_000),
    (.5, 2.5, "started", 2_500_000_000),
    (.9999999, 2.9999999, "started", 2_999_999_900),
    (1, 3, "completed", 2_000_000_000),
    (1.0000001, 3.0000001, "completed", 2_000_000_000),
    (5, 8, "completed", 3_000_000_000),
], ids=["same-start-overlap", "overlap", "just-before-end", "exact-end", "just-after-end", "idle-gap"])
def test_spawn_offsets_follow_official_strict_overlap_boundary(tmp_path, spawn, first, event, delay_ns):
    rows = replay(tmp_path, [request(0), subagent(spawn, first)])
    assert rows[(1, 0)]["causal"]["dependencies"] == [
        {"node_id": rows[(0,)]["id"], "event": event, "delay_ns": delay_ns}]


@pytest.mark.parametrize("duration", [None, 0, -1, float("nan"), float("inf")],
                         ids=["missing", "zero", "negative", "nan", "infinite"])
def test_unknown_or_zero_duration_waits_for_completion_then_child_offset(tmp_path, duration):
    rows = replay(tmp_path, [request(0, duration=duration), subagent(5, 8)])
    parent, child = rows[(0,)], rows[(1, 0)]
    assert child["causal"]["dependencies"] == [
        {"node_id": parent["id"], "event": "completed", "delay_ns": 3_000_000_000}]
    assert parent["metadata"]["source_request_end_s"] == (0 if duration == 0 else None)


def graph_for(rows):
    sessions = {}
    for row in rows.values():
        sessions.setdefault(row["session"], []).append(
            SimpleNamespace(id=row["id"], causal=CausalNode.decode(row["causal"])))
    return Graph([SimpleNamespace(turns=turns) for turns in sessions.values()], 0, 1)


async def test_zero_width_parent_start_does_not_release_child_without_completion(tmp_path):
    rows = replay(tmp_path, [request(0, duration=0), subagent(0, 0)])
    graph = graph_for(rows)
    parent, child = rows[(0,)], rows[(1, 0)]
    graph.publish(parent["id"], "started", 100)
    pending = asyncio.create_task(graph.wait(CausalNode.decode(child["causal"]), ignore_delays=True))
    try:
        await asyncio.sleep(0)
        assert not pending.done()
        graph.publish(parent["id"], "completed", None)
        result = await asyncio.wait_for(pending, 1)
        assert result.reason == "dependency_unsatisfied"
    finally:
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)


async def test_overlapping_child_can_start_before_parent_completes(tmp_path):
    rows = replay(tmp_path, [request(0, duration=10), subagent(2, 2)])
    graph = graph_for(rows)
    graph.publish(rows[(0,)]["id"], "started", 100)
    result = await asyncio.wait_for(graph.wait(CausalNode.decode(rows[(1, 0)]["causal"]), ignore_delays=True), 1)
    assert result.reason is None
    assert (rows[(0,)]["id"], "completed") not in graph.events
