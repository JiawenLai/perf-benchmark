"""Immutable source-time views for replaying an already prepared causal graph.

AgentX snapshots use request starts: every start before t* belongs to the
completed source prefix, including an interval whose recorded end crosses t*.
These prefixes are replay initial conditions, never measured completions.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import math
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from perf_benchmark.pipeline.preparation.streaming import _SessionPlan


@dataclass(frozen=True, slots=True)
class ChainSnapshot:
    plan_ordinal: int
    next_turn_index: int
    primer_turn_index: int | None
    first_offset_ns: int
    waiting_on_children: bool
    gate_node_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class GraphSnapshot:
    # Relative to the graph's source root arrival, not the replay clock.
    t_star_ns: int
    states: tuple[ChainSnapshot, ...]
    completed_node_ids: frozenset[str]
    future_plan_ordinals: tuple[int, ...]


def _graph_nodes(plans: tuple[_SessionPlan, ...]):
    if not plans or any(not plan.turns for plan in plans):
        raise ValueError("graph snapshot requires nonempty source plans")
    if len({plan.ordinal for plan in plans}) != len(plans):
        raise ValueError("graph snapshot plan ordinals must be unique")
    turns = [turn for plan in plans for turn in plan.turns]
    if any(turn.causal is None or turn.context_mode != "snapshot" for turn in turns):
        raise ValueError("graph snapshot requires causal full-prompt snapshots")
    nodes = [turn.causal for turn in turns]
    if len({(node.graph_id, node.root_ns) for node in nodes}) != 1:
        raise ValueError("graph snapshot requires exactly one source graph")
    return nodes


def graph_snapshot(
    plans: tuple[_SessionPlan, ...], *, t_star_ns: int,
) -> GraphSnapshot | None:
    """Select live chains, their one-request primers, and deferred future chains.

    Plans remain unchanged. ``completed_node_ids`` are the exact skipped
    prefixes; callers must remove their dependency edges as initial conditions.
    ``gate_node_ids`` retain the next request's unfinished cross-chain completion
    prerequisites, including JOINs. Future plans keep their ordinary SPAWN edges.
    """
    if type(t_star_ns) is not int or t_star_ns < 0:
        raise ValueError("snapshot t_star_ns must be a nonnegative integer")
    nodes = _graph_nodes(plans)
    root_ns = nodes[0].root_ns
    completed = frozenset(node.node_id for node in nodes
                          if node.not_before_ns - root_ns < t_star_ns)
    states, future = [], []
    for plan in plans:
        next_index = next((index for index, turn in enumerate(plan.turns)
                           if turn.causal.not_before_ns - root_ns >= t_star_ns), None)
        if next_index is None:
            continue
        first = plan.turns[0]
        metadata = first.metadata
        spawn = metadata.get("source_spawn_s")
        if spawn is not None and (isinstance(spawn, bool) or not isinstance(spawn, (int, float))
                                  or not math.isfinite(spawn) or spawn < 0):
            raise ValueError("source spawn must be a finite nonnegative time")
        spawn_ns = round(spawn * 1e9) if spawn is not None else first.causal.not_before_ns - root_ns
        active = (next_index > 0 or metadata.get("parent_correlation_id") is None
                  or spawn_ns <= t_star_ns
                  or metadata.get("source_spawn_node_id") in completed)
        if not active:
            future.append(plan.ordinal)
            continue
        next_node = plan.turns[next_index].causal
        own_ids = {turn.causal.node_id for turn in plan.turns}
        gates = tuple(dict.fromkeys(edge.node_id for edge in next_node.dependencies
                                   if edge.event == "completed" and edge.node_id not in completed
                                   and edge.node_id not in own_ids))
        states.append(ChainSnapshot(
            plan.ordinal, next_index, next_index - 1 if next_index else None,
            max(0, next_node.not_before_ns - root_ns - t_star_ns), bool(gates), gates,
        ))
    if not states:
        return None
    return GraphSnapshot(t_star_ns, tuple(states), completed, tuple(future))


def sample_graph_snapshot(
    plans: tuple[_SessionPlan, ...], *, seed: int, lane: int | None = None,
    min_ratio: float = 0.25, max_ratio: float = 0.75,
) -> GraphSnapshot | None:
    """Use AgentX's SHA-256 lane seed and uniform request-start time range."""
    if (not all(isinstance(value, (int, float)) and not isinstance(value, bool)
                and math.isfinite(value) for value in (min_ratio, max_ratio))
            or not 0 <= min_ratio <= max_ratio <= 1):
        raise ValueError("snapshot ratio range must satisfy 0 <= min <= max <= 1")
    if type(seed) is not int or (lane is not None and (type(lane) is not int or lane < 0)):
        raise ValueError("snapshot seed must be an integer and lane must be nonnegative")
    nodes = _graph_nodes(plans)
    starts_ms = [(node.not_before_ns - node.root_ns) / 1e6 for node in nodes]
    start, end = min(starts_ms), max(starts_ms)
    lo, hi = start + min_ratio * (end - start), start + max_ratio * (end - start)
    salt = f"{seed}:{nodes[0].graph_id}" + (f":{lane}" if lane is not None else "")
    derived_seed = int.from_bytes(hashlib.sha256(salt.encode()).digest()[:8], "big")
    t_star_ms = lo if hi == lo else float(np.random.default_rng(derived_seed).uniform(lo, hi))
    return graph_snapshot(plans, t_star_ns=round(t_star_ms * 1e6))
