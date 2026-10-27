import asyncio
from graphlib import CycleError
from time import perf_counter_ns
from types import SimpleNamespace

import pytest

from perf_benchmark.core.causal import CausalNode, Dependency, validate_graph
from perf_benchmark.core.models import Session, Turn
from perf_benchmark.pipeline.preparation.payloads import PayloadRef
from perf_benchmark.pipeline.scheduling.causal import Graph, CausalStrategy
from perf_benchmark.plugins.scheduler.trace_causal import TraceCausalScheduler, parse_settings
from perf_benchmark.pipeline.contracts import LoadProfile, ResourceLimits, StopPlan, TrialPlan
from perf_benchmark.runtime.cancellation import CancellationToken


def node(name, branch="main", dependencies=(), at=0):
    return CausalNode("root", name, branch, 0, at, dependencies)


def sessions(*nodes):
    groups = {}
    for item in nodes:
        groups.setdefault(item.branch_id, []).append(Turn(id=item.node_id, causal=item, request_payload_ref=PayloadRef(0, 1)))
    return [Session(id=key, turns=turns) for key, turns in groups.items()]


@pytest.mark.parametrize("nodes,error", [
    ([node("a"), node("a")], ValueError),
    ([node("a", dependencies=(Dependency("missing", "completed"),))], ValueError),
    ([node("a", dependencies=(Dependency("b", "started"),)), node("b")], CycleError),
    ([node("a", at=2), node("b", at=1)], ValueError),
])
def test_graph_validation_includes_implicit_branch_serial_edges(nodes, error):
    with pytest.raises(error):
        validate_graph(nodes)


async def test_start_edge_can_release_before_completion_and_join_waits():
    parent, child = node("parent"), node("child", "child", (Dependency("parent", "started", 0),))
    join = node("join", dependencies=(Dependency("parent", "completed", 0), Dependency("child", "completed", 0)))
    graph = Graph(sessions(parent, child, join), perf_counter_ns(), 1)
    child_wait = asyncio.create_task(graph.wait(child))
    join_wait = asyncio.create_task(graph.wait(join))
    graph.publish("parent", "started", perf_counter_ns())
    assert (await asyncio.wait_for(child_wait, 1)).reason is None
    assert not join_wait.done()
    graph.publish("parent", "completed", perf_counter_ns())
    await asyncio.sleep(0)
    assert not join_wait.done()
    graph.publish("child", "completed", perf_counter_ns())
    assert (await asyncio.wait_for(join_wait, 1)).reason is None


async def test_terminal_without_actual_start_does_not_fabricate_start_edge():
    parent, child = node("parent"), node("child", "child", (Dependency("parent", "started", 0),))
    branches = sessions(parent, child)
    graph = Graph(branches, perf_counter_ns(), 1)
    graph.publish("parent", "completed", perf_counter_ns())
    graph.finish_branch(branches[0])
    assert (await asyncio.wait_for(graph.wait(child), 1)).reason == "dependency_unsatisfied"
    assert graph.coverage("dependency_unsatisfied").blocked == 1


async def test_unknown_interval_preserves_source_floor_and_is_cancellable():
    parent, child = node("parent"), node("child", "child", (Dependency("parent", "completed"),), at=600_000_000_000)
    graph = Graph(sessions(parent, child), perf_counter_ns(), 1)
    graph.publish("parent", "completed", perf_counter_ns())
    waiter = asyncio.create_task(graph.wait(child))
    await asyncio.sleep(0)
    assert not waiter.done()
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter


async def test_oversized_graph_rejects_before_any_session_runs():
    settings = parse_settings({"max_active_sessions": 1, "max_concurrency": 1})
    scheduler = TraceCausalScheduler(settings)
    plan = TrialPlan("causal", StopPlan(), ResourceLimits(1, 1, 1), LoadProfile("trace-causal"))
    strategy = CausalStrategy(plan, settings, 0)
    async def source():
        for session in sessions(node("a"), node("b", "child")):
            yield session
    calls, facts = [], []
    async def run(*args):
        calls.append(args)
    runner = SimpleNamespace(run=run, record_queue=lambda *args: None, record_scheduling=facts.append)
    with pytest.raises(ValueError, match="exceeds max_active_sessions"):
        await scheduler._run(SimpleNamespace(sessions=source(), runner=runner), strategy,
                             SimpleNamespace(cancellation=CancellationToken()))
    assert calls == [] and facts[0].admitted_attempts == 0


async def test_root_graphs_reserve_whole_branch_budget_until_all_branches_finish():
    from dataclasses import replace
    settings = parse_settings({'max_active_sessions': 2, 'max_concurrency': 1})
    scheduler = TraceCausalScheduler(settings)
    plan = TrialPlan('causal', StopPlan(), ResourceLimits(1, 1, 2), LoadProfile('trace-causal'))
    strategy = CausalStrategy(plan, settings, 0)
    first = sessions(node('a'), node('b', 'child'))
    second = sessions(replace(node('c'), graph_id='other'), replace(node('d', 'child'), graph_id='other'))
    entered, reserved, facts = [], [], []
    child_release = asyncio.Event()
    async def source():
        for session in [*first, *second]:
            yield session
    async def run(session, *args, **kwargs):
        entered.append(session.turns[0].causal.node_id)
        if entered[-1] == 'b':
            await child_release.wait()
        session.status = 'succeeded'
    def occupancy(kind, value):
        if kind == 'reserved_sessions':
            reserved.append(value)
    runner = SimpleNamespace(run=run, record_queue=occupancy, record_scheduling=facts.append)
    task = asyncio.create_task(scheduler._run(SimpleNamespace(sessions=source(), runner=runner), strategy,
                                             SimpleNamespace(cancellation=CancellationToken())))
    try:
        for _ in range(20):
            await asyncio.sleep(0)
            if 'b' in entered:
                break
        assert set(entered) == {'a','b'}
        child_release.set()
        await asyncio.wait_for(task, 1)
        assert entered == ['a','b','c','d'] and max(reserved) == 2 and reserved[-1] == 0
        assert len(facts[0].graph_coverage) == 2
    finally:
        child_release.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
