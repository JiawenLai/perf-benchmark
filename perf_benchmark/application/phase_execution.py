from __future__ import annotations

import asyncio
import sys
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from typing import Protocol

from perf_benchmark import config as benchmark_config, redaction
from perf_benchmark.application import (
    components,
    scheduling,
    subscribers,
    sweep,
)
from perf_benchmark.core import (
    events as core_events,
    memory,
    models as core_models,
    runtime as core_runtime,
)
from perf_benchmark.datasets.pipeline import (
    diagnostics as dataset_diagnostics,
    feed as workload_feed,
)
from perf_benchmark.engine import events as engine_events, load_engine, runtime_state
from perf_benchmark.results import (
    ingestion as fact_ingestion,
    models as result_models,
    projection,
    quality,
    reducer as metrics_reducer,
    session_warmup,
)


class ProtocolClient(Protocol):
    async def execute(
        self, spec: core_runtime.RequestSpec, observer: object
    ) -> core_runtime.RequestResult: ...


@dataclass(frozen=True, slots=True)
class PhaseIntent:
    execution: fact_ingestion.SchedulingExecution
    workload: scheduling.SchedulingWorkload
    rank_count: int

    def __post_init__(self) -> None:
        if not isinstance(
            self.execution, fact_ingestion.SchedulingExecution
        ) or not isinstance(self.workload, _PHASE_RULES[self.execution][0]):
            raise TypeError("invalid execution/workload phase intent")


_PHASE_RULES = {
    fact_ingestion.SchedulingExecution.MEASURED: (scheduling.SchedulingWorkload, None),
    fact_ingestion.SchedulingExecution.REQUEST_WARMUP: (
        benchmark_config.FixedConcurrencyConfig,
        "warmup",
    ),
    fact_ingestion.SchedulingExecution.FIRST_TURN_WARMUP: (
        benchmark_config.FixedActiveSessionsConfig,
        "first-turn session warmup",
    ),
}


@dataclass(frozen=True, slots=True)
class TrialApplicationResult:
    trial_id: str
    summary: result_models.TrialSummary
    workload: scheduling.SchedulingWorkload | None = None


class TrialPhaseExecutor:
    def __init__(
        self,
        *,
        run_id: str,
        config: benchmark_config.EffectiveConfig,
        ingestion: fact_ingestion.PersistedFactIngestion,
        client: ProtocolClient,
        component_graph: components.ComponentGraph,
        first_turn_state_factory: Callable[
            [object], session_warmup.FirstTurnStateStore
        ] = session_warmup.FirstTurnStateStore,
    ) -> None:
        (
            self.run_id,
            self.config,
            self.ingestion,
            self.projection,
            self.client,
            self.component_graph,
            self.first_turn_state_factory,
        ) = (
            run_id,
            config,
            ingestion,
            projection.TrialProjection(ingestion.database),
            client,
            component_graph,
            first_turn_state_factory,
        )

    async def execute(
        self, plan: sweep.TrialPlan, selection: core_models.SelectionRef
    ) -> TrialApplicationResult:
        publisher: engine_events.EventPublisher | None = None
        cleanup_failures: list[str] = []
        first_turn_state = (
            self.first_turn_state_factory(
                self.config.dataset.work_dir / f"first-turn-{uuid.uuid4().hex}.db"
            )
            if getattr(plan.workload, "warmup_first_turn", False)
            else None
        )
        execution_error, summary = None, None
        try:
            await _run_blocking(
                self.ingestion.begin_trial,
                plan.trial_id,
                self.run_id,
                workload_kind=plan.workload.kind,
                config=plan.workload.model_dump(mode="json"),
                selection={
                    "selection_id": selection.selection_id,
                    "selected_ids_hash": selection.manifest.selected_ids_hash,
                    "rank_start": plan.rank_start,
                    "rank_count": plan.rank_count,
                    "length_pair": plan.length_pair,
                },
            )
            reducer = metrics_reducer.OnlineMetricsReducer()
            publisher = subscribers.build_event_publisher(
                reducer,
                self.ingestion,
                first_turn_state,
                default_phase=(
                    core_events.RunPhase.WARMUP
                    if self.config.warmup is not None or first_turn_state is not None
                    else core_events.RunPhase.STEADY
                ),
                plugins=self.component_graph.plugins("event-subscriber"),
            )
            await self.ingestion.start()
            await publisher.publish(
                self.run_id, plan.trial_id, core_events.TrialStarted(plan.workload.kind)
            )
            intent = None
            if self.config.warmup is not None:
                intent = PhaseIntent(
                    fact_ingestion.SchedulingExecution.REQUEST_WARMUP,
                    benchmark_config.FixedConcurrencyConfig(
                        concurrency=self.config.warmup.concurrency
                    ),
                    min(
                        self.config.warmup.requests
                        if self.config.warmup.requests is not None
                        else max(
                            1, int(plan.rank_count * self.config.warmup.ratio)
                        ),
                        plan.rank_count,
                    ),
                )
            elif first_turn_state is not None:
                intent = PhaseIntent(
                    fact_ingestion.SchedulingExecution.FIRST_TURN_WARMUP,
                    benchmark_config.FixedActiveSessionsConfig(
                        active_sessions=getattr(
                            plan.workload,
                            "active_sessions",
                            getattr(plan.workload, "max_active_sessions", None),
                        ),
                        max_in_flight_requests=plan.workload.max_in_flight_requests,
                        think_time={"kind": "zero"},
                        context=benchmark_config.AppendActualOutputContextConfig(
                            max_mb=plan.workload.context.max_mb
                        ),
                        max_request_turns=1,
                    ),
                    plan.rank_count,
                )
            if intent is not None:
                await self._run_phase(
                    plan,
                    selection,
                    intent,
                    publisher,
                    cleanup_failures=cleanup_failures,
                )
                if first_turn_state is not None:
                    first_turn_state.finish()
                await publisher.change_phase(
                    self.run_id, plan.trial_id, core_events.RunPhase.STEADY
                )
            (
                engine_result,
                feed_diagnostics,
                target_active_sessions,
                duration_ns,
                started_cpu_ns,
            ) = await self._run_phase(
                plan,
                selection,
                PhaseIntent(
                    fact_ingestion.SchedulingExecution.MEASURED,
                    plan.workload,
                    plan.rank_count,
                ),
                publisher,
                first_turn_state,
                cleanup_failures,
            )
        except BaseException as error:
            execution_error = error
        close_error = await _capture(
            self.ingestion.close,
            diagnostics=cleanup_failures,
            stage="fact ingestion cleanup",
            primary=execution_error,
            ignored=(fact_ingestion.ResultPersistenceError, asyncio.CancelledError),
            secrets=self.ingestion.secret_values,
        )
        primary = (
            close_error
            if isinstance(close_error, fact_ingestion.ResultPersistenceError)
            else execution_error or close_error
            if isinstance(close_error, asyncio.CancelledError)
            else execution_error
        )
        if first_turn_state is not None:
            await _capture(
                first_turn_state.close,
                diagnostics=cleanup_failures,
                stage="first-turn state cleanup",
                primary=primary,
                secrets=self.ingestion.secret_values,
            )
        if primary is None:
            try:
                admitted_rate = (
                    online_metrics := reducer.snapshot()
                )["requests"]["admitted"] * 1e9 / duration_ns
                summary = await _run_blocking(
                    self.projection.project,
                    plan.trial_id,
                    duration_ns=duration_ns,
                    goodput_criteria=tuple(
                        quality.MetricCriterion(item.metric, item.operator, item.threshold)
                        for item in self.config.quality.goodput
                    ),
                    sweep_guard_criteria=tuple(
                        quality.MetricCriterion(item.metric, item.operator, item.threshold)
                        for item in self.config.quality.sweep_guard
                    ),
                    sweep_guard_logic=self.config.quality.sweep_guard_logic,
                    capacity_criteria=tuple(
                        quality.MetricCriterion(item.metric, item.operator, item.threshold)
                        for item in self.config.quality.capacity
                    ),
                    capacity_logic=self.config.quality.capacity_logic,
                    threshold_tolerance_pct=(
                        self.config.sweep.threshold_tolerance_pct
                        if self.config.sweep is not None
                        else 0
                    ),
                    diagnostics={
                        "max_in_flight": engine_result.max_in_flight,
                        "target_request_rate": getattr(plan.workload, "request_rate", None),
                        "actual_request_rate": admitted_rate,
                        "admitted_logical_request_rate": admitted_rate,
                        "attempt_send_rate": online_metrics["requests"]["attempts"]
                        * 1e9
                        / duration_ns,
                        "target_active_sessions": target_active_sessions,
                        "actual_active_sessions": online_metrics["actual_active_sessions"],
                        "unmet_permits": online_metrics["permits"]["unmet"],
                        "max_dispatch_lag_ms": engine_result.max_dispatch_lag_ns / 1e6,
                        "max_active_sessions": engine_result.max_active_sessions,
                        "max_attempt_tasks": engine_result.max_attempt_tasks,
                        "max_timer_references": engine_result.max_timer_references,
                        "max_session_references": engine_result.max_session_references,
                        "remaining_attempt_tasks": engine_result.remaining_attempt_tasks,
                        "remaining_timer_references": engine_result.remaining_timer_references,
                        "remaining_session_references": engine_result.remaining_session_references,
                        **asdict(feed_diagnostics),
                        "scheduler_wait_s": engine_result.scheduler_wait_ns / 1e9,
                        "max_event_loop_lag_ms": engine_result.max_event_loop_lag_ns / 1e6,
                        "process_cpu_s": (time.process_time_ns() - started_cpu_ns) / 1e9,
                        "process_rss_high_water_bytes": (
                            dataset_diagnostics.process_rss_high_water_bytes()
                        ),
                        "dropped_best_effort_events": sum(
                            failure.count
                            for failure in publisher.subscriber_failures.values()
                        ),
                        "online_metrics": online_metrics,
                        "result_queue_high_water": self.ingestion.queue_high_water,
                        **(
                            {"phase_cleanup_failures": tuple(cleanup_failures)}
                            if cleanup_failures
                            else {}
                        ),
                    },
                )
                await publisher.publish(
                    self.run_id,
                    plan.trial_id,
                    core_events.TrialCompleted(
                        summary.total, summary.succeeded, summary.failed
                    ),
                )
            except BaseException as error:
                primary = (
                    error
                    if summary is not None
                    or isinstance(error, asyncio.CancelledError)
                    or isinstance(error, fact_ingestion.ResultPersistenceError)
                    else fact_ingestion.ResultPersistenceError(str(error))
                )
        if primary is not None:
            if publisher is not None:
                await _capture(
                    lambda: publisher.publish(
                        self.run_id,
                        plan.trial_id,
                        core_events.TrialFailed(
                            type(primary).__name__,
                            redaction.redact_diagnostic(
                                str(primary), self.ingestion.secret_values
                            )[:1024],
                        ),
                    ),
                    diagnostics=cleanup_failures,
                    stage="failure event publication",
                    primary=primary,
                    secrets=self.ingestion.secret_values,
                )
            persistence_error = await _capture(
                lambda: asyncio.to_thread(
                    self.ingestion.fail_trial,
                    plan.trial_id,
                    primary,
                    diagnostics=(
                        {"phase_cleanup_failures": tuple(cleanup_failures)}
                        if cleanup_failures
                        else None
                    ),
                ),
                secrets=self.ingestion.secret_values,
            )
            if persistence_error is not None and not isinstance(
                primary, fact_ingestion.ResultPersistenceError
            ):
                raise fact_ingestion.ResultPersistenceError(
                    str(persistence_error)
                ) from persistence_error
            raise primary
        return TrialApplicationResult(plan.trial_id, summary, plan.workload)

    async def _run_phase(
        self,
        plan: sweep.TrialPlan,
        selection: core_models.SelectionRef,
        intent: PhaseIntent,
        publisher: engine_events.EventPublisher,
        first_turn_state: object | None = None,
        cleanup_failures: list[str] | None = None,
    ) -> tuple[
        runtime_state.TrialSummary,
        core_models.FeedDiagnostics,
        int,
        int | None,
        int | None,
    ]:
        measured = intent.execution is fact_ingestion.SchedulingExecution.MEASURED
        graph = (
            self.component_graph
            if measured
            else components.ComponentGraph(
                scheduling.workload_plugin_bindings(intent.workload)
            )
        )
        response_observers, cycle = (
            (
                graph.plugins("response-observer"),
                isinstance(intent.workload, benchmark_config.FixedConcurrencyConfig)
                and intent.workload.on_exhaustion is core_models.ExhaustionPolicy.CYCLE,
            )
            if measured
            else ((), False)
        )
        feed = workload_feed.SqliteWorkloadFeed(
            selection,
            core_models.FeedPlan(
                rank_start=plan.rank_start,
                rank_count=intent.rank_count,
                cycle=cycle,
                max_units=self.config.dataset.prefetch_units,
                max_bytes=memory.mb_to_bytes(
                    self.config.dataset.prefetch_mb, "dataset.prefetch_mb"
                ),
            ),
        )
        try:
            trial = scheduling.resolve_trial_input(
                self.run_id,
                plan.trial_id,
                feed,
                intent.workload,
                graph,
                first_turn_state,
            )
            await asyncio.to_thread(
                self.ingestion.record_trial_scheduling,
                self.run_id,
                plan.trial_id,
                execution=intent.execution,
                policy_manifest=trial.policy.manifest(),
            )
            started_ns, started_cpu_ns = (
                (time.monotonic_ns(), time.process_time_ns())
                if measured
                else (None, None)
            )
            summary = await load_engine.LoadEngine(
                self.client,
                publisher,
                response_observers=response_observers,
            ).run_trial(trial)
            if not measured and summary.failed:
                raise RuntimeError(
                    f"{_PHASE_RULES[intent.execution][1]} failed for {summary.failed} requests"
                )
            return (
                summary,
                feed.diagnostics,
                trial.limits.max_active_sessions,
                (
                    max(1, time.monotonic_ns() - started_ns)
                    if started_ns is not None
                    else None
                ),
                started_cpu_ns,
            )
        finally:
            await _capture(
                feed.close,
                diagnostics=cleanup_failures if cleanup_failures is not None else [],
                stage="workload feed cleanup",
                primary=sys.exception(),
                propagate_cancellation=True,
                secrets=self.ingestion.secret_values,
            )

async def _run_blocking(
    action: Callable[..., object], *args, **kwargs
) -> object:
    task = asyncio.create_task(asyncio.to_thread(action, *args, **kwargs))
    try:
        return await asyncio.shield(task)
    finally:
        await task


async def _capture(
    action: Callable[[], Awaitable[object] | None],
    *,
    diagnostics: list[str] | None = None,
    stage: str = "",
    primary: BaseException | None = None,
    ignored: tuple[type[BaseException], ...] = (),
    propagate_cancellation: bool = False,
    secrets: tuple[str, ...] = (),
) -> BaseException | None:
    try:
        if (result := action()) is not None:
            await result
    except BaseException as error:
        if (
            propagate_cancellation
            and primary is None
            and isinstance(error, asyncio.CancelledError)
        ):
            raise
        if diagnostics is not None and not isinstance(error, ignored):
            message = redaction.redact_diagnostic(
                f"{stage} failed: {type(error).__name__}: {error}", secrets
            )
            diagnostics.append(message)
            if primary is not None and (add_note := getattr(primary, "add_note", None)):
                add_note(message)
        return error
