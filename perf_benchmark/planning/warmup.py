from __future__ import annotations

import uuid

from perf_benchmark.core.events import RunPhase
from perf_benchmark.datasets.cursor import WorkloadCursor
from perf_benchmark.engine.events import EventPublisher
from perf_benchmark.engine.fixed_concurrency import FixedConcurrencyController
from perf_benchmark.engine.load_engine import LoadEngine
from perf_benchmark.engine.session import (
    AppendActualOutputPolicy,
    FixedActiveSessionsController,
    ZeroThinkTime,
)
from perf_benchmark.engine.session_warmup import FirstTurnStateStore


async def run_warmup(run_id, plan, selection, config, store, client) -> None:
    warmup = config.warmup
    assert warmup is not None
    requested = warmup.requests
    if warmup.ratio is not None:
        requested = max(1, int(plan.rank_count * warmup.ratio))
    assert requested is not None
    cursor = WorkloadCursor(
        selection,
        rank_start=plan.rank_start,
        rank_count=min(requested, plan.rank_count),
    )
    engine = LoadEngine(
        client,
        EventPublisher(store.handle_event, default_phase=RunPhase.WARMUP),
        fetch_max_units=config.dataset.prefetch_units,
        fetch_max_bytes=config.dataset.prefetch_bytes,
    )
    try:
        result = await engine.run(
            run_id=run_id,
            trial_id=plan.trial_id,
            cursor=cursor,
            controller=FixedConcurrencyController(warmup.concurrency),
        )
        if result.failed:
            raise RuntimeError(f"warmup failed for {result.failed} requests")
    finally:
        cursor.close()


async def run_session_first_turn_warmup(
    run_id, plan, selection, config, store, client
) -> FirstTurnStateStore:
    state = FirstTurnStateStore(
        config.dataset.work_dir / f"first-turn-{uuid.uuid4().hex}.db"
    )
    cursor = WorkloadCursor(
        selection,
        rank_start=plan.rank_start,
        rank_count=plan.rank_count,
    )

    async def capture(event) -> None:
        state.capture(event)
        await store.handle_event(event)

    workload = plan.workload
    active_sessions = getattr(workload, "active_sessions", None)
    if active_sessions is None:
        active_sessions = workload.max_active_sessions
    engine = LoadEngine(
        client,
        EventPublisher(capture, default_phase=RunPhase.WARMUP),
        fetch_max_units=config.dataset.prefetch_units,
        fetch_max_bytes=config.dataset.prefetch_bytes,
    )
    try:
        result = await engine.run(
            run_id=run_id,
            trial_id=plan.trial_id,
            cursor=cursor,
            controller=FixedActiveSessionsController(
                active_sessions=active_sessions,
                max_in_flight=workload.max_in_flight_requests,
                think_time=ZeroThinkTime(),
                context=AppendActualOutputPolicy(),
                max_request_turns=1,
            ),
        )
        if result.failed:
            raise RuntimeError(
                f"first-turn session warmup failed for {result.failed} requests"
            )
        state.finish()
        return state
    except BaseException:
        state.close()
        raise
    finally:
        cursor.close()
