from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Protocol, TypeAlias

from perf_benchmark.application.components import ComponentGraph
from perf_benchmark.application.scheduling import (
    SchedulingWorkload,
    resolve_trial_input,
    workload_plugin_bindings,
)
from perf_benchmark.application.subscribers import build_event_publisher
from perf_benchmark.application.sweep import TrialPlan
from perf_benchmark.config import (
    EffectiveConfig,
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
)
from perf_benchmark.core.events import RunPhase, TrialCompleted, TrialFailed, TrialStarted
from perf_benchmark.core.memory import mb_to_bytes
from perf_benchmark.core.models import ExhaustionPolicy, FeedDiagnostics, FeedPlan, SelectionRef
from perf_benchmark.core.runtime import RequestResult, RequestSpec
from perf_benchmark.datasets.pipeline.diagnostics import process_rss_high_water_bytes
from perf_benchmark.datasets.pipeline.feed import SqliteWorkloadFeed
from perf_benchmark.engine.events import EventPublisher
from perf_benchmark.engine.load_engine import LoadEngine
from perf_benchmark.engine.runtime_state import TrialSummary as EngineTrialSummary
from perf_benchmark.engine.trial import FirstTurnState
from perf_benchmark.results.ingestion import (
    PersistedFactIngestion,
    ResultPersistenceError,
    SchedulingExecution,
)
from perf_benchmark.results.models import TrialSummary
from perf_benchmark.results.projection import TrialProjection
from perf_benchmark.results.quality import MetricCriterion
from perf_benchmark.results.reducer import OnlineMetricsReducer


class ProtocolClient(Protocol):
    async def execute(self, spec: RequestSpec, observer: object) -> RequestResult: ...


@dataclass(frozen=True, slots=True)
class FirstTurnPreparation:
    state: FirstTurnState
    workload: FixedActiveSessionsConfig
    rank_count: int
    finish: Callable[[], None]
    close: Callable[[], None]


@dataclass(frozen=True, slots=True)
class TrialPhaseExecution:
    plan: TrialPlan
    selection: SelectionRef
    first_turn: FirstTurnPreparation | None = None


@dataclass(frozen=True, slots=True)
class RequestWarmupIntent:
    workload: FixedConcurrencyConfig
    rank_count: int


@dataclass(frozen=True, slots=True)
class MeasuredIntent:
    workload: SchedulingWorkload
    rank_count: int


PhaseIntent: TypeAlias = RequestWarmupIntent | MeasuredIntent
_WARMUP_PHASES = {
    RequestWarmupIntent: ("warmup", SchedulingExecution.REQUEST_WARMUP),
    FirstTurnPreparation: (
        "first-turn session warmup",
        SchedulingExecution.FIRST_TURN_WARMUP,
    ),
}


@dataclass(frozen=True, slots=True)
class TrialApplicationResult:
    trial_id: str
    summary: TrialSummary
    workload: SchedulingWorkload | None = None


class TrialPhaseExecutor:
    def __init__(
        self,
        *,
        run_id: str,
        config: EffectiveConfig,
        ingestion: PersistedFactIngestion,
        client: ProtocolClient,
        component_graph: ComponentGraph,
    ) -> None:
        self.run_id, self.config, self.ingestion = run_id, config, ingestion
        self.projection, self.client = TrialProjection(ingestion.database), client
        self.component_graph = component_graph

    async def execute(self, execution: TrialPhaseExecution) -> TrialApplicationResult:
        run_id, plan, selection = self.run_id, execution.plan, execution.selection
        publisher: EventPublisher | None = None
        try:
            self.ingestion.begin_trial(
                plan.trial_id,
                run_id,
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
            reducer = OnlineMetricsReducer()
            publisher = build_event_publisher(
                reducer,
                self.ingestion,
                None if execution.first_turn is None else execution.first_turn.state,
                default_phase=(
                    RunPhase.WARMUP
                    if self.config.warmup is not None or execution.first_turn is not None
                    else RunPhase.STEADY
                ),
                plugins=self.component_graph.plugins("event-subscriber"),
            )
            await self.ingestion.start()
            await publisher.publish(run_id, plan.trial_id, TrialStarted(plan.workload.kind))
            if self.config.warmup is not None:
                await self._run_phase(execution, self._request_warmup_intent(plan), publisher)
            if execution.first_turn is not None:
                await self._run_phase(execution, execution.first_turn, publisher)
                execution.first_turn.finish()
            if self.config.warmup is not None or execution.first_turn is not None:
                await publisher.change_phase(run_id, plan.trial_id, RunPhase.STEADY)
            (
                engine_result,
                feed_diagnostics,
                target_active_sessions,
                duration_ns,
                started_cpu_ns,
            ) = await self._run_phase(
                execution,
                MeasuredIntent(plan.workload, plan.rank_count),
                publisher,
                None if execution.first_turn is None else execution.first_turn.state,
            )
            assert duration_ns is not None and started_cpu_ns is not None
            await self.ingestion.close()
            online_metrics = reducer.snapshot()
            admitted_rate = online_metrics["requests"]["admitted"] * 1e9 / duration_ns
            summary = self.projection.project(
                plan.trial_id,
                duration_ns=duration_ns,
                goodput_criteria=tuple(
                    MetricCriterion(item.metric, item.operator, item.threshold)
                    for item in self.config.quality.goodput
                ),
                sweep_guard_criteria=tuple(
                    MetricCriterion(item.metric, item.operator, item.threshold)
                    for item in self.config.quality.sweep_guard
                ),
                sweep_guard_logic=self.config.quality.sweep_guard_logic,
                capacity_criteria=tuple(
                    MetricCriterion(item.metric, item.operator, item.threshold)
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
                    "process_rss_high_water_bytes": process_rss_high_water_bytes(),
                    "dropped_best_effort_events": sum(
                        failure.count
                        for failure in publisher.subscriber_failures.values()
                    ),
                    "online_metrics": online_metrics,
                    "result_queue_high_water": self.ingestion.queue_high_water,
                },
            )
            await publisher.publish(
                run_id,
                plan.trial_id,
                TrialCompleted(summary.total, summary.succeeded, summary.failed),
            )
            return TrialApplicationResult(plan.trial_id, summary, plan.workload)
        except BaseException as error:
            try:
                await self.ingestion.close()
            except ResultPersistenceError as persistence_error:
                await fail_trial_execution(
                    self.ingestion, publisher, run_id, plan.trial_id, persistence_error
                )
                raise persistence_error from error
            await fail_trial_execution(self.ingestion, publisher, run_id, plan.trial_id, error)
            raise
        finally:
            if execution.first_turn is not None:
                execution.first_turn.close()

    def _request_warmup_intent(self, plan: TrialPlan) -> RequestWarmupIntent:
        warmup = self.config.warmup
        assert warmup is not None
        requested = warmup.requests
        if warmup.ratio is not None:
            requested = max(1, int(plan.rank_count * warmup.ratio))
        assert requested is not None
        return RequestWarmupIntent(
            FixedConcurrencyConfig(concurrency=warmup.concurrency),
            min(requested, plan.rank_count),
        )

    async def _run_phase(
        self,
        execution: TrialPhaseExecution,
        intent: PhaseIntent | FirstTurnPreparation,
        publisher: EventPublisher,
        first_turn_state: object | None = None,
    ) -> tuple[EngineTrialSummary, FeedDiagnostics, int, int | None, int | None]:
        plan = execution.plan
        if isinstance(intent, MeasuredIntent):
            graph = self.component_graph
            scheduling_execution = SchedulingExecution.MEASURED
            response_observers = graph.plugins("response-observer")
            cycle = (
                isinstance(intent.workload, FixedConcurrencyConfig)
                and intent.workload.on_exhaustion is ExhaustionPolicy.CYCLE
            )
        elif isinstance(intent, (RequestWarmupIntent, FirstTurnPreparation)):
            graph = ComponentGraph(workload_plugin_bindings(intent.workload))
            scheduling_execution = _WARMUP_PHASES[type(intent)][1]
            response_observers = ()
            cycle = False
        else:
            raise TypeError(f"unsupported phase intent: {type(intent).__name__}")
        feed = SqliteWorkloadFeed(
            execution.selection,
            FeedPlan(
                rank_start=plan.rank_start,
                rank_count=intent.rank_count,
                cycle=cycle,
                max_units=self.config.dataset.prefetch_units,
                max_bytes=mb_to_bytes(
                    self.config.dataset.prefetch_mb, "dataset.prefetch_mb"
                ),
            ),
        )
        try:
            trial = resolve_trial_input(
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
                execution=scheduling_execution,
                policy_manifest=trial.policy.manifest(),
            )
            engine = LoadEngine(
                self.client,
                publisher,
                response_observers=response_observers,
            )
            started_ns = time.monotonic_ns() if isinstance(intent, MeasuredIntent) else None
            started_cpu_ns = time.process_time_ns() if started_ns is not None else None
            summary = await engine.run_trial(trial)
            duration_ns = (
                max(1, time.monotonic_ns() - started_ns)
                if started_ns is not None
                else None
            )
            if not isinstance(intent, MeasuredIntent) and summary.failed:
                raise RuntimeError(
                    f"{_WARMUP_PHASES[type(intent)][0]} failed for "
                    f"{summary.failed} requests"
                )
            return (
                summary,
                feed.diagnostics,
                trial.limits.max_active_sessions,
                duration_ns,
                started_cpu_ns,
            )
        finally:
            await feed.close()


async def fail_trial_execution(
    ingestion: PersistedFactIngestion,
    publisher: EventPublisher | None,
    run_id: str,
    trial_id: str,
    error: BaseException,
) -> None:
    ingestion.fail_trial(trial_id, error)
    if publisher is not None:
        await publisher.publish(
            run_id, trial_id, TrialFailed(type(error).__name__, str(error)[:1024])
        )
