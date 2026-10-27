"""Source-time snapshots select immutable plans without inventing request facts."""

from dataclasses import FrozenInstanceError

import pytest

from perf_benchmark.core.causal import CausalNode, Dependency
from perf_benchmark.core.models import freeze_snapshot
from perf_benchmark.pipeline.preparation.graph_replay import graph_snapshot, sample_graph_snapshot
from perf_benchmark.pipeline.preparation.payloads import PayloadRef
from perf_benchmark.pipeline.preparation.streaming import _SessionPlan, _TurnPlan


SECOND = 1_000_000_000


def plan(ordinal, branch, times, *, parent=None, spawn=None, spawning_node=None,
         edges=None, ends=None, root_ns=0):
    turns = []
    for index, at in enumerate(times):
        metadata = {"correlation_id": branch, "source_relative_s": at,
                    "source_spawn_s": spawn, "source_request_end_s": (ends or {}).get(index)}
        if parent is not None:
            metadata["parent_correlation_id"] = parent
        if index == 0 and spawning_node is not None:
            metadata["source_spawn_node_id"] = spawning_node
        deps = list((edges or {}).get(index, ()))
        if index:
            deps.append(Dependency(f"{branch}:{index - 1}", "completed", 0))
        causal = CausalNode("trace", f"{branch}:{index}", branch, root_ns,
                            root_ns + round(at * SECOND), tuple(deps))
        turns.append(_TurnPlan(index, None, causal, "chat", "snapshot", PayloadRef(0, 2),
                               None, 1, 1, 1, freeze_snapshot(metadata), None, None))
    return _SessionPlan(ordinal, branch, tuple(turns))


def test_snapshot_primes_only_live_chain_prefix_and_retains_join_gate():
    parent = plan(10, "main", [0, 12], edges={1: [Dependency("child:1", "completed", 0)]})
    child = plan(20, "child", [2, 10], parent="main", spawn=1, spawning_node="main:0")
    dead = plan(30, "dead", [1, 3], parent="main", spawn=1, spawning_node="main:0")

    snapshot = graph_snapshot((parent, child, dead), t_star_ns=5 * SECOND)

    assert snapshot is not None
    assert snapshot.completed_node_ids == frozenset({"main:0", "child:0", "dead:0", "dead:1"})
    assert [(state.plan_ordinal, state.next_turn_index, state.primer_turn_index,
             state.first_offset_ns, state.waiting_on_children, state.gate_node_ids)
            for state in snapshot.states] == [
        (10, 1, 0, 7 * SECOND, True, ("child:1",)),
        (20, 1, 0, 5 * SECOND, False, ()),
    ]
    assert snapshot.future_plan_ordinals == ()
    with pytest.raises(FrozenInstanceError):
        snapshot.t_star_ns = 0
    assert len(parent.turns) == 2
    assert parent.turns[1].causal.dependencies[0].node_id == "child:1"


def test_source_start_boundary_completes_crossing_request_without_inflight_recreation():
    source = plan(0, "main", [0, 10, 20], ends={0: 100})

    snapshot = graph_snapshot((source,), t_star_ns=10 * SECOND)

    assert snapshot.completed_node_ids == frozenset({"main:0"})
    assert snapshot.states[0].next_turn_index == 1
    assert snapshot.states[0].primer_turn_index == 0
    assert snapshot.states[0].first_offset_ns == 0


def test_completed_spawn_turn_restores_delayed_child_but_future_spawn_is_retained():
    parent = plan(0, "main", [0, 8, 30])
    delayed = plan(1, "delayed", [20, 25], parent="main", spawn=10, spawning_node="main:0")
    future = plan(2, "future", [15, 22], parent="main", spawn=9, spawning_node="main:1",
                  edges={0: [Dependency("main:1", "completed", 7 * SECOND)]})

    snapshot = graph_snapshot((parent, delayed, future), t_star_ns=5 * SECOND)

    assert [state.plan_ordinal for state in snapshot.states] == [0, 1]
    assert snapshot.states[1].next_turn_index == 0
    assert snapshot.states[1].primer_turn_index is None
    assert snapshot.states[1].first_offset_ns == 15 * SECOND
    assert snapshot.future_plan_ordinals == (2,)
    assert future.turns[0].causal.dependencies[0].node_id == "main:1"


def test_background_child_survives_finished_parent_and_keeps_relative_offset():
    parent = plan(0, "main", [0, 2], root_ns=900 * SECOND)
    child = plan(1, "child", [1, 12], parent="main", spawn=1,
                 spawning_node="main:0", root_ns=900 * SECOND)

    snapshot = graph_snapshot((parent, child), t_star_ns=5 * SECOND)

    assert [state.plan_ordinal for state in snapshot.states] == [1]
    assert snapshot.states[0].first_offset_ns == 7 * SECOND
    assert snapshot.states[0].primer_turn_index == 0
    assert snapshot.completed_node_ids == frozenset({"main:0", "main:1", "child:0"})


def test_unknown_spawn_has_conservative_first_start_boundary():
    parent = plan(0, "main", [0, 20])
    child = plan(1, "child", [10, 15], parent="main")

    before = graph_snapshot((parent, child), t_star_ns=5 * SECOND)
    at_start = graph_snapshot((parent, child), t_star_ns=10 * SECOND)

    assert before.future_plan_ordinals == (1,)
    assert [state.plan_ordinal for state in at_start.states] == [0, 1]
    assert at_start.states[1].primer_turn_index is None


def test_snapshot_after_last_start_has_no_live_state():
    assert graph_snapshot((plan(0, "main", [0, 2]),), t_star_ns=3 * SECOND) is None


def test_sampling_uses_start_bounds_ignoring_long_response_end():
    source = plan(0, "main", [0, 10, 20], ends={2: 1000})
    sampled = sample_graph_snapshot((source,), seed=17, lane=3, min_ratio=0.25, max_ratio=0.75)
    repeated = sample_graph_snapshot((source,), seed=17, lane=3, min_ratio=0.25, max_ratio=0.75)

    assert sampled == repeated
    # Pinned upstream trajectory_source seed and millisecond sampling result.
    assert sampled.t_star_ns == 9_252_829_109
    assert sample_graph_snapshot((source,), seed=17, lane=4) != sampled


@pytest.mark.parametrize("minimum,maximum", [(-0.1, 0.5), (0.8, 0.2), (0.5, 1.1),
                                             (float("nan"), 0.5), (0.5, float("inf"))])
def test_invalid_snapshot_sampling_range_is_rejected(minimum, maximum):
    with pytest.raises(ValueError, match="ratio"):
        sample_graph_snapshot((plan(0, "main", [0, 2]),), seed=1,
                              min_ratio=minimum, max_ratio=maximum)
