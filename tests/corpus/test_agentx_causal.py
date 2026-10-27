"""AgentX replay expectations at the source-to-prepared-row boundary."""

import json

import pytest
import pyarrow as pa
import pyarrow.parquet as pq

from perf_benchmark.core.causal import CausalNode, validate_graph
from perf_benchmark.corpus.trace_sources import source_requests


def request(at, hashes, *, duration=1, model="opus", **extra):
    return {"type": "n", "t": at, "api_time": duration, "model": model,
            "in": 64 * max(1, len(hashes)), "out": 8, "hash_ids": hashes, **extra}


def replay(tmp_path, requests, *, mode="causal"):
    path = tmp_path / "agentx.jsonl"
    path.write_text(json.dumps({"id": "root", "models": ["opus", "haiku"],
                                "block_size": 64, "hash_id_scope": "local",
                                "requests": requests}) + "\n")
    rows = list(source_requests("agentx", path, root_interval_s=1, mode=mode))
    if mode == "causal":
        validate_graph(CausalNode.decode(row["causal"]) for row in rows)
    return rows


def test_overlapping_contexts_are_independent_sessions(tmp_path):
    rows = replay(tmp_path, [request(0, [1, 2], duration=10),
                             request(2, [1, 3]),
                             request(12, [1, 2, 4])])

    assert len(rows) == 3
    assert rows[0]["session"] != rows[1]["session"]
    assert rows[0]["session"] == rows[2]["session"]
    assert rows[1]["causal"]["dependencies"] == [
        {"node_id": rows[0]["id"], "event": "started", "delay_ns": 2_000_000_000}]
    assert rows[1]["causal"]["not_before_ns"] == 2_000_000_000
    assert rows[1]["metadata"]["source_spawn_s"] == 2
    assert rows[1]["metadata"]["source_spawn_node_id"] == rows[0]["id"]


@pytest.mark.parametrize("requests,expected", [
    ([request(0, [1, 2, 3, 4]), request(2, [1, 2, 9]), request(4, [1, 2, 9, 8])],
     {(0, 1, 2)}),
    ([request(0, [1, 2, 3]), request(2, [1, 2, 9]), request(4, [1, 2, 3, 4]),
      request(6, [1, 2, 9, 5])], {(0, 2), (1, 3)}),
    ([request(0, [1, 2]), request(2, [1, 2, 3], model="haiku")], {(0,), (1,)}),
    ([request(0, [1, 2, 3, 4]), request(3602, [1, 9])], {(0,), (1,)}),
    ([request(0, [1, 2, 3, 4]), request(3602, [1, 2, 9])], {(0, 1)}),
    ([request(0, [99]), request(2, [1, 2]), request(3, [1, 3], duration=10),
      request(4, [1, 2, 4])], {(0, 1, 3), (2,)}),
    ([request(0, []), request(2, [1, 2]), request(3, []), request(4, [1, 2, 3])],
     {(0, 1, 2, 3)}),
], ids=["compaction", "future-pullback", "cross-model", "long-gap-low-overlap",
        "long-gap-high-overlap", "leading-preamble-retained", "empty-hashes-retained"])
def test_official_context_chain_membership(tmp_path, requests, expected):
    rows = replay(tmp_path, requests)
    streams = {}
    for row in rows:
        streams.setdefault(row["session"], []).append(row["metadata"]["source_request_index"])
    assert {tuple(indices) for indices in streams.values()} == expected
    assert len(rows) == len(requests)
    assert len({row["id"] for row in rows}) == len(requests)


def test_source_timestamps_determine_end_to_start_not_declared_think_time(tmp_path):
    rows = replay(tmp_path, [request(0, [1, 2], duration=10),
                             request(12, [1, 2, 3], think_time=12)])
    assert rows[1]["causal"]["dependencies"] == [
        {"node_id": rows[0]["id"], "event": "completed", "delay_ns": 2_000_000_000}]
    assert rows[0]["metadata"]["source_request_end_s"] == 10
    assert rows[1]["metadata"]["source_think_time_s"] == 12


@pytest.mark.parametrize("duration,availability", [(None, "missing"), (-1, "invalid"),
                                                   (float("nan"), "invalid")])
def test_unknown_response_end_is_not_fabricated_as_observed_zero(tmp_path, duration, availability):
    rows = replay(tmp_path, [request(0, [1], duration=duration), request(2, [1, 2])])
    assert rows[0]["metadata"]["source_api_time_s"] is None
    assert rows[0]["metadata"]["source_request_end_s"] is None
    assert rows[0]["metadata"]["source_api_time_availability"] == availability
    assert rows[1]["causal"]["dependencies"][0]["delay_ns"] == 2_000_000_000
    json.dumps(rows, allow_nan=False)


def test_subagent_chains_preserve_their_individual_first_request_offsets(tmp_path):
    rows = replay(tmp_path, [request(0, [1], duration=1),
                             {"type": "subagent", "t": 5, "agent_id": "child", "requests": [
                                 request(8, [10, 11], duration=5), request(9, [10, 12], duration=5)]},
                             request(20, [1, 2])])
    parent, first, second, joined = rows
    assert first["session"] != second["session"]
    assert first["causal"]["dependencies"] == [
        {"node_id": parent["id"], "event": "completed", "delay_ns": 3_000_000_000}]
    assert second["causal"]["dependencies"] == [
        {"node_id": parent["id"], "event": "completed", "delay_ns": 4_000_000_000}]
    assert {dependency["node_id"] for dependency in joined["causal"]["dependencies"]} == {
        parent["id"], first["id"], second["id"]}
    assert first["metadata"]["join"] and second["metadata"]["join"]
    assert first["metadata"]["source_spawn_s"] == 5
    assert first["metadata"]["source_spawn_node_id"] == parent["id"]
    assert first["metadata"]["source_subagent_end_source"] == "inferred_request_intervals"


def test_declared_subagent_duration_is_distinguished_from_inferred_end(tmp_path):
    rows = replay(tmp_path, [request(0, [1]),
                             {"type": "subagent", "t": 5, "agent_id": "child", "duration_ms": 2000,
                              "requests": [request(5, [10])]}, request(8, [1, 2])])
    child = next(row for row in rows if row["metadata"].get("source_agent_id") == "child")
    assert child["metadata"]["source_subagent_end_s"] == 7
    assert child["metadata"]["source_subagent_end_source"] == "recorded_duration"


@pytest.mark.parametrize("duration_ms", [None, 2000])
def test_asynchronous_subagent_does_not_add_parent_join(tmp_path, duration_ms):
    marker = {"type": "subagent", "t": 2, "agent_id": "background", "status": "async_launched",
              "requests": [request(3, [10])]}
    if duration_ms is not None:
        marker["duration_ms"] = duration_ms
    parent, child, following = replay(tmp_path, [request(0, [1]), marker, request(10, [1, 2])])
    assert not child["metadata"]["join"]
    assert child["metadata"]["source_subagent_status"] == "async_launched"
    assert {edge["node_id"] for edge in following["causal"]["dependencies"]} == {parent["id"]}
    assert child["causal"]["dependencies"][0]["node_id"] == parent["id"]


def test_parent_joins_pending_nested_synchronous_subtree(tmp_path):
    rows = replay(tmp_path, [request(0, [1]),
        {"type": "subagent", "t": 2, "agent_id": "child", "requests": [request(3, [10]),
            {"type": "subagent", "t": 4, "agent_id": "grandchild", "requests": [request(5, [20], duration=5)]}]},
        request(12, [1, 2])])
    parent, child, grandchild, following = rows
    assert {edge["node_id"] for edge in following["causal"]["dependencies"]} == {
        parent["id"], child["id"], grandchild["id"]}


def test_async_descendant_completion_does_not_delay_ancestor_join(tmp_path):
    rows = replay(tmp_path, [request(0, [1]),
        {"type": "subagent", "t": 2, "agent_id": "child", "requests": [request(3, [10]),
            {"type": "subagent", "t": 4.5, "agent_id": "background", "status": "async_launched",
             "requests": [request(5, [20], duration=25)]}]},
        request(12, [1, 2]), request(40, [1, 2, 3])])
    parent, child, background, first, last = rows
    assert child["metadata"]["source_subagent_end_s"] == 4.5
    assert {edge["node_id"] for edge in first["causal"]["dependencies"]} == {parent["id"], child["id"]}
    assert {edge["node_id"] for edge in last["causal"]["dependencies"]} == {first["id"]}
    assert not background["metadata"]["join"]


def test_nested_recorded_duration_remains_a_synchronous_scope_boundary(tmp_path):
    rows = replay(tmp_path, [request(0, [1]),
        {"type": "subagent", "t": 2, "agent_id": "child", "requests": [request(3, [10]),
            {"type": "subagent", "t": 4, "agent_id": "grandchild", "duration_ms": 26000,
             "requests": [request(5, [20], duration=2)]}]},
        request(12, [1, 2]), request(40, [1, 2, 3])])
    parent, child, grandchild, first, last = rows
    assert child["metadata"]["source_subagent_end_s"] == 30
    assert grandchild["metadata"]["source_subagent_end_source"] == "recorded_duration"
    assert {edge["node_id"] for edge in first["causal"]["dependencies"]} == {parent["id"]}
    assert {edge["node_id"] for edge in last["causal"]["dependencies"]} == {
        first["id"], child["id"], grandchild["id"]}


def test_wrapper_without_model_requests_propagates_ancestor_launch(tmp_path):
    rows = replay(tmp_path, [request(0, [1]),
        {"type": "subagent", "t": 2, "agent_id": "wrapper", "requests": [
            {"type": "subagent", "t": 4, "agent_id": "child", "requests": [request(5, [10])]}]},
        request(12, [1, 2])])
    parent, child, following = rows
    assert child["causal"]["dependencies"] == [
        {"node_id": parent["id"], "event": "completed", "delay_ns": 3_000_000_000}]
    assert child["metadata"]["source_spawn_node_id"] == parent["id"]
    assert child["metadata"]["source_spawn_s"] == 4
    assert {edge["node_id"] for edge in following["causal"]["dependencies"]} == {parent["id"], child["id"]}


def test_subagents_join_the_first_parent_after_their_own_recorded_end(tmp_path):
    rows = replay(tmp_path, [request(0, [1], duration=0.1),
                             {"type": "subagent", "t": 0.5, "agent_id": "short", "requests": [request(1, [10], duration=5)]},
                             {"type": "subagent", "t": 0.6, "agent_id": "medium", "requests": [request(1, [20], duration=11.5)]},
                             {"type": "subagent", "t": 0.7, "agent_id": "background", "requests": [request(1, [30], duration=23)]},
                             request(6, [1, 2]), request(20, [1, 2, 3])])
    by_time = {row["metadata"]["source_relative_s"]: row for row in rows if row["metadata"]["source_branch_id"] == "main"}
    children = {row["metadata"]["source_agent_id"]: row for row in rows if "source_agent_id" in row["metadata"]}
    at_six = {edge["node_id"] for edge in by_time[6]["causal"]["dependencies"]}
    at_twenty = {edge["node_id"] for edge in by_time[20]["causal"]["dependencies"]}
    assert children["short"]["id"] in at_six
    assert children["medium"]["id"] not in at_six
    assert children["medium"]["id"] in at_twenty
    assert children["background"]["id"] not in at_six | at_twenty
    assert children["short"]["metadata"]["join"]
    assert children["medium"]["metadata"]["join"]
    assert not children["background"]["metadata"]["join"]


def test_rootless_subagent_is_retained_without_moving_first_parent_earlier(tmp_path):
    rows = replay(tmp_path, [{"type": "subagent", "t": 1, "agent_id": "early", "requests": [request(2, [10])]},
                             request(10, [1])])
    assert len(rows) == 2
    assert rows[0]["causal"]["dependencies"] == []
    assert rows[1]["causal"]["not_before_ns"] == 10_000_000_000
    assert rows[1]["causal"]["dependencies"] == [
        {"node_id": rows[0]["id"], "event": "completed", "delay_ns": None}]


def test_equal_start_zero_width_cross_model_spawn_waits_for_parent_completion(tmp_path):
    rows = replay(tmp_path, [request(0, [1], duration=0), request(0, [1, 2], model="haiku")])
    assert rows[0]["session"] != rows[1]["session"]
    assert rows[1]["causal"]["dependencies"] == [
        {"node_id": rows[0]["id"], "event": "completed", "delay_ns": 0}]


def test_timeline_preserves_all_requests_without_causal_constraints(tmp_path):
    requests = [request(0, [1, 2], duration=10), request(2, [1, 3]), request(12, [1, 2, 4])]
    rows = replay(tmp_path, requests, mode="timeline")
    assert len(rows) == len(requests)
    assert len({row["session"] for row in rows}) == len(requests)
    assert all(row["causal"] is None for row in rows)
    assert [row["metadata"]["source_relative_s"] for row in rows] == [0, 2, 12]


def test_cross_stream_frontier_preserves_transitive_overlap_without_extra_barriers(tmp_path):
    rows = replay(tmp_path, [request(0, [90], duration=0),
                             {"type": "subagent", "t": 0.5, "agent_id": "child", "requests": [
                                 request(1, [1, 2], duration=10), request(2, [1, 9]),
                                 request(4, [1, 9, 2]), request(6, [1, 8]),
                                 request(9, [1, 9, 2, 4]), request(13, [1, 2, 3])]},
                             request(20, [90, 91])])
    child = {row["metadata"]["source_request_index"]: row for row in rows
             if row["metadata"]["source_branch_id"] == "main/child"}
    assert len(rows) == 8
    assert child[2]["causal"]["dependencies"] == [
        {"node_id": child[1]["id"], "event": "completed", "delay_ns": 1_000_000_000}]
    assert child[5]["causal"]["dependencies"] == [
        {"node_id": child[0]["id"], "event": "completed", "delay_ns": 2_000_000_000},
        {"node_id": child[4]["id"], "event": "completed", "delay_ns": 0}]


def test_jsonl_and_parquet_union_records_have_the_same_replay(tmp_path):
    requests = [request(0, [1]),
                {"type": "subagent", "t": 1, "agent_id": "child", "duration_ms": 2000,
                 "requests": [request(2, [10])]},
                request(4, [1, 2], type="s", ttft=0.2)]
    expected = replay(tmp_path, requests)
    source = json.loads((tmp_path / "agentx.jsonl").read_text())
    path = tmp_path / "agentx.parquet"
    pq.write_table(pa.Table.from_pylist([source]), path)
    assert list(source_requests("agentx", path, root_interval_s=1, mode="causal")) == expected
