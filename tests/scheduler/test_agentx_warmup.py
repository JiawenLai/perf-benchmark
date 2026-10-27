import asyncio
from time import perf_counter_ns
from types import SimpleNamespace

import pytest

from perf_benchmark.core.causal import CausalNode, Dependency
from perf_benchmark.core.models import Session, Turn
from perf_benchmark.pipeline.contracts import GraphReplayPlan, LoadProfile, ResourceLimits, StopPlan, TrialPlan
from perf_benchmark.pipeline.preparation.payloads import PayloadRef
from perf_benchmark.plugins.scheduler.agentx_replay.strategy import AgentXStrategy
from perf_benchmark.runtime.cancellation import CancellationToken


MS = 1_000_000


def setup(*, lanes=1, extra=0, snapshot=True, duration=1):
    plan = TrialPlan(
        "agentx", StopPlan(duration_s=duration, on_exhausted="cycle"),
        ResourceLimits(10, 10, 10),
        LoadProfile("agentx-replay", max_active_graphs=lanes, max_concurrency=10),
        graph_replay=GraphReplayPlan(.5, .5) if snapshot else None,
    )
    cancellation = CancellationToken()
    strategy = AgentXStrategy(plan, {"max_concurrency": 10, "time_scale": 1}, 0,
                              cancellation=cancellation, warmup_requests=extra)
    strategy.start_replay(perf_counter_ns() - MS * 100)
    return strategy, cancellation


def chain(graph_id, branch, starts, *, primer=False, root=0, t_star=20 * MS, parent=None):
    turns = []
    for index, start in enumerate(starts):
        node_id = f"{graph_id}:{branch}:{index}"
        dependencies = ((Dependency(turns[-1].causal.node_id, "completed", start - starts[index - 1]),)
                        if turns else ())
        metadata = {"correlation_id": branch, "snapshot_primer": primer and index == 0}
        if parent is not None:
            metadata["parent_correlation_id"] = parent
        if index == int(primer):
            metadata["snapshot_resume_offset_ns"] = start - t_star
        turns.append(Turn(id=node_id, request_payload_ref=PayloadRef(0, 1),
                          metadata=metadata,
                          causal=CausalNode(graph_id, node_id, branch, root_ns=root,
                                            not_before_ns=root + start, dependencies=dependencies)))
    session = Session(id=f"{graph_id}:{branch}", turns=turns, metadata={"snapshot_t_star_ns": t_star})
    session.link()
    return session


def register(strategy, sessions, lane=0, *, initial=True):
    strategy.register_graph(sessions, lane, initial)
    strategy.open_graph(sessions, perf_counter_ns(), 1)


def complete(strategy, turn, *, status="succeeded"):
    now = perf_counter_ns()
    turn.status = status
    return strategy.next_turn(turn, SimpleNamespace(status=status,
        request=SimpleNamespace(started_ns=now, response_completed_ns=now)))


def attempt(strategy, turn):
    return strategy.plan_attempt(turn, 1, session_ordinal=0)


async def test_without_snapshot_profiling_starts_immediately_without_warmup():
    strategy, _ = setup(snapshot=False, extra=10)
    session = chain("g", "root", [0], t_star=0)
    register(strategy, [session])
    strategy.seal_initial()
    assert strategy.profiling_started.is_set()
    assert strategy.profiling_started_ns == strategy._origin_ns
    assert strategy.deadline_ns == strategy.profiling_started_ns + 10**9
    assert strategy.warmup_completed is False
    await strategy.wait_turn(session.turns[0])
    assert attempt(strategy, session.turns[0]).phase == "profiling"


async def test_all_primers_finish_before_extra_requests_and_keep_original_output_limit():
    strategy, _ = setup(lanes=2, extra=1)
    first = chain("a", "root", [5 * MS, 25 * MS, 30 * MS], primer=True)
    second = chain("b", "root", [15 * MS, 25 * MS, 30 * MS], primer=True)
    register(strategy, [first], 0)
    register(strategy, [second], 1)
    strategy.seal_initial()
    a = await strategy.wait_turn(first.turns[0])
    b = await strategy.wait_turn(second.turns[0])
    assert b.target_ns - a.target_ns == 10 * MS
    assert attempt(strategy, first.turns[0]).phase == "warmup"
    assert attempt(strategy, first.turns[0]).output_tokens is None
    complete(strategy, first.turns[0])
    extra = asyncio.create_task(strategy.wait_turn(first.turns[1]))
    await asyncio.sleep(0)
    assert not extra.done() and strategy.deadline_ns is None
    complete(strategy, second.turns[0])
    await asyncio.wait_for(extra, 1)
    assert attempt(strategy, first.turns[1]).output_tokens == 1
    await strategy.wait_turn(second.turns[1])
    complete(strategy, first.turns[1])
    assert not strategy.profiling_started.is_set()
    assert strategy.warmup_in_flight == 1
    complete(strategy, second.turns[1])
    assert strategy.warmup_completed
    assert strategy.warmup_in_flight == 0
    assert strategy.warmup_primers_completed == 2
    assert strategy.warmup_additional_completed == 2


async def test_handoff_after_extra_requests_preserves_shared_timestamp_spacing():
    strategy, _ = setup(lanes=2, extra=1)
    # Both chains have a 20 ms next gap. Their pending starts relative to t*
    # differ by 50 ms, which the single global shift must preserve.
    first = chain("a", "root", [10 * MS, 30 * MS, 50 * MS], primer=True, root=1000 * MS)
    second = chain("b", "root", [10 * MS, 80 * MS, 100 * MS], primer=True, root=2000 * MS)
    register(strategy, [first], 0)
    register(strategy, [second], 1)
    strategy.seal_initial()
    for session in (first, second):
        await strategy.wait_turn(session.turns[0])
        complete(strategy, session.turns[0])
    for session in (first, second):
        await strategy.wait_turn(session.turns[1])
        complete(strategy, session.turns[1])
    a, b = await asyncio.gather(strategy.wait_turn(first.turns[2]), strategy.wait_turn(second.turns[2]))
    assert a.target_ns == strategy.profiling_started_ns
    assert b.target_ns - a.target_ns == 50 * MS
    assert attempt(strategy, second.turns[2]).phase == "profiling"
    assert attempt(strategy, second.turns[2]).output_tokens is None


async def test_same_lane_branches_cannot_overshoot_warmup_quota():
    strategy, _ = setup(extra=1)
    first = chain("g", "a", [20 * MS])
    second = chain("g", "b", [20 * MS])
    register(strategy, [first, second])
    strategy.seal_initial()
    tasks = [asyncio.create_task(strategy.wait_turn(session.turns[0])) for session in (first, second)]
    done, _ = await asyncio.wait(tasks, timeout=1, return_when=asyncio.FIRST_COMPLETED)
    assert len(done) == 1
    index = tasks.index(next(iter(done)))
    assert strategy.warmup_in_flight == 1
    complete(strategy, (first, second)[index].turns[0])
    await asyncio.wait_for(asyncio.gather(*tasks), 1)
    assert strategy.warmup_additional_completed == 1
    assert attempt(strategy, (first, second)[1 - index].turns[0]).phase == "profiling"


async def test_lane_quota_survives_graph_recycle_and_uses_new_source_origin():
    strategy, _ = setup(extra=2)
    first = chain("first", "root", [20 * MS])
    register(strategy, [first])
    strategy.seal_initial()
    await strategy.wait_turn(first.turns[0])
    complete(strategy, first.turns[0])
    assert not strategy.profiling_started.is_set()
    strategy.forget_graph("first")
    replacement = chain("replacement", "root", [0, 20 * MS], t_star=0, root=9000 * MS)
    register(strategy, [replacement], initial=False)
    await strategy.wait_turn(replacement.turns[0])
    complete(strategy, replacement.turns[0])
    eligible = await strategy.wait_turn(replacement.turns[1])
    assert eligible.target_ns == strategy.profiling_started_ns
    assert strategy.warmup_additional_completed == 2
    assert len(strategy._states) == 1


async def test_gated_handoff_retains_join_barrier_after_global_shift():
    from dataclasses import replace

    strategy, _ = setup()
    parent = chain("g", "parent", [10 * MS, 30 * MS], primer=True)
    child = chain("g", "child", [10 * MS, 70 * MS], primer=True, parent="parent")
    pending = parent.turns[1]
    pending.causal = replace(pending.causal, dependencies=pending.causal.dependencies + (
        Dependency(child.turns[1].causal.node_id, "completed", 0),))
    register(strategy, [parent, child])
    strategy.seal_initial()
    for session in (parent, child):
        await strategy.wait_turn(session.turns[0])
        complete(strategy, session.turns[0])
    waiting = asyncio.create_task(strategy.wait_turn(pending))
    eligible = await strategy.wait_turn(child.turns[1])
    assert eligible.target_ns == strategy.profiling_started_ns
    await asyncio.sleep(0)
    assert not waiting.done()
    complete(strategy, child.turns[1])
    joined = await asyncio.wait_for(waiting, 1)
    assert joined.target_ns >= strategy.graphs["g"].events[child.turns[1].causal.node_id, "completed"]


async def test_handoff_restores_spawned_future_child_while_retaining_its_other_gate():
    from dataclasses import replace

    strategy, _ = setup(extra=1)
    parent = chain("g", "parent", [0, 20 * MS, 40 * MS], primer=True, t_star=10 * MS)
    peer = chain("g", "peer", [25 * MS], t_star=10 * MS, parent="parent")
    child = chain("g", "child", [30 * MS], t_star=10 * MS, parent="parent")
    future = chain("g", "future", [50 * MS], t_star=10 * MS, parent="parent")
    for index, turn in enumerate(parent.turns):
        turn.metadata["source_node_id"] = f"source-parent-{index}"
    for session, spawn_index in ((child, 1), (future, 2)):
        session.turns[0].metadata.pop("snapshot_resume_offset_ns")
        session.turns[0].metadata["source_spawn_node_id"] = f"source-parent-{spawn_index}"
        session.turns[0].causal = replace(session.turns[0].causal, dependencies=(
            Dependency(parent.turns[spawn_index].causal.node_id, "completed", 10 * MS),
            Dependency(peer.turns[0].causal.node_id, "completed", 0),
        ))
    register(strategy, [parent, peer, child, future])
    strategy.seal_initial()
    for turn in parent.turns[:2]:
        await strategy.wait_turn(turn)
        complete(strategy, turn)

    origin = strategy.profiling_started_ns
    assert strategy._handoffs[child.turns[0].id] == origin + 5 * MS
    assert future.turns[0].id not in strategy._handoffs
    waiting = asyncio.create_task(strategy.wait_turn(child.turns[0]))
    peer_eligible = await strategy.wait_turn(peer.turns[0])
    assert peer_eligible.target_ns == origin
    await asyncio.sleep(0)
    assert not waiting.done()
    complete(strategy, peer.turns[0])
    child_eligible = await asyncio.wait_for(waiting, 1)
    peer_completed = strategy.graphs["g"].events[peer.turns[0].causal.node_id, "completed"]
    assert child_eligible.target_ns == max(origin + 5 * MS, peer_completed)


async def test_warmup_dependency_wait_switches_to_profiling_deadline():
    from dataclasses import replace

    strategy, _ = setup(extra=1, duration=.02)
    root = chain("g", "root", [20 * MS, 40 * MS])
    child = chain("g", "child", [60 * MS], parent="root")
    child.turns[0].metadata.pop("snapshot_resume_offset_ns")
    child.turns[0].causal = replace(child.turns[0].causal, dependencies=(
        Dependency(root.turns[1].causal.node_id, "completed", 0),))
    register(strategy, [root, child])
    strategy.seal_initial()
    blocked = asyncio.create_task(strategy.wait_turn(child.turns[0]))
    await strategy.wait_turn(root.turns[0])
    complete(strategy, root.turns[0])
    result = await asyncio.wait_for(blocked, .5)
    assert result.reason == "duration_elapsed"


async def test_zero_warmup_handoff_before_graph_open_shifts_future_source_floor():
    from dataclasses import replace

    strategy, _ = setup()
    root = chain("g", "root", [30 * MS])
    child = chain("g", "child", [50 * MS], parent="root")
    child.turns[0].metadata.pop("snapshot_resume_offset_ns")
    child.turns[0].causal = replace(child.turns[0].causal, dependencies=(
        Dependency(root.turns[0].causal.node_id, "completed", None),))
    sessions = [root, child]
    strategy.register_graph(sessions, 0, True)
    strategy.seal_initial()
    strategy.open_graph(sessions, perf_counter_ns(), 1)
    assert strategy.graphs["g"].origin_ns == strategy.profiling_started_ns - 30 * MS
    await strategy.wait_turn(root.turns[0])
    complete(strategy, root.turns[0])
    eligible = await strategy.wait_turn(child.turns[0])
    assert eligible.target_ns == strategy.profiling_started_ns + 20 * MS


@pytest.mark.parametrize("status", ["failed", "cancelled"])
async def test_unsuccessful_warmup_aborts_before_profiling(status):
    strategy, _ = setup()
    session = chain("g", "root", [10 * MS, 20 * MS], primer=True)
    register(strategy, [session])
    strategy.seal_initial()
    await strategy.wait_turn(session.turns[0])
    with pytest.raises(RuntimeError, match="AgentX warmup request"):
        complete(strategy, session.turns[0], status=status)
    assert not strategy.profiling_started.is_set()
    assert not strategy.warmup_completed


async def test_external_cancellation_keeps_its_reason_and_does_not_open_profiling():
    strategy, cancellation = setup()
    session = chain("g", "root", [10 * MS, 20 * MS], primer=True)
    register(strategy, [session])
    strategy.seal_initial()
    await strategy.wait_turn(session.turns[0])
    cancellation.cancel("user_cancelled")
    result = complete(strategy, session.turns[0], status="cancelled")
    assert not result.proceed and result.cancel_reason == "user_cancelled"
    assert not strategy.profiling_started.is_set()


async def test_warmup_send_without_a_completed_attempt_fails():
    strategy, _ = setup(extra=1)
    session = chain("g", "root", [20 * MS])
    register(strategy, [session])
    strategy.seal_initial()
    await strategy.wait_turn(session.turns[0])

    async def send():
        return None

    with pytest.raises(RuntimeError, match="warmup stopped"):
        await strategy.run_turn(session.turns[0], SimpleNamespace(send=send))
    assert not strategy.profiling_started.is_set()
