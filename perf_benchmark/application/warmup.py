from __future__ import annotations
from perf_benchmark.core.events import RunPhase
from perf_benchmark.datasets.cursor import WorkloadCursor
from perf_benchmark.engine.fixed_concurrency import FixedConcurrencyController
from perf_benchmark.engine.load_engine import LoadEngine
from perf_benchmark.engine.session import AppendActualOutputPolicy, FixedActiveSessionsController, ZeroThinkTime
from perf_benchmark.engine.session_warmup import FirstTurnStateStore

def _warmup_engine(client, publisher, config) -> LoadEngine:
    return LoadEngine(
        client, publisher,
        fetch_max_units=config.dataset.prefetch_units,
        fetch_max_bytes=config.dataset.prefetch_bytes,
    )

async def run_warmups(run_id, plan, selection, config, publisher, client, state) -> None:
    if config.warmup is not None:
        await run_warmup(run_id, plan, selection, config, publisher, client)
    if state is not None:
        await run_session_first_turn_warmup(
            run_id, plan, selection, config, publisher, client, state
        )
    await publisher.change_phase(run_id, plan.trial_id, RunPhase.STEADY)

async def run_warmup(run_id, plan, selection, config, publisher, client) -> None:
    warmup = config.warmup
    assert warmup is not None
    requested = warmup.requests
    if warmup.ratio is not None:
        requested = max(1, int(plan.rank_count * warmup.ratio))
    assert requested is not None
    cursor = WorkloadCursor(selection, rank_start=plan.rank_start,
                            rank_count=min(requested, plan.rank_count))
    engine = _warmup_engine(client, publisher, config)
    try:
        result = await engine.run(run_id=run_id, trial_id=plan.trial_id, cursor=cursor,
                                  controller=FixedConcurrencyController(warmup.concurrency))
        if result.failed:
            raise RuntimeError(f"warmup failed for {result.failed} requests")
    finally:
        cursor.close()

async def run_session_first_turn_warmup(run_id, plan, selection, config, publisher, client, state) -> None:
    cursor = WorkloadCursor(selection, rank_start=plan.rank_start, rank_count=plan.rank_count)
    workload = plan.workload
    active_sessions = getattr(workload, "active_sessions", getattr(workload, "max_active_sessions", None))
    engine = _warmup_engine(client, publisher, config)
    try:
        controller = FixedActiveSessionsController(
                active_sessions=active_sessions,
                max_in_flight=workload.max_in_flight_requests,
                think_time=ZeroThinkTime(),
                context=AppendActualOutputPolicy(),
                max_request_turns=1,
        )
        result = await engine.run(run_id=run_id, trial_id=plan.trial_id,
                                  cursor=cursor, controller=controller)
        if result.failed:
            raise RuntimeError(
                f"first-turn session warmup failed for {result.failed} requests"
            )
        state.finish()
    except BaseException:
        state.close()
        raise
    finally:
        cursor.close()
