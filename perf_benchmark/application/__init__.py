from __future__ import annotations
import asyncio
import hashlib
import json
import platform
import time
import uuid
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from perf_benchmark import __version__
from perf_benchmark.config import (
    EffectiveConfig,
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    RemoteSyncConfig,
    SessionRequestRateConfig,
)
from perf_benchmark.datasets.pipeline.composition import (
    build_dataset_components,
    resolve_dataset_config,
)
from perf_benchmark.datasets.pipeline.feed import SqliteWorkloadFeed
from perf_benchmark.datasets.pipeline import (
    DatasetPipeline,
    DatasetPrepareConfig,
    dataset_manifest_dict,
)
from perf_benchmark.datasets.pipeline.sampling import (
    SamplingConfig,
    SamplingService,
    selection_manifest_dict,
    validate_length_pair_dataset,
)
from perf_benchmark.core.events import RunPhase, TrialCompleted, TrialFailed, TrialStarted
from perf_benchmark.core.models import ExhaustionPolicy, FeedPlan
from perf_benchmark.core.memory import mb_to_bytes
from perf_benchmark.datasets.pipeline.diagnostics import process_rss_high_water_bytes
from perf_benchmark.engine.load_engine import LoadEngine
from perf_benchmark.results.session_warmup import FirstTurnStateStore
from perf_benchmark.application.scheduling import resolve_trial_input
from perf_benchmark.application.components import (
    ComponentGraph,
    build_component_graph,
    freeze_plugin_registries,
)
from perf_benchmark.application.subscribers import build_event_publisher
from perf_benchmark.protocols.discovery import preflight_model
from perf_benchmark.protocols.plugins import (
    build_protocol_client,
)
from perf_benchmark.application.tokenization import resolve_dataset_tokenizer
from perf_benchmark.application.sweep import SweepPlanner, TrialPlan
from perf_benchmark.application.tuner import AdaptiveSweepPlanner
from perf_benchmark.application.warmup import run_warmups as _run_warmups
from perf_benchmark.results.store import SqliteResultStore
from perf_benchmark.results.ingestion import (
    PersistedFactIngestion,
    ResultPersistenceError,
    SchedulingExecution,
)
from perf_benchmark.results.schema import ResultDatabase
from perf_benchmark.results.projection import TrialProjection
from perf_benchmark.results.quality import MetricCriterion
from perf_benchmark.results.post_run import (
    PostRunSyncService,
    ResolvedResultSink,
    build_result_sink,
    result_sink_binding,
)
from perf_benchmark.results.post_process import PostProcessExecutions
from perf_benchmark.results.models import MYSQL_POST_PROCESS_KIND, TrialSummary, trial_metric_values
from perf_benchmark.results.reducer import OnlineMetricsReducer
from perf_benchmark.engine.trial import SCHEDULING_CONTRACT_VERSION


@dataclass(frozen=True, slots=True)
class TrialApplicationResult:
    trial_id: str
    summary: TrialSummary
    workload: object | None = None


@dataclass(frozen=True, slots=True)
class CapacitySearchOutcome:
    maximum_acceptable_concurrency: int | None
    tested: tuple[tuple[int, bool], ...]


@dataclass(frozen=True, slots=True)
class ApplicationResult:
    run_id: str
    trials: tuple[TrialApplicationResult, ...]
    result_db: Path
    capacity_search: CapacitySearchOutcome | None = None

    @property
    def trial_id(self) -> str:
        return self._single().trial_id

    @property
    def summary(self) -> TrialSummary:
        return self._single().summary

    def _single(self) -> TrialApplicationResult:
        if len(self.trials) != 1:
            raise ValueError("run contains multiple trials; use result.trials")
        return self.trials[0]


_ACTIVE_SESSION_LIMITS = {
    FixedActiveSessionsConfig: lambda value: value.active_sessions,
    SessionRequestRateConfig: lambda value: value.max_active_sessions,
}


async def run_benchmark(config: EffectiveConfig) -> ApplicationResult:
    freeze_plugin_registries()
    model = await preflight_model(
        config.target.base_url,
        config.target.model,
        config.target.api_key.get_secret_value(),
        config.target.extra_headers,
        config.target.timeout_s,
    )
    config = config.model_copy(
        update={
            "target": config.target.model_copy(update={"model": model}),
            "dataset": resolve_dataset_config(resolve_dataset_tokenizer(config.dataset, model)),
        }
    )
    component_graph = build_component_graph(config)
    if config.output.remote_enabled:
        await asyncio.to_thread(
            _check_mysql_connection,
            config.output.remote,
            component_graph.plugin("result-sink"),
        )
    run_id = uuid.uuid4().hex
    pipeline, prepare_config, prepared = prepare_dataset(
        config.dataset, config.workload, component_graph=component_graph
    )
    try:
        return await _run_prepared_benchmark(config, run_id, prepared, component_graph)
    finally:
        pipeline.release(prepared, prepare_config)


def prepare_dataset(dataset, workload, *, cache_policy: str | None = None, component_graph=None):
    dataset = resolve_dataset_config(dataset)
    plan = None if component_graph is None else component_graph.dataset_plan()
    components = build_dataset_components(dataset, workload, plan)
    freeze_plugin_registries()
    pipeline = DatasetPipeline(
        components.reader,
        components.normalizer,
        components.builder,
        components.transforms,
        plugin_bindings=components.bindings,
    )
    prepare_config = DatasetPrepareConfig(
        work_dir=dataset.work_dir,
        memory_budget_mb=dataset.memory_budget_mb,
        ingest_batch_rows=dataset.ingest_batch_rows,
        ingest_batch_bytes=dataset.ingest_batch_bytes,
        cache_policy=cache_policy or dataset.cache_policy,
        cache_ttl_hours=dataset.cache_ttl_hours,
        max_work_db_bytes=dataset.max_work_db_bytes,
    )
    return pipeline, prepare_config, pipeline.prepare(dataset.path, prepare_config)


async def _run_prepared_benchmark(
    config: EffectiveConfig,
    run_id: str,
    prepared,
    component_graph: ComponentGraph,
) -> ApplicationResult:
    ingestion = PersistedFactIngestion(
        ResultDatabase(config.output.result_db),
        batch_size=config.output.result_batch_size,
        flush_interval_s=config.output.result_flush_interval_s,
        queue_size=config.output.result_queue_size,
    )
    projection = TrialProjection(ingestion.database)
    post_run_store = SqliteResultStore(ingestion.database)
    sampling_service = SamplingService(
        config.output.result_db.parent / "selections",
        component_graph.plugin("selector"),
        component_graph.plugin("orderer"),
    )
    base_sampling = SamplingConfig(**config.sampling.model_dump())
    validate_length_pair_dataset(
        prepared_store_uri=prepared.store_uri,
        sweep=config.sweep,
        sampling_selector=base_sampling.selector,
        sampling_count=base_sampling.count,
    )
    selection = sampling_service.apply(prepared, base_sampling, run_id=run_id)
    selections = {None: selection}
    if config.sweep is not None and config.sweep.length_pairs:
        selections = {}
        for index, pair in enumerate(config.sweep.length_pairs):
            values = asdict(base_sampling)
            values.update(
                input_tokens_min=pair[0],
                input_tokens_max=pair[0],
                output_tokens_min=pair[1],
                output_tokens_max=pair[1],
            )
            selections[pair] = sampling_service.apply(
                prepared,
                SamplingConfig(**values),
                run_id=f"{run_id}-length-{index}",
            )
    selected_count = (
        {pair: item.manifest.selected_count for pair, item in selections.items()}
        if config.sweep is not None and config.sweep.length_pairs
        else selection.manifest.selected_count
    )
    plans = SweepPlanner().plan(
        run_id=run_id,
        workload=config.workload,
        sweep=config.sweep,
        selected_count=selected_count,
    )
    ingestion.begin_run(
        run_id,
        effective_config=(redacted := config.redacted_dict()),
        manifest={
            "metadata": config.metadata.model_dump(mode="json"),
            "effective_config": redacted,
            "effective_config_hash": hashlib.sha256(
                json.dumps(redacted, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest(),
            "target_model": config.target.model,
            "runtime": {
                "tool_version": __version__,
                "python_version": platform.python_version(),
                "platform": platform.platform(),
                "machine": platform.machine(),
                "processor": platform.processor(),
                "clock_anchor": {
                    "wall_time_ns": time.time_ns(),
                    "monotonic_ns": time.monotonic_ns(),
                },
            },
            "memory_bounds": _runtime_memory_bounds(config.dataset, config.workload),
            "scheduling_contract_version": SCHEDULING_CONTRACT_VERSION,
            "scheduling": {},
            "components": {
                "protocol": component_graph.plugin("protocol-client").as_dict(),
                "workload": {
                    plan.trial_id: [
                        replace(
                            component_graph.plugin("workload-controller"),
                            config=plan.workload.model_dump(mode="json"),
                        ).as_dict(),
                        *[
                            item.as_dict()
                            for category in (
                                "think-time-policy",
                                "context-policy",
                                "error-policy",
                                "admission-policy",
                            )
                            for item in component_graph.plugins(category)
                        ],
                    ]
                    for plan in plans
                },
                "request_middleware": [
                    {
                        "name": item.name,
                        "version": item.version,
                        "config": dict(item.config),
                    }
                    for item in component_graph.plugins("request-middleware")
                ],
                "event_subscribers": [
                    item.as_dict() for item in component_graph.plugins("event-subscriber")
                ],
            },
            "component_graph": component_graph.manifest(),
            "component_graph_hash": component_graph.manifest_hash(),
            "phase_order": (
                ["warmup"]
                if config.warmup is not None
                or any(getattr(plan.workload, "warmup_first_turn", False) for plan in plans)
                else []
            )
            + ["steady", "drain"],
            "snapshot_id": prepared.snapshot_id,
            "dataset": dataset_manifest_dict(prepared.manifest),
            "selection": (
                selection_manifest_dict(selection.manifest)
                if config.sweep is None or not config.sweep.length_pairs
                else {
                    str(pair): selection_manifest_dict(item.manifest)
                    for pair, item in selections.items()
                }
            ),
            "result_store": {
                "queue_size": config.output.result_queue_size,
                "batch_size": config.output.result_batch_size,
                "flush_interval_s": config.output.result_flush_interval_s,
            },
        },
    )
    trials, capacity_search, client = [], None, None
    try:
        client = _build_client(
            config.target,
            timeout_s=config.target.timeout_s,
            max_connections=max(
                getattr(plan.workload, "max_in_flight_requests", None)
                or getattr(plan.workload, "concurrency")
                for plan in plans
            ),
            protocol=component_graph.plugin("protocol-client"),
            middlewares=tuple(
                item.factory for item in component_graph.plugins("request-middleware")
            ),
        )
        if config.sweep is not None and config.sweep.auto_tune:
            adaptive = AdaptiveSweepPlanner(
                run_id=run_id,
                workload=config.workload,
                sweep=config.sweep,
                selected_count=selected_count,
                capacity_criteria=config.quality.capacity,
                capacity_logic=config.quality.capacity_logic,
            )
            while (plan := adaptive.next_plan()) is not None:
                trial = await _run_trial(
                    run_id,
                    plan,
                    selections.get(plan.length_pair, selection),
                    config,
                    ingestion,
                    projection,
                    client,
                    component_graph,
                )
                trials.append(trial)
                adaptive.record(
                    plan,
                    capacity_passed=trial.summary.capacity.passed,
                    sweep_guard_passed=trial.summary.sweep_guard.passed,
                    values=trial_metric_values(trial.summary),
                )
            capacity_search = CapacitySearchOutcome(
                adaptive.maximum_acceptable_concurrency,
                adaptive.tested,
            )
        else:
            for plan in plans:
                trial = await _run_trial(
                    run_id,
                    plan,
                    selections.get(plan.length_pair, selection),
                    config,
                    ingestion,
                    projection,
                    client,
                    component_graph,
                )
                trials.append(trial)
        with ingestion.database.connect() as connection:
            ingestion.complete_run(run_id, connection=connection)
            if config.output.remote_enabled:
                post_run_store.enqueue_run_projection(
                    run_id, (MYSQL_POST_PROCESS_KIND,), connection=connection
                )
    except BaseException as error:
        ingestion.fail_run(run_id, error)
        raise
    finally:
        if client is not None:
            await client.close()
    if (
        not config.output.remote_enabled
        or await _sync_mysql_outbox(
            post_run_store,
            run_id,
            config.output.remote,
            component_graph.plugin("result-sink"),
        )
    ) and not config.output.save_local:
        config.output.result_db.unlink(missing_ok=True)
    return ApplicationResult(
        run_id,
        tuple(trials),
        config.output.result_db,
        capacity_search,
    )


def _runtime_memory_bounds(dataset, workload) -> dict[str, int | float]:
    active_sessions, context_mb = (
        _ACTIVE_SESSION_LIMITS.get(type(workload), lambda _value: 0)(workload),
        getattr(getattr(workload, "context", None), "max_mb", 0),
    )
    return {
        "data_plane_budget_mb": dataset.memory_budget_mb,
        "prefetch_mb": dataset.prefetch_mb,
        "active_sessions": active_sessions,
        "per_session_context_mb": context_mb,
        "active_context_mb": active_sessions * context_mb,
    }


async def _sync_mysql_outbox(
    store: SqliteResultStore,
    run_id: str,
    config: RemoteSyncConfig,
    plugin=None,
) -> bool:
    try:
        summary = await asyncio.to_thread(_deliver_mysql_outbox, store, run_id, config, plugin)
        return summary.failed == 0
    except Exception:
        return False


def _check_mysql_connection(config: RemoteSyncConfig, plugin=None) -> None:
    build_result_sink(MYSQL_POST_PROCESS_KIND, config, plugin).check_connection()


def _deliver_mysql_outbox(
    store: SqliteResultStore, run_id: str, config: RemoteSyncConfig, plugin=None
):
    binding = plugin or result_sink_binding(MYSQL_POST_PROCESS_KIND, config)
    executions = PostProcessExecutions(store.database)
    try:
        sink = build_result_sink(MYSQL_POST_PROCESS_KIND, config, binding)
    except Exception as error:
        execution = executions.start(
            run_id,
            MYSQL_POST_PROCESS_KIND,
            binding,
        )
        executions.fail(execution, error)
        raise
    return PostRunSyncService(
        store,
        executions,
        {
            MYSQL_POST_PROCESS_KIND: ResolvedResultSink(
                binding, sink
            )
        },
    ).sync_pending()


async def _run_trial(
    run_id,
    plan: TrialPlan,
    selection,
    config,
    ingestion: PersistedFactIngestion,
    projection: TrialProjection,
    client,
    component_graph: ComponentGraph,
) -> TrialApplicationResult:
    ingestion.begin_trial(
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
    feed = first_turn_state = publisher = None
    try:
        if first_turn_warmup := getattr(plan.workload, "warmup_first_turn", False):
            first_turn_state = FirstTurnStateStore(
                config.dataset.work_dir / f"first-turn-{uuid.uuid4().hex}.db"
            )
        warmup_phase = config.warmup is not None or first_turn_warmup
        reducer = OnlineMetricsReducer()
        publisher = build_event_publisher(
            reducer,
            ingestion,
            first_turn_state,
            default_phase=RunPhase.WARMUP if warmup_phase else RunPhase.STEADY,
            plugins=component_graph.plugins("event-subscriber"),
        )
        await ingestion.start()
        await publisher.publish(run_id, plan.trial_id, TrialStarted(plan.workload.kind))
        if warmup_phase:
            await _run_warmups(
                run_id,
                plan,
                selection,
                config,
                publisher,
                client,
                first_turn_state,
                lambda execution, manifest: asyncio.to_thread(
                    ingestion.record_trial_scheduling,
                    run_id,
                    plan.trial_id,
                    execution=execution,
                    policy_manifest=manifest,
                ),
            )
        feed = SqliteWorkloadFeed(
            selection,
            FeedPlan(
                rank_start=plan.rank_start,
                rank_count=plan.rank_count,
                cycle=(
                    isinstance(plan.workload, FixedConcurrencyConfig)
                    and plan.workload.on_exhaustion is ExhaustionPolicy.CYCLE
                ),
                max_units=config.dataset.prefetch_units,
                max_bytes=mb_to_bytes(config.dataset.prefetch_mb, "dataset.prefetch_mb"),
            ),
        )
        engine = LoadEngine(
            client,
            publisher,
            response_observers=component_graph.plugins("response-observer"),
        )
        trial_input = resolve_trial_input(
            run_id,
            plan.trial_id,
            feed,
            plan.workload,
            component_graph,
            first_turn_state,
        )
        await asyncio.to_thread(
            ingestion.record_trial_scheduling,
            run_id,
            plan.trial_id,
            execution=SchedulingExecution.MEASURED,
            policy_manifest=trial_input.policy.manifest(),
        )
        started_ns, started_cpu_ns = time.monotonic_ns(), time.process_time_ns()
        engine_result = await engine.run_trial(trial_input)
        duration_ns = max(1, time.monotonic_ns() - started_ns)
        await ingestion.close()
        online_metrics = reducer.snapshot()
        summary = projection.project(
            plan.trial_id,
            duration_ns=duration_ns,
            goodput_criteria=_criteria(config.quality.goodput),
            sweep_guard_criteria=_criteria(config.quality.sweep_guard),
            sweep_guard_logic=config.quality.sweep_guard_logic,
            capacity_criteria=_criteria(config.quality.capacity),
            capacity_logic=config.quality.capacity_logic,
            threshold_tolerance_pct=(
                config.sweep.threshold_tolerance_pct if config.sweep is not None else 0
            ),
            diagnostics={
                "max_in_flight": engine_result.max_in_flight,
                "target_request_rate": getattr(plan.workload, "request_rate", None),
                # Keep the legacy key as an alias for the logical-request rate.
                "actual_request_rate": online_metrics["requests"]["admitted"]
                * 1e9
                / duration_ns,
                "admitted_logical_request_rate": online_metrics["requests"]["admitted"]
                * 1e9
                / duration_ns,
                "attempt_send_rate": online_metrics["requests"]["attempts"]
                * 1e9
                / duration_ns,
                "target_active_sessions": _runtime_memory_bounds(config.dataset, plan.workload)[
                    "active_sessions"
                ],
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
                **asdict(feed.diagnostics),
                "scheduler_wait_s": engine_result.scheduler_wait_ns / 1e9,
                "max_event_loop_lag_ms": (engine_result.max_event_loop_lag_ns / 1e6),
                "process_cpu_s": (time.process_time_ns() - started_cpu_ns) / 1e9,
                "process_rss_high_water_bytes": process_rss_high_water_bytes(),
                "dropped_best_effort_events": sum(
                    failure.count for failure in publisher.subscriber_failures.values()
                ),
                "online_metrics": online_metrics,
                "result_queue_high_water": ingestion.queue_high_water,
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
            await ingestion.close()
        except ResultPersistenceError as persistence_error:
            await _fail_trial(ingestion, publisher, run_id, plan.trial_id, persistence_error)
            raise persistence_error from error
        await _fail_trial(ingestion, publisher, run_id, plan.trial_id, error)
        raise
    finally:
        if feed is not None:
            await feed.close()
        if first_turn_state is not None:
            first_turn_state.close()


async def _fail_trial(ingestion, publisher, run_id, trial_id, error) -> None:
    ingestion.fail_trial(trial_id, error)
    if publisher is not None:
        await publisher.publish(
            run_id, trial_id, TrialFailed(type(error).__name__, str(error)[:1024])
        )


def _criteria(configured) -> tuple[MetricCriterion, ...]:
    return tuple(MetricCriterion(item.metric, item.operator, item.threshold) for item in configured)


def _build_client(target, *, timeout_s: float, max_connections: int, protocol=None, middlewares=()):
    return build_protocol_client(
        target,
        timeout_s=timeout_s,
        max_connections=max_connections,
        protocol=protocol,
        middlewares=middlewares,
    )
