from __future__ import annotations

import asyncio
import sys
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict, dataclass
from typing import Protocol

from perf_benchmark import config as benchmark_config, redaction
from perf_benchmark.application import (
    components,
    scheduling,
    subscribers,
)
from perf_benchmark.application.async_runtime import run_blocking
from perf_benchmark.application import trial_assembly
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
from perf_benchmark.protocols.server_diagnostics import (
    DiagnosticCapture,
    DiagnosticReport,
    ServerDiagnosticCollector,
    ServerDiagnosticFactory,
)
from perf_benchmark.results import (
    ingestion as fact_ingestion,
    models as result_models,
    projection,
    reducer as metrics_reducer,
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
    rank_start: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.execution, fact_ingestion.SchedulingExecution) or not isinstance(
            self.workload, _PHASE_RULES[self.execution][0]
        ):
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
        scheduling_resolutions: Mapping[str, scheduling.SchedulingResolution] | None = None,
        server_diagnostics: tuple[ServerDiagnosticFactory, ...] = (),
    ) -> None:
        (
            self.run_id,
            self.config,
            self.ingestion,
            self.projection,
            self.client,
            self.component_graph,
            self.scheduling_resolutions,
            self.server_diagnostic_factories,
        ) = (
            run_id,
            config,
            ingestion,
            projection.TrialProjection(ingestion.database),
            client,
            component_graph,
            dict(scheduling_resolutions or {}),
            tuple(server_diagnostics),
        )

    async def execute(
        self,
        plan: trial_assembly.ExecutableTrialPlan,
        selection: core_models.SelectionRef,
    ) -> TrialApplicationResult:
        publisher: engine_events.EventPublisher | None = None
        cleanup_failures: list[str] = []
        warmup_range = plan.allocation.warmup
        measured_range = plan.allocation.measured
        selection_fact = {
            "selection_id": selection.selection_id,
            "selected_ids_hash": selection.manifest.selected_ids_hash,
            "input_condition": plan.input_condition,
            "output_tokens": plan.output_tokens,
            "eligible_count": selection.manifest.selected_count,
            "required_units": warmup_range.count + measured_range.count,
            "allocation_hash": plan.allocation_hash,
            "warmup": {
                "rank_start": warmup_range.start,
                "count": warmup_range.count,
                "ids_hash": plan.allocation.warmup_ids_hash,
            },
            "measured": {
                "rank_start": measured_range.start,
                "count": measured_range.count,
                "ids_hash": plan.allocation.measured_ids_hash,
            },
        }
        execution_error, summary = None, None
        server_diagnostics: DiagnosticReport = {}
        server_diagnostic_plugins: tuple[ServerDiagnosticCollector, ...] = tuple(
            factory() for factory in self.server_diagnostic_factories
        )
        has_warmup = (
            plan.warmup.kind is not core_models.WarmupKind.DISABLED and warmup_range.count > 0
        )
        try:
            await run_blocking(
                self.ingestion.begin_trial,
                plan.trial_id,
                self.run_id,
                workload_kind=plan.workload.kind,
                config=plan.workload.model_dump(mode="json"),
                selection=selection_fact,
                projection_policy=_projection_policy(self.config),
            )
            reducer = metrics_reducer.OnlineMetricsReducer()
            publisher = subscribers.build_event_publisher(
                reducer,
                self.ingestion,
                default_phase=(
                    core_events.RunPhase.WARMUP if has_warmup else core_events.RunPhase.STEADY
                ),
            )
            await self.ingestion.start()
            await publisher.publish(
                self.run_id, plan.trial_id, core_events.TrialStarted(plan.workload.kind)
            )
            intent = None
            if plan.warmup.kind is not core_models.WarmupKind.DISABLED and warmup_range.count > 0:
                execution, warmup_workload = (
                    (
                        fact_ingestion.SchedulingExecution.FIRST_TURN_WARMUP,
                        benchmark_config.FixedActiveSessionsConfig(
                            active_sessions=plan.warmup.concurrency,
                            max_in_flight_requests=plan.warmup.concurrency,
                            think_time={"kind": "zero"},
                            context=benchmark_config.RecordedContextConfig(),
                            max_request_turns=1,
                        ),
                    )
                    if plan.warmup.kind is core_models.WarmupKind.FIRST_TURN
                    else (
                        fact_ingestion.SchedulingExecution.REQUEST_WARMUP,
                        benchmark_config.FixedConcurrencyConfig(
                            concurrency=plan.warmup.concurrency
                        ),
                    )
                )
                intent = PhaseIntent(
                    execution,
                    warmup_workload,
                    warmup_range.count,
                    warmup_range.start,
                )
            if intent is not None:
                await self._run_phase(
                    plan,
                    selection,
                    intent,
                    publisher,
                    cleanup_failures=cleanup_failures,
                )
                await publisher.change_phase(
                    self.run_id, plan.trial_id, core_events.RunPhase.STEADY
                )
            diagnostics_before = await _capture_server_diagnostics(
                server_diagnostic_plugins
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
                    measured_range.count,
                    measured_range.start,
                ),
                publisher,
                cleanup_failures,
            )
            diagnostics_after = await _capture_server_diagnostics(
                server_diagnostic_plugins
            )
            server_diagnostics = _diagnose_server_diagnostics(
                server_diagnostic_plugins,
                diagnostics_before,
                diagnostics_after,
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
        if primary is None:
            try:
                admitted_rate = (
                    (online_metrics := reducer.snapshot())["requests"]["admitted"]
                    * 1e9
                    / duration_ns
                )
                summary = await run_blocking(
                    self.projection.project,
                    projection.TrialProjectionRequest(
                        plan.trial_id,
                        duration_ns,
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
                                failure.count for failure in publisher.subscriber_failures.values()
                            ),
                            "online_metrics": online_metrics,
                            "server_diagnostics": server_diagnostics,
                            "result_queue_high_water": self.ingestion.queue_high_water,
                            **(
                                {"phase_cleanup_failures": tuple(cleanup_failures)}
                                if cleanup_failures
                                else {}
                            ),
                        },
                    ),
                )
                await publisher.publish(
                    self.run_id,
                    plan.trial_id,
                    core_events.TrialCompleted(summary.total, summary.succeeded, summary.failed),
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
                            redaction.redact_diagnostic(str(primary), self.ingestion.secret_values)[
                                :1024
                            ],
                        ),
                    ),
                    diagnostics=cleanup_failures,
                    stage="failure event publication",
                    primary=primary,
                    secrets=self.ingestion.secret_values,
                )
            if (
                persistence_error := await _capture(
                    lambda: run_blocking(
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
            ) is not None and not isinstance(primary, fact_ingestion.ResultPersistenceError):
                raise fact_ingestion.ResultPersistenceError(
                    str(persistence_error)
                ) from persistence_error
            raise primary
        return TrialApplicationResult(plan.trial_id, summary, plan.workload)

    async def _run_phase(
        self,
        plan: trial_assembly.ExecutableTrialPlan,
        selection: core_models.SelectionRef,
        intent: PhaseIntent,
        publisher: engine_events.EventPublisher,
        cleanup_failures: list[str] | None = None,
    ) -> tuple[
        runtime_state.TrialSummary,
        core_models.FeedDiagnostics,
        int,
        int | None,
        int | None,
    ]:
        measured = intent.execution is fact_ingestion.SchedulingExecution.MEASURED
        resolution = (
            self.scheduling_resolutions.get(plan.trial_id) if measured else None
        ) or scheduling.resolve_scheduling_resolution(intent.workload)
        graph = resolution.apply_to(self.component_graph)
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
                rank_start=intent.rank_start,
                rank_count=intent.rank_count,
                cycle=cycle,
                max_units=self.config.dataset.prefetch_units,
                max_bytes=memory.mb_to_bytes(
                    self.config.dataset.prefetch_mb, "dataset.prefetch_mb"
                ),
                max_output_tokens_override=plan.output_tokens,
            ),
        )
        try:
            trial = scheduling.resolve_trial_input(
                self.run_id,
                plan.trial_id,
                feed,
                intent.workload,
                graph,
                resolution,
            )
            await run_blocking(
                self.ingestion.record_trial_scheduling,
                self.run_id,
                plan.trial_id,
                execution=intent.execution,
                policy_manifest=trial.policy.manifest(),
            )
            started_ns, started_cpu_ns = (
                (time.monotonic_ns(), time.process_time_ns()) if measured else (None, None)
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
                (max(1, time.monotonic_ns() - started_ns) if started_ns is not None else None),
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


def _projection_policy(config: benchmark_config.EffectiveConfig) -> dict[str, object]:
    tolerance = (
        config.trials.threshold_tolerance_pct
        if isinstance(config.trials, benchmark_config.SweepTrialPlannerPluginConfig)
        else 0
    )

    def criteria(values):
        return [
            {"metric": item.metric, "operator": item.operator, "threshold": item.threshold}
            for item in values
        ]

    return {
        "goodput": criteria(config.quality.goodput),
        "sweep_guard": criteria(config.quality.sweep_guard),
        "sweep_guard_logic": config.quality.sweep_guard_logic.value,
        "capacity": criteria(config.quality.capacity),
        "capacity_logic": config.quality.capacity_logic.value,
        "threshold_tolerance_pct": tolerance,
    }


async def _capture_server_diagnostics(
    plugins: tuple[ServerDiagnosticCollector, ...],
) -> tuple[DiagnosticCapture | None, ...]:
    return tuple([await plugin.capture() for plugin in plugins])


def _diagnose_server_diagnostics(
    plugins: tuple[ServerDiagnosticCollector, ...],
    before: tuple[DiagnosticCapture | None, ...],
    after: tuple[DiagnosticCapture | None, ...],
) -> DiagnosticReport:
    return {
        plugin.binding_id: {"plugin": plugin.name, **plugin.delta(left, right)}
        for plugin, left, right in zip(plugins, before, after)
    }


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
        if propagate_cancellation and primary is None and isinstance(error, asyncio.CancelledError):
            raise
        if diagnostics is not None and not isinstance(error, ignored):
            message = redaction.redact_diagnostic(
                f"{stage} failed: {type(error).__name__}: {error}", secrets
            )
            diagnostics.append(message)
            if primary is not None and (add_note := getattr(primary, "add_note", None)):
                add_note(message)
        return error
