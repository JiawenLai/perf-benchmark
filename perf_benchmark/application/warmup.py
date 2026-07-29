from __future__ import annotations

from perf_benchmark.application.components import ComponentGraph
from perf_benchmark.application.scheduling import resolve_trial_input, workload_plugin_bindings
from perf_benchmark.config import (
    AppendActualOutputContextConfig,
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
)
from perf_benchmark.core.events import RunPhase
from perf_benchmark.core.memory import mb_to_bytes
from perf_benchmark.core.models import FeedPlan
from perf_benchmark.datasets.pipeline.feed import SqliteWorkloadFeed
from perf_benchmark.engine.load_engine import LoadEngine
from perf_benchmark.results.ingestion import SchedulingExecution


def _warmup_engine(client, publisher, config) -> LoadEngine:
    return LoadEngine(client, publisher)


async def run_warmups(
    run_id, plan, selection, config, publisher, client, state, record_policy
) -> None:
    if config.warmup is not None:
        await run_warmup(
            run_id, plan, selection, config, publisher, client, record_policy
        )
    if state is not None:
        await run_session_first_turn_warmup(
            run_id, plan, selection, config, publisher, client, state, record_policy
        )
    await publisher.change_phase(run_id, plan.trial_id, RunPhase.STEADY)


async def run_warmup(
    run_id, plan, selection, config, publisher, client, record_policy
) -> None:
    warmup = config.warmup
    assert warmup is not None
    requested = warmup.requests
    if warmup.ratio is not None:
        requested = max(1, int(plan.rank_count * warmup.ratio))
    assert requested is not None
    feed = SqliteWorkloadFeed(
        selection,
        FeedPlan(
            rank_start=plan.rank_start,
            rank_count=min(requested, plan.rank_count),
            max_units=config.dataset.prefetch_units,
            max_bytes=mb_to_bytes(config.dataset.prefetch_mb, "dataset.prefetch_mb"),
        ),
    )
    engine = _warmup_engine(client, publisher, config)
    try:
        workload = FixedConcurrencyConfig(concurrency=warmup.concurrency)
        trial = resolve_trial_input(
            run_id,
            plan.trial_id,
            feed,
            workload,
            ComponentGraph(workload_plugin_bindings(workload)),
        )
        await record_policy(SchedulingExecution.REQUEST_WARMUP, trial.policy.manifest())
        result = await engine.run_trial(trial)
        if result.failed:
            raise RuntimeError(f"warmup failed for {result.failed} requests")
    finally:
        await feed.close()


async def run_session_first_turn_warmup(
    run_id, plan, selection, config, publisher, client, state, record_policy
) -> None:
    feed = SqliteWorkloadFeed(
        selection,
        FeedPlan(
            rank_start=plan.rank_start,
            rank_count=plan.rank_count,
            max_units=config.dataset.prefetch_units,
            max_bytes=mb_to_bytes(config.dataset.prefetch_mb, "dataset.prefetch_mb"),
        ),
    )
    workload = plan.workload
    active_sessions = getattr(
        workload, "active_sessions", getattr(workload, "max_active_sessions", None)
    )
    engine = _warmup_engine(client, publisher, config)
    try:
        warmup_workload = FixedActiveSessionsConfig(
            active_sessions=active_sessions,
            max_in_flight_requests=workload.max_in_flight_requests,
            think_time={"kind": "zero"},
            context=AppendActualOutputContextConfig(max_mb=workload.context.max_mb),
            max_request_turns=1,
        )
        trial = resolve_trial_input(
            run_id,
            plan.trial_id,
            feed,
            warmup_workload,
            ComponentGraph(workload_plugin_bindings(warmup_workload)),
        )
        await record_policy(SchedulingExecution.FIRST_TURN_WARMUP, trial.policy.manifest())
        result = await engine.run_trial(trial)
        if result.failed:
            raise RuntimeError(f"first-turn session warmup failed for {result.failed} requests")
        state.finish()
    except BaseException:
        state.close()
        raise
    finally:
        await feed.close()
