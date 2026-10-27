import asyncio
from time import perf_counter_ns
from types import SimpleNamespace

import pytest

from perf_benchmark.core.causal import CausalNode, Dependency
from perf_benchmark.core.models import Session, Turn
from perf_benchmark.pipeline.contracts import LoadProfile, ResourceLimits, StopPlan, TrialPlan
from perf_benchmark.pipeline.preparation.payloads import PayloadRef
from perf_benchmark.plugins.scheduler.agentx_replay.strategy import AgentXStrategy
from perf_benchmark.plugins.scheduler.agentx_replay import AgentXReplayScheduler, parse_settings
from perf_benchmark.runtime.cancellation import CancellationToken


def setup(duration=10, lanes=1):
    settings = parse_settings({"duration_s": duration, "max_active_graphs": lanes, "max_concurrency": 2})
    plan = TrialPlan("agentx", StopPlan(duration_s=duration, on_exhausted="cycle"),
                     ResourceLimits(2, 2, 2), LoadProfile("agentx-replay", max_active_graphs=lanes, max_concurrency=2))
    cancellation = CancellationToken()
    return AgentXReplayScheduler(settings), AgentXStrategy(plan, settings, 0, cancellation=cancellation), cancellation


async def source(*, delayed=False):
    replay = 0
    while True:
        root = f"graph-{replay}"
        nodes = [CausalNode(root, root + ":root", "root", 0, 0),
                 CausalNode(root, root + ":child", "child", 0, 0,
                            (Dependency(root + ":root", "completed", 10**12),) if delayed else ())]
        for node in nodes:
            turn = Turn(id=node.node_id, request_payload_ref=PayloadRef(0, 1), causal=node,
                        metadata={"source_graph_id": "source"})
            session = Session(id=node.node_id, turns=[turn])
            session.link()
            yield session
        replay += 1


def complete(strategy, turn):
    now = perf_counter_ns()
    strategy.next_turn(turn, SimpleNamespace(request=SimpleNamespace(started_ns=now, response_completed_ns=now)))


async def test_lane_replenishes_only_after_whole_tree_and_keeps_bounded_source_summary():
    scheduler, strategy, cancellation = setup()
    entered, facts, occupancy = [], [], []
    child_wait = asyncio.Event()
    first_root_done, next_root = asyncio.Event(), asyncio.Event()

    async def run(session, admission):
        turn = session.turns[0]
        entered.append(turn.id)
        session.status = "running"
        if turn.id == "graph-0:child":
            await child_wait.wait()
        if turn.id == "graph-1:root":
            next_root.set()
        complete(strategy, turn)
        session.status = "succeeded"
        if turn.id == "graph-0:root":
            first_root_done.set()

    runner = SimpleNamespace(run=run, record_scheduling=facts.append,
                             record_queue=lambda name, value: occupancy.append(value))
    stream = source()
    task = asyncio.create_task(scheduler._run(SimpleNamespace(runner=runner, sessions=stream), strategy,
                                              SimpleNamespace(cancellation=cancellation)))
    try:
        await asyncio.wait_for(first_root_done.wait(), 1)
        await asyncio.sleep(0)
        assert not next_root.is_set()
        assert set(entered) == {"graph-0:root", "graph-0:child"}
        child_wait.set()
        await asyncio.wait_for(next_root.wait(), 1)
        cancellation.cancel("test_finished")
        await asyncio.gather(task, return_exceptions=True)
        assert max(occupancy) == 1 and occupancy[-1] == 0
        assert len(facts) == 1 and len(facts[0].graph_coverage) == 1
        assert facts[0].graph_coverage[0].instances >= 2
        assert facts[0].agentx.offered_graphs >= 2
        assert facts[0].agentx.warmup_completed is False
        assert facts[0].termination_reason == "test_finished"
        assert strategy.graphs == {} and strategy.router.sticky == {}
    finally:
        child_wait.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await stream.aclose()


async def test_deadline_stops_future_dependency_waits_but_drains_active_request():
    scheduler, strategy, cancellation = setup(duration=.02)
    facts, sent = [], []

    async def run(session, admission):
        turn = session.turns[0]
        eligibility = await strategy.wait_turn(turn)
        if eligibility.reason:
            return
        session.status = "running"
        sent.append(turn.id)
        await asyncio.sleep(.04)
        complete(strategy, turn)
        session.status = "succeeded"

    stream = source(delayed=True)
    runner = SimpleNamespace(run=run, record_scheduling=facts.append, record_queue=lambda *args: None)
    try:
        await asyncio.wait_for(scheduler._run(SimpleNamespace(runner=runner, sessions=stream), strategy,
                                               SimpleNamespace(cancellation=cancellation)), 1)
        assert sent == ["graph-0:root"]
        assert facts[0].graph_coverage[0].completed == 1
        assert facts[0].graph_coverage[0].blocked == 1
        assert facts[0].agentx.completed_graphs == 0
        assert facts[0].drain_duration_ms > 0
        assert facts[0].termination_reason == "duration_elapsed"
        assert not facts[0].demand_exhausted
    finally:
        await stream.aclose()


@pytest.mark.parametrize("setting,value", [("duration_s", 0), ("max_active_graphs", True), ("time_scale", 0), ("max_active_sessions", 1)])
def test_settings_reject_invalid_or_ambiguous_units(setting, value):
    settings = {"duration_s": 1, "max_active_graphs": 1, "max_concurrency": 1, setting: value}
    with pytest.raises((ValueError, TypeError)):
        parse_settings(settings)


async def test_pending_overload_fails_instead_of_recycling_until_deadline():
    from perf_benchmark.pipeline.scheduling.mechanics import SchedulerOverloaded
    from perf_benchmark.pipeline.contracts.scheduler import SchedulingStopped

    scheduler, strategy, cancellation = setup()
    strategy.attempts.capacity = 1
    facts, entered = [], []

    async def run(session, admission):
        entered.append(session.id)
        try:
            await strategy.attempts.offer()
        except SchedulingStopped:
            return
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            # ExecutionEngine marks cancellation when task teardown interrupts a Turn.
            cancellation.cancel("task_cancelled")
            raise

    stream = source()
    runner = SimpleNamespace(run=run, record_scheduling=facts.append, record_queue=lambda *args: None)
    try:
        with pytest.raises(SchedulerOverloaded):
            await asyncio.wait_for(scheduler._run(SimpleNamespace(runner=runner, sessions=stream), strategy,
                                                   SimpleNamespace(cancellation=cancellation)), 1)
        assert set(entered) == {"graph-0:root", "graph-0:child"}
        assert facts[0].termination_reason == "attempt_pending_overflow"
        assert facts[0].agentx.offered_graphs == 1
        assert strategy.graphs == {}
    finally:
        await stream.aclose()


async def test_cancellation_during_drain_is_preserved_in_final_fact():
    scheduler, strategy, cancellation = setup(duration=.02)
    entered, facts = asyncio.Event(), []

    async def run(session, admission):
        session.status = "running"
        entered.set()
        await cancellation.wait()
        session.status = "cancelled"

    stream = source()
    runner = SimpleNamespace(run=run, record_scheduling=facts.append, record_queue=lambda *args: None)
    task = asyncio.create_task(scheduler._run(SimpleNamespace(runner=runner, sessions=stream), strategy,
                                              SimpleNamespace(cancellation=cancellation)))
    try:
        await asyncio.wait_for(entered.wait(), 1)
        await asyncio.sleep(max(0, (strategy.deadline_ns - perf_counter_ns()) / 1e9) + .005)
        cancellation.cancel("cancelled_during_drain")
        await asyncio.wait_for(task, 1)
        assert facts[0].termination_reason == "cancelled_during_drain"
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await stream.aclose()
