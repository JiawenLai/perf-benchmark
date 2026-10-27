"""SPAWN sticky affinity versus FORK sharing. Pinned to AIPerf #1567 / harness #52."""
import json

from perf_benchmark.core.causal import CausalNode
from perf_benchmark.core.models import Session, Turn
from perf_benchmark.corpus.trace_sources import source_requests
from perf_benchmark.pipeline.contracts import LoadProfile, ResourceLimits, StopPlan, TrialPlan
from perf_benchmark.pipeline.preparation.payloads import PayloadRef
from perf_benchmark.pipeline.scheduling.causal import CausalStrategy, Graph
from perf_benchmark.plugins.scheduler.trace_causal import parse_settings
from perf_benchmark.pipeline.scheduling.sticky import StickyRouter, StickyTurn


def turn(correlation, index, total, parent=None, mode=None, has_forks=False):
    return StickyTurn(correlation, index, total, parent, mode, has_forks)


def spawn(correlation, index, total, parent="root"):
    return turn(correlation, index, total, parent, "spawn")


def test_spawn_rootless_pins_own_entry_and_does_not_mint_parent():
    router = StickyRouter(2)
    first = router.route(spawn("kid", 0, 2))
    assert "root" not in router.sticky
    assert router.sticky["kid"].worker_id == first
    assert router.sticky["kid"].root_key == "kid"
    assert router.route(spawn("kid", 1, 2)) == first
    assert "kid" not in router.sticky
    assert router.copies("kid") == 0
    assert sum(worker.active_sessions for worker in router.workers.values()) == 0


def test_spawn_stays_pinned_after_parent_entry_pops():
    router = StickyRouter(2)
    parent = router.route(turn("root", 0, 2))
    assert router.route(spawn("kid", 0, 4)) == parent
    assert router.route(turn("root", 1, 2)) == parent
    assert "root" not in router.sticky
    seen = [router.route(spawn("kid", index, 4)) for index in range(1, 4)]
    assert seen == [parent, parent, parent]
    assert router.copies("kid") == 0
    assert all(not worker.user_sessions for worker in router.workers.values())


def test_spawn_does_not_follow_parent_that_starts_later():
    router = StickyRouter(2)
    kid = router.route(spawn("kid", 0, 4))
    root = router.route(turn("root", 0, 3))
    assert root != kid
    assert [router.route(spawn("kid", index, 4)) for index in range(1, 4)] == [kid, kid, kid]
    assert router.copies("kid") == 0


def test_fork_shares_parent_entry_and_spawn_does_not():
    router = StickyRouter(2)
    parent = router.route(turn("root", 0, 2, has_forks=True))
    assert router.register_child_routing("root", "forked")
    before = router.workers[parent].active_sessions
    assert router.route(turn("forked", 0, 2, "root", "fork")) == parent
    assert router.route(turn("forked", 1, 2, "root", "fork")) == parent
    assert router.workers[parent].active_sessions == before
    assert router.sticky["forked"] is router.sticky["root"]
    assert "kid" not in router.sticky
    spawned = router.route(spawn("kid", 0, 2))
    assert router.sticky["kid"].root_key == "kid"
    assert router.sticky["kid"] is not router.sticky["root"]
    assert router.route(spawn("kid", 1, 2)) == spawned


def test_fork_without_parent_entry_can_change_workers_and_does_not_mint_parent():
    router = StickyRouter(2)
    first = router.route(turn("forked", 0, 2, "root", "fork"))
    assert "root" not in router.sticky
    assert router.workers[first].active_sessions == 0
    router.route(turn("other", 0, 2))
    second = router.route(turn("forked", 1, 2, "root", "fork"))
    assert first != second
    assert "root" not in router.sticky
    assert "forked" not in router.sticky


def test_spawn_without_parent_entry_does_not_bounce_when_load_moves():
    router = StickyRouter(2)
    first = router.route(spawn("kid", 0, 3))
    router.route(turn("other", 0, 2))
    assert router.route(spawn("kid", 1, 3)) == first
    assert router.route(spawn("kid", 2, 3)) == first
    assert router.copies("kid") == 0
    assert router.copies("other") == 1


def test_early_stop_keeps_spawn_entry_until_run_end():
    router = StickyRouter(2)
    worker = router.route(spawn("kid", 0, 3))
    assert router.sticky["kid"].worker_id == worker
    assert router.copies("kid") == 1
    assert "kid" in router.workers[worker].active_session_ids


def _causal(name, branch, at=0):
    return CausalNode("graph", name, branch, 0, at)


def _session(session_id, branch, count, **metadata):
    turns = [
        Turn(
            id=f"{session_id}-{index}",
            ordinal=index,
            causal=_causal(f"{session_id}-{index}", branch, index),
            request_payload_ref=PayloadRef(0, 1),
            metadata={"correlation_id": session_id, **metadata},
        )
        for index in range(count)
    ]
    session = Session(id=session_id, turns=turns)
    session.link()
    return session


class _Control:
    def observe_started(self, callback):
        del callback

    async def send(self):
        return None


async def test_strategy_spawn_child_has_no_cross_worker_bounce_after_parent_ends():
    settings = parse_settings({"max_active_sessions": 4, "max_concurrency": 2})
    plan = TrialPlan("trace-causal", StopPlan(), ResourceLimits(2, 4, 2), LoadProfile("trace-causal"))
    strategy = CausalStrategy(plan, settings, 0)
    parent = _session("root", "main", 2)
    child = _session("kid", "main/kid", 3, parent_correlation_id="root", branch_mode="spawn", join=True)
    strategy.graphs["graph"] = Graph([parent, child], 0, 1)
    order = [parent.turns[0], child.turns[0], parent.turns[1], child.turns[1], child.turns[2]]
    workers = []
    for item in order:
        await strategy.run_turn(item, _Control())
        if item.metadata["correlation_id"] == "kid" and "kid" in strategy.router.sticky:
            workers.append(strategy.router.sticky["kid"].worker_id)
    assert workers
    assert len(set(workers)) == 1
    assert "root" not in strategy.router.sticky
    assert "kid" not in strategy.router.sticky
    assert strategy.router.copies("kid") == 0
    assert strategy._fork_holds == set()
    assert all(not worker.user_sessions for worker in strategy.router.workers.values())


async def test_strategy_fork_hold_shares_parent_and_spawn_early_stop_is_kept():
    settings = parse_settings({"max_active_sessions": 4, "max_concurrency": 2})
    plan = TrialPlan("trace-causal", StopPlan(), ResourceLimits(2, 4, 2), LoadProfile("trace-causal"))
    strategy = CausalStrategy(plan, settings, 0)
    parent = _session("root", "main", 1, has_forks=True)
    forked = _session("forked", "main/fork", 2, parent_correlation_id="root", branch_mode="fork")
    stopped = _session("kid", "main/kid", 2, parent_correlation_id="root", branch_mode="spawn")
    strategy.graphs["graph"] = Graph([parent, forked, stopped], 0, 1)
    await strategy.run_turn(parent.turns[0], _Control())
    parent_worker = strategy.router.sticky["root"].worker_id
    await strategy.run_turn(forked.turns[0], _Control())
    await strategy.run_turn(forked.turns[1], _Control())
    assert strategy.router.sticky["forked"] is strategy.router.sticky["root"]
    assert strategy.router.sticky["root"].worker_id == parent_worker
    strategy.release_fork(forked)
    assert "root" not in strategy.router.sticky
    await strategy.run_turn(stopped.turns[0], _Control())
    assert strategy.router.sticky["kid"].root_key == "kid"
    assert strategy.router.copies("kid") == 1
    strategy.release_fork(stopped)
    assert "kid" in strategy.router.sticky


def test_agentx_spawn_metadata_names_parent_and_join(tmp_path):
    path = tmp_path / "agentx.jsonl"
    path.write_text(json.dumps({
        "id": "root",
        "models": ["m"],
        "block_size": 64,
        "hash_id_scope": "local",
        "requests": [
            {"type": "n", "t": 0, "model": "m", "in": 1, "out": 1, "hash_ids": [1], "api_time": 0.1},
            {"type": "subagent", "t": 0.2, "agent_id": "async", "status": "async_launched", "requests": [
                {"type": "n", "t": 0.3, "model": "m", "in": 1, "out": 1, "hash_ids": [2], "api_time": 5},
            ]},
            {"type": "subagent", "t": 0.4, "agent_id": "joined", "duration_ms": 400, "requests": [
                {"type": "n", "t": 0.5, "model": "m", "in": 1, "out": 1, "hash_ids": [3], "api_time": 0.1},
                {"type": "subagent", "t": 0.6, "agent_id": "nested", "status": "async_launched", "requests": [
                    {"type": "s", "t": 0.7, "model": "m", "in": 1, "out": 1, "hash_ids": [4], "api_time": 2},
                ]},
            ]},
            {"type": "n", "t": 1, "model": "m", "in": 2, "out": 1, "hash_ids": [1, 5], "api_time": 0.1},
        ],
    }) + "\n")
    rows = list(source_requests("agentx", path, root_interval_s=1, mode="causal"))
    by_branch = {}
    for row in rows:
        by_branch.setdefault(row["metadata"]["source_branch_id"], []).append(row)
    main = by_branch["main"][0]["metadata"]
    assert main["correlation_id"] == "agentx:root:main"
    assert "parent_correlation_id" not in main and "branch_mode" not in main
    async_child = by_branch["main/async"][0]["metadata"]
    assert async_child["branch_mode"] == "spawn"
    assert async_child["parent_correlation_id"] == "agentx:root:main"
    assert async_child["correlation_id"] == "agentx:root:main/async"
    assert async_child["join"] is False
    joined = by_branch["main/joined"][0]["metadata"]
    assert joined["branch_mode"] == "spawn" and joined["join"] is True
    assert joined["parent_correlation_id"] == "agentx:root:main"
    nested = by_branch["main/joined/nested"][0]["metadata"]
    assert nested["parent_correlation_id"] == "agentx:root:main/joined"
    assert nested["branch_mode"] == "spawn" and nested["join"] is False
    timeline = list(source_requests("agentx", path, root_interval_s=1, mode="timeline"))
    assert all("parent_correlation_id" not in row["metadata"] for row in timeline)
