from __future__ import annotations

import asyncio
import json
import logging
import sys
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict, dataclass, replace
from typing import NamedTuple, Protocol

from perf_benchmark.application.composition import scheduling_plan as scheduling
from perf_benchmark.application.composition.assembly import PluginGraph
from perf_benchmark.application.run.async_runtime import run_blocking
from perf_benchmark.application.observability import client_health, process_metrics
from perf_benchmark.application.preparation import supply_calibration, workload_feed
from perf_benchmark.application.preparation import trial_assembly
from perf_benchmark.scheduling import specs as scheduling_config
from perf_benchmark.core.diagnostics import redacted_error
from perf_benchmark.core import (
    events as core_events,
    memory,
    models as core_models,
    runtime as core_runtime,
)
from perf_benchmark.engine.kernel import load_engine, runtime_state
from perf_benchmark.engine.support import events as engine_events
from perf_benchmark.engine.support.observers import configured_response_observer_bindings
from perf_benchmark.application.observability.telemetry import OnlineObservationTracker, TelemetryCollector
from perf_benchmark.application.observability.unofficial_live_series import UnofficialLiveSeries
from perf_benchmark.application.preparation.workload_preparer import FrozenEffectiveConfig
from perf_benchmark.results import (
    facts as result_facts,
    ingestion as fact_ingestion,
    models as result_models,
    occupancy,
    reducer as metrics_reducer,
)
from perf_benchmark.plugins.host.contracts import FrozenWorkloadCompilation

_LOG = logging.getLogger(__name__)


class ProtocolClient(Protocol):
    async def execute(
        self, spec: core_runtime.RequestSpec, observer: object
    ) -> core_runtime.RequestResult: ...


@dataclass(frozen=True, slots=True)
class PhaseIntent:
    execution: result_facts.SchedulingExecution
    workload: scheduling.SchedulingWorkload
    rank_count: int
    rank_start: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.execution, result_facts.SchedulingExecution) or not isinstance(
            self.workload, _PHASE_RULES[self.execution][0]
        ):
            raise TypeError("invalid execution/workload phase intent")


_PHASE_RULES = {
    result_facts.SchedulingExecution.MEASURED: (scheduling.SchedulingWorkload, None),
    result_facts.SchedulingExecution.REQUEST_WARMUP: (
        scheduling_config.FixedConcurrencyConfig,
        "warmup",
    ),
    result_facts.SchedulingExecution.FIRST_TURN_WARMUP: (
        scheduling_config.FixedActiveSessionsConfig,
        "first-turn session warmup",
    ),
}


TrialApplicationResult = NamedTuple(
    "TrialApplicationResult",
    [
        ("trial_id", str),
        ("summary", result_models.TrialReportSummary),
        ("workload", scheduling.SchedulingWorkload | None),
    ],
)
TrialApplicationResult.__new__.__defaults__ = (None,)


class TrialPhaseExecutor:
    def __init__(
        self,
        *,
        run_id: str,
        config: FrozenEffectiveConfig,
        ingestion: fact_ingestion.PersistedFactIngestion,
        client: ProtocolClient,
        plugin_graph: PluginGraph,
        workload_compilation: FrozenWorkloadCompilation,
        host_telemetry: TelemetryCollector | None = None,
        scheduling_resolutions: Mapping[str, scheduling.SchedulingResolution] | None = None,
        server_diagnostics: tuple[object, ...] = (),
        exposition=None,
    ) -> None:
        (
            self.run_id,
            self.config,
            self.ingestion,
            self.client,
            self.plugin_graph,
            self.workload_compilation,
            self.host_telemetry,
            self.scheduling_resolutions,
            self.server_diagnostics,
            self.exposition,
        ) = (
            run_id,
            config,
            ingestion,
            client,
            plugin_graph,
            workload_compilation,
            host_telemetry,
            dict(scheduling_resolutions or {}),
            tuple(server_diagnostics),
            exposition,
        )

    async def execute(
        self,
        plan: trial_assembly.ExecutableTrialPlan,
        selection: core_models.SelectionRef,
    ) -> TrialApplicationResult:
        _LOG.info(
            "trial_phase_execution_begin run_id=%s trial_id=%s warmup_count=%d measured_count=%d",
            self.run_id,
            plan.trial_id,
            plan.allocation.warmup.count,
            plan.allocation.measured.count,
        )
        publisher: engine_events.EventPublisher | None = None
        cleanup_failures: list[str] = []
        warmup_range = plan.allocation.warmup
        measured_range = plan.allocation.measured
        trial_facts = result_facts.TrialFacts(
            selection_id=selection.selection_id,
            prepared_dataset_identity=selection.snapshot_id,
            prepared_workload_identity=selection.prepared_workload.artifact_identity,
            selected_ids_hash=selection.manifest.selected_ids_hash,
            selection_policy_identity=selection.manifest.policy_identity,
            selection_diagnostics=selection.manifest.policy_diagnostics,
            input_condition=plan.input_condition,
            output_tokens=plan.output_tokens,
            eligible_count=selection.manifest.selected_count,
            required_units=warmup_range.count + measured_range.count,
            allocation=result_facts.TrialAllocationFacts(
                allocation_hash=plan.allocation_hash,
                warmup_rank_start=warmup_range.start,
                warmup_rank_count=warmup_range.count,
                warmup_ids_hash=plan.allocation.warmup_ids_hash,
                measured_rank_start=measured_range.start,
                measured_rank_count=measured_range.count,
                measured_ids_hash=plan.allocation.measured_ids_hash,
            ),
            workload_view=selection.prepared_workload.workload_view.value,
            context_mode=selection.prepared_workload.context_mode.value,
            turn_shape=selection.prepared_workload.context_mode.turn_shape,
            selection_policy=json.loads(selection.manifest.config_json),
            selection_demand={
                "required_count": selection.manifest.required_count,
                "warmup_count": selection.manifest.warmup_count,
                "measured_count": selection.manifest.measured_count,
            },
            candidate_token_index_identity=selection.manifest.candidate_token_index_identity,
            population={
                **dict(selection.manifest.population_counts),
                "trial_session_supply": (
                    measured_range.count
                    if selection.prepared_workload.workload_view is core_models.WorkloadView.SESSION
                    else 0
                ),
            },
        )
        execution_error = None
        server_diagnostics: dict[str, object] = {}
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
                trial_facts=trial_facts,
                projection_policy=_projection_policy(self.config, self.workload_compilation, plan),
            )
            _LOG.debug(
                "trial_fact_ingestion_started run_id=%s trial_id=%s workload=%s",
                self.run_id,
                plan.trial_id,
                plan.workload.kind,
            )
            reducer = metrics_reducer.OnlineMetricsReducer()
            max_in_flight = next(
                (
                    int(value)
                    for value in (
                        getattr(plan.workload, "max_in_flight_requests", None),
                        getattr(plan.workload, "concurrency", None),
                        getattr(plan.workload, "max_active_sessions", None),
                    )
                    if value not in (None, "unlimited")
                ),
                None,
            )
            observation = OnlineObservationTracker(
                run_id=self.run_id,
                trial_id=plan.trial_id,
                health_config=self.config.quality.client_health,
                max_in_flight=max_in_flight,
                collector=self.host_telemetry,
                ingestion=self.ingestion,
                initial_phase="warmup" if has_warmup else "measured",
                exposition=self.exposition,
            )
            unofficial_series = UnofficialLiveSeries()
            unofficial_series.activate()
            publisher = engine_events.EventPublisher(
                reducer.feed,
                critical_sinks=(self.ingestion.ingest,),
                best_effort=(observation.subscriber(), unofficial_series.subscriber()),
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
                        result_facts.SchedulingExecution.FIRST_TURN_WARMUP,
                        scheduling_config.FixedActiveSessionsConfig(
                            active_sessions=plan.warmup.concurrency,
                            max_in_flight_requests=plan.warmup.concurrency,
                            think_time={"kind": "zero"},
                            context=scheduling_config.RecordedContextConfig(),
                            max_request_turns=1,
                        ),
                    )
                    if plan.warmup.kind is core_models.WarmupKind.FIRST_TURN
                    else (
                        result_facts.SchedulingExecution.REQUEST_WARMUP,
                        scheduling_config.FixedConcurrencyConfig(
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
                _LOG.info(
                    "trial_warmup_phase_begin run_id=%s trial_id=%s execution=%s count=%d",
                    self.run_id,
                    plan.trial_id,
                    intent.execution.value,
                    intent.rank_count,
                )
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
                _LOG.info(
                    "trial_warmup_phase_complete run_id=%s trial_id=%s",
                    self.run_id,
                    plan.trial_id,
                )
            diagnostics_before = await _capture_server_diagnostics(self.server_diagnostics)
            _reset_connector_diagnostics(self.client)
            resource_observer = client_health.MeasuredResourceObserver()
            await resource_observer.start()
            observation.bind(resource_observer=resource_observer, client=self.client)
            telemetry = self.host_telemetry
            telemetry_window = None
            if telemetry is not None:
                telemetry_window = await telemetry.start(
                    run_id=self.run_id,
                    trial_id=plan.trial_id,
                )
            try:
                (
                    engine_result,
                    feed_diagnostics,
                    target_active_sessions,
                    measured_bounds,
                    started_cpu_ns,
                ) = await self._run_phase(
                    plan,
                    selection,
                    PhaseIntent(
                        result_facts.SchedulingExecution.MEASURED,
                        plan.workload,
                        measured_range.count,
                        measured_range.start,
                    ),
                    publisher,
                    cleanup_failures,
                    observation=observation,
                )
                _LOG.info(
                    "trial_measured_phase_complete run_id=%s trial_id=%s "
                    "measured_start_ns=%s measured_end_ns=%s",
                    self.run_id,
                    plan.trial_id,
                    measured_bounds[0],
                    measured_bounds[1],
                )
            finally:
                unofficial_series.discard()
                await observation.stop()
                process_resources = await resource_observer.stop()
                telemetry_error = None
                try:
                    telemetry_stats = None if telemetry is None else await telemetry.stop()
                except Exception as error:
                    telemetry_stats = None
                    telemetry_error = type(error).__name__
                if telemetry_window is not None:
                    telemetry_window = replace(telemetry_window, end_ns=time.time_ns())
            measured_start_ns, measured_end_ns = measured_bounds
            duration_ns = measured_end_ns - measured_start_ns
            await run_blocking(
                self.ingestion.record_measured_bounds,
                plan.trial_id,
                measured_start_ns,
                measured_end_ns,
            )
            diagnostics_after = await _capture_server_diagnostics(self.server_diagnostics)
            server_diagnostics = _diagnose_server_diagnostics(
                self.server_diagnostics, diagnostics_before, diagnostics_after
            )
            host_telemetry = (
                {"status": "disabled"}
                if telemetry is None
                else {
                    "status": "available",
                    "window": None
                    if telemetry_window is None
                    else {
                        "run_id": telemetry_window.run_id,
                        "trial_id": telemetry_window.trial_id,
                        "start_ns": telemetry_window.start_ns,
                        "end_ns": telemetry_window.end_ns,
                    },
                    "provenance": dict(telemetry.provenance),
                    "stats": None if telemetry_stats is None else asdict(telemetry_stats),
                    **({"failure": telemetry_error} if telemetry_error else {}),
                }
            )
            connector_after = _connector_diagnostics(self.client)
        except BaseException as error:
            execution_error = error
            _LOG.error(
                "trial_phase_execution_failed run_id=%s trial_id=%s error_type=%s",
                self.run_id,
                plan.trial_id,
                type(error).__name__,
                exc_info=True,
            )
        close_error = await _capture(
            self.ingestion.close,
            diagnostics=cleanup_failures,
            stage="fact ingestion cleanup",
            primary=execution_error,
            ignored=(fact_ingestion.ResultPersistenceError, asyncio.CancelledError),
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
                process_cpu_s = (time.process_time_ns() - started_cpu_ns) / 1e9
                cpu_capacity, memory_limit_bytes = await run_blocking(
                    client_health.cgroup_resource_limits
                )
                rss_bytes = process_metrics.process_rss_high_water_bytes()
                health = client_health.evaluate(
                    self.config.quality.client_health,
                    process_cpu_utilization=process_cpu_s
                    / max(duration_ns / 1e9 * cpu_capacity, 1e-9),
                    rss_utilization=(
                        rss_bytes / memory_limit_bytes if memory_limit_bytes is not None else None
                    ),
                )
                diagnostics = {
                    "max_in_flight": engine_result.max_in_flight,
                    "target_request_rate": getattr(plan.workload, "request_rate", None),
                    "actual_request_rate": admitted_rate,
                    "admitted_logical_request_rate": admitted_rate,
                    "attempt_send_rate": online_metrics["requests"]["attempts"] * 1e9 / duration_ns,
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
                    "process_cpu_s": process_cpu_s,
                    "process_cpu_utilization": health["observed"]["process_cpu_utilization"],
                    "process_rss_high_water_bytes": rss_bytes,
                    "memory_limit_bytes": memory_limit_bytes,
                    "dropped_best_effort_events": sum(
                        failure.count for failure in publisher.subscriber_failures.values()
                    ),
                    "online_metrics": online_metrics,
                    "max_duration_reached": bool(
                        plan.workload.duration_s is not None
                        and online_metrics["requests"]["expired"] > 0
                    ),
                    "server_diagnostics": server_diagnostics,
                    "host_telemetry": host_telemetry,
                    "result_queue_high_water": self.ingestion.queue_high_water,
                    "result_queue_capacity": self.config.results.queue_size,
                    "client_health": health,
                    "process_resources": process_resources,
                    "connector_pool": connector_after,
                    **(
                        {"phase_cleanup_failures": tuple(cleanup_failures)}
                        if cleanup_failures
                        else {}
                    ),
                }
                if selection.prepared_workload.workload_view is core_models.WorkloadView.SESSION:
                    session_runtime_facts = result_facts.SessionRuntimeFacts(
                        trial_session_supply=measured_range.count,
                        active_session_capacity=target_active_sessions,
                        supply_exhausted=engine_result.session_supply_exhausted,
                        capacity_shortfall=engine_result.session_capacity_shortfall,
                    )
                    if engine_result.session_supply_exhausted:
                        await run_blocking(
                            self.ingestion.record_session_supply_exhaustion,
                            plan.trial_id,
                            facts=session_runtime_facts,
                            offset_ns=measured_end_ns,
                        )
                    await run_blocking(
                        self.ingestion.record_session_runtime,
                        plan.trial_id,
                        facts=session_runtime_facts,
                    )
                await run_blocking(
                    self.ingestion.complete_trial,
                    plan.trial_id,
                    diagnostics=diagnostics,
                )
                requests = online_metrics["requests"]
                await publisher.publish(
                    self.run_id,
                    plan.trial_id,
                    core_events.TrialCompleted(
                        requests["total"],
                        requests["succeeded"],
                        requests["failed"],
                    ),
                )
            except BaseException as error:
                primary = (
                    error
                    if isinstance(error, asyncio.CancelledError)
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
                            str(primary)[:1024],
                        ),
                    ),
                    diagnostics=cleanup_failures,
                    stage="failure event publication",
                    primary=primary,
                )
            if (
                persistence_error := await _capture(
                    lambda: run_blocking(
                        self.ingestion.fail_trial,
                        plan.trial_id,
                        primary,
                        diagnostics=(
                            {
                                **(
                                    {"phase_cleanup_failures": tuple(cleanup_failures)}
                                    if cleanup_failures
                                    else {}
                                ),
                                **(
                                    {"data_supply_calibration": asdict(primary.calibration)}
                                    if getattr(primary, "calibration", None) is not None
                                    else {}
                                ),
                            }
                            or None
                        ),
                    ),
                )
            ) is not None and not isinstance(primary, fact_ingestion.ResultPersistenceError):
                raise fact_ingestion.ResultPersistenceError(
                    str(persistence_error)
                ) from persistence_error
            raise primary
        _LOG.info(
            "trial_phase_execution_complete run_id=%s trial_id=%s",
            self.run_id,
            plan.trial_id,
        )
        return TrialApplicationResult(plan.trial_id, None, plan.workload)

    async def _run_phase(
        self,
        plan: trial_assembly.ExecutableTrialPlan,
        selection: core_models.SelectionRef,
        intent: PhaseIntent,
        publisher: engine_events.EventPublisher,
        cleanup_failures: list[str] | None = None,
        observation: OnlineObservationTracker | None = None,
    ) -> tuple[
        runtime_state.TrialExecutionSummary,
        core_models.FeedDiagnostics,
        int,
        tuple[int, int] | None,
        int | None,
    ]:
        measured = intent.execution is result_facts.SchedulingExecution.MEASURED
        _LOG.debug(
            "phase_begin run_id=%s trial_id=%s phase=%s measured=%s rank_start=%d rank_count=%d",
            self.run_id,
            plan.trial_id,
            intent.execution.value,
            measured,
            intent.rank_start,
            intent.rank_count,
        )
        capacity = (
            getattr(plan.workload, "concurrency", None)
            or getattr(plan.workload, "max_in_flight_requests", None)
            or getattr(plan.workload, "max_active_sessions", None)
        )
        resolution = (
            self.scheduling_resolutions.get(plan.trial_id)
            or self.scheduling_resolutions.get(f"capacity:{capacity}")
            or self.scheduling_resolutions.get("adaptive-template")
        )
        if resolution is None:
            raise RuntimeError(f"missing frozen SchedulingResolution for Trial {plan.trial_id!r}")
        compilation = self.workload_compilation
        trial_config = compilation.trials
        allocation_cycle = trial_config.allocation.on_exhaustion == "cycle"
        response_observers = (
            configured_response_observer_bindings(self.config.target) if measured else ()
        )
        cycle = allocation_cycle or (
            measured
            and isinstance(
                intent.workload,
                (
                    scheduling_config.FixedConcurrencyConfig,
                    scheduling_config.FixedActiveSessionsConfig,
                    scheduling_config.SessionRequestRateConfig,
                ),
            )
            and intent.workload.on_exhaustion is core_models.ExhaustionPolicy.CYCLE
        )
        feed_plan = core_models.FeedPlan(
            rank_start=intent.rank_start,
            rank_count=intent.rank_count,
            cycle=cycle,
            cycle_limit=intent.rank_count if allocation_cycle else None,
            max_units=self.config.dataset.prefetch_units,
            max_bytes=memory.mb_to_bytes(self.config.dataset.prefetch_mb, "dataset.prefetch_mb"),
            max_output_tokens_override=plan.output_tokens,
        )
        calibration = (
            await supply_calibration.calibrate_supply(selection, feed_plan, intent.workload)
            if measured
            else None
        )
        feed = workload_feed.ParquetWorkloadFeed(selection.prepared_workload, feed_plan)
        try:
            await feed.prime()
            if measured:
                feed.enforce_no_starvation()
                if observation is not None:
                    observation.bind(feed=feed)
                    await observation.start()
            trial = scheduling.resolve_trial_input(
                self.run_id,
                plan.trial_id,
                feed,
                resolution,
                global_seed=self.config.seed,
                trial_identity=_scheduling_trial_identity(plan),
            )
            policy_manifest = trial.policy.manifest()
            policy_manifest = {
                **policy_manifest,
                "cancellation_policy": (
                    None
                    if resolution.cancellation is None
                    else resolution.cancellation.model_dump(mode="json")
                ),
                "retry_policy": (
                    None if resolution.retry is None else resolution.retry.model_dump(mode="json")
                ),
                "prepared_workload": {
                    "context_mode": selection.prepared_workload.context_mode.value,
                    "turn_shape": selection.prepared_workload.context_mode.turn_shape,
                    "workload_view": selection.prepared_workload.workload_view.value,
                    "sequence_ids_hash": selection.prepared_workload.sequence_ids_hash,
                },
            }
            if allocation_cycle:
                policy_manifest = {
                    **policy_manifest,
                    "allocation_pool": {
                        "on_exhaustion": "cycle",
                        "pool_size": selection.manifest.selected_count,
                        "requested_units": intent.rank_count,
                    },
                }
            if calibration is not None:
                policy_manifest = {
                    **policy_manifest,
                    "data_supply_calibration": asdict(calibration),
                }
            await run_blocking(
                self.ingestion.record_trial_scheduling,
                plan.trial_id,
                scheduling_facts=result_facts.SchedulingFacts(
                    execution=intent.execution,
                    contract_version=str(policy_manifest["scheduling_contract_version"]),
                    policy=policy_manifest,
                    policy_hash=policy_manifest.get("scheduling_policy_hash"),
                ),
            )
            started_ns, started_cpu_ns = (
                (publisher.monotonic_ns() - publisher.origin_ns, time.process_time_ns())
                if measured
                else (None, None)
            )
            summary = await load_engine.LoadEngine(
                self.client,
                publisher,
                response_observers=response_observers,
            ).run_trial(trial)
            if not measured and summary.failed > summary.cancelled:
                raise RuntimeError(
                    f"{_PHASE_RULES[intent.execution][1]} failed for "
                    f"{summary.failed - summary.cancelled} requests"
                )
            configured_end = (
                started_ns + int(intent.workload.duration_s * 1e9)
                if started_ns is not None
                and getattr(intent.workload, "duration_s", None) is not None
                else None
            )
            ended_ns = (
                configured_end
                if configured_end is not None
                else publisher.monotonic_ns() - publisher.origin_ns
            )
            diagnostics = feed.diagnostics
            if calibration is not None:
                diagnostics = replace(
                    diagnostics,
                    calibration_duration_s=calibration.duration_s,
                    calibration_rows_per_s=calibration.rows_per_s,
                    calibration_bytes_per_s=calibration.bytes_per_s,
                    calibration_row_headroom=calibration.row_headroom,
                    calibration_byte_headroom=calibration.byte_headroom,
                    calibration_passed=calibration.passed,
                )
            return (
                summary,
                diagnostics,
                trial.limits.max_active_sessions,
                ((started_ns, max(started_ns + 1, ended_ns)) if started_ns is not None else None),
                started_cpu_ns,
            )
        finally:
            await _capture(
                feed.close,
                diagnostics=cleanup_failures if cleanup_failures is not None else [],
                stage="workload feed cleanup",
                primary=sys.exception(),
                propagate_cancellation=True,
            )


def _scheduling_trial_identity(plan: trial_assembly.ExecutableTrialPlan) -> str:
    point = plan.point_id
    if point is not None and "-point-" in point:
        point = f"point-{point.rsplit('-point-', 1)[1]}"
    return json.dumps(
        {
            "point": point,
            "repetition": plan.repetition_index,
            "workload": plan.workload.model_dump(mode="json"),
            "input_condition": plan.input_condition,
            "output_tokens": plan.output_tokens,
        },
        sort_keys=True,
        separators=(",", ":"),
    )


def _projection_policy(
    config: FrozenEffectiveConfig,
    workload_compilation: FrozenWorkloadCompilation,
    plan: trial_assembly.ExecutableTrialPlan | None = None,
) -> dict[str, object]:
    def criteria(values):
        result = []
        for item in values:
            if hasattr(item, "statistic"):
                result.append(item.model_dump(mode="json"))
            else:
                result.append(
                    {
                        "metric": item.metric,
                        "operator": item.operator,
                        "threshold": item.threshold,
                    }
                )
        return result

    trials = workload_compilation.trials
    steady = config.quality.steady.model_dump(mode="json")
    if plan is not None:
        signal, _target, _table = occupancy.resolve_binding(
            plan.workload.kind, plan.workload.model_dump(mode="json")
        )
        steady = {**steady, "signal": signal}
    policy = {
        "goodput": criteria(config.quality.goodput),
        "steady": steady,
        "client_health": config.quality.client_health.model_dump(mode="json"),
        "slo": (
            []
            if trials.slo is None
            else [item.model_dump(mode="json") for item in trials.slo.criteria]
        ),
        "stop": (
            []
            if trials.stop is None
            else [item.model_dump(mode="json") for item in trials.stop.criteria]
        ),
    }
    if plan is not None and plan.point_id is not None:
        policy.update(
            {
                "sweep_point_id": plan.point_id,
                "repetition_index": plan.repetition_index,
            }
        )
    return policy


async def _capture_server_diagnostics(plugins: tuple[object, ...]) -> tuple[object, ...]:
    return tuple([await plugin.capture() for plugin in plugins])


def _diagnose_server_diagnostics(plugins, before, after) -> dict[str, object]:
    return {
        plugin.name: plugin.delta(left, right)
        for plugin, left, right in zip(plugins, before, after)
    }


def _connector_diagnostics(client) -> dict[str, object]:
    diagnostics = getattr(client, "connector_diagnostics", None)
    return {"status": "unavailable"} if diagnostics is None else diagnostics()


def _reset_connector_diagnostics(client) -> None:
    reset = getattr(client, "reset_connector_diagnostics", None)
    if reset is not None:
        reset()


async def _capture(
    action: Callable[[], Awaitable[object] | None],
    *,
    diagnostics: list[str] | None = None,
    stage: str = "",
    primary: BaseException | None = None,
    ignored: tuple[type[BaseException], ...] = (),
    propagate_cancellation: bool = False,
) -> BaseException | None:
    try:
        if (result := action()) is not None:
            await result
    except BaseException as error:
        if propagate_cancellation and primary is None and isinstance(error, asyncio.CancelledError):
            raise
        if diagnostics is not None and not isinstance(error, ignored):
            message = f"{stage} failed: {redacted_error(error)}"
            diagnostics.append(message)
            if primary is not None and (add_note := getattr(primary, "add_note", None)):
                add_note(message)
        return error
