from __future__ import annotations
import asyncio
import hashlib
import json
import platform
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from types import MappingProxyType
from perf_benchmark import __version__
from perf_benchmark.config import (
    EffectiveConfig,
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    RemoteSyncConfig,
    SessionRequestRateConfig,
)
from perf_benchmark.datasets.pipeline.composition import (
    build_dataset_builder as _build_dataset_builder,
    build_dataset_reader as _build_dataset_reader,
    build_normalizer as _build_normalizer,
    build_reader as _build_reader,  # noqa: F401 - compatibility test seam
)
from perf_benchmark.datasets.pipeline.cursor import WorkloadCursor
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig, dataset_manifest_dict
from perf_benchmark.datasets.pipeline.sampling import (
    SamplingConfig,
    SamplingService,
    validate_length_pair_dataset,
)
from perf_benchmark.engine.events import EventPublisher
from perf_benchmark.core.events import RunPhase, TrialCompleted, TrialFailed, TrialStarted
from perf_benchmark.core.models import ExhaustionPolicy
from perf_benchmark.datasets.pipeline.diagnostics import process_rss_high_water_bytes
from perf_benchmark.engine.load_engine import LoadEngine
from perf_benchmark.results.session_warmup import FirstTurnStateStore
from perf_benchmark.application.controllers import (
    build_controller as _build_controller,
    max_in_flight as _max_in_flight,
)
from perf_benchmark.protocols.openai_chat import OpenAIChatClient, OpenAIChatTarget
from perf_benchmark.protocols.openai_audio import OpenAIAudioClient, OpenAIAudioTarget
from perf_benchmark.protocols.openai_completions import (
    OpenAICompletionClient,
    OpenAICompletionTarget,
)
from perf_benchmark.protocols.openai_vectors import (
    OpenAIEmbeddingClient,
    OpenAIEmbeddingTarget,
    OpenAIRerankClient,
    OpenAIRerankTarget,
)
from perf_benchmark.protocols.http import request_middleware_manifest
from perf_benchmark.protocols.discovery import preflight_model
from perf_benchmark.application.tokenization import resolve_dataset_tokenizer
from perf_benchmark.application.sweep import SweepPlanner, TrialPlan
from perf_benchmark.application.tuner import AdaptiveSweepPlanner
from perf_benchmark.application.warmup import run_warmups as _run_warmups
from perf_benchmark.results.store import (
    ResultPersistenceError,
    SqliteResultStore,
    TrialSummary,
    trial_metric_values,
)
from perf_benchmark.results.quality import MetricCriterion
from perf_benchmark.results.mysql import MySqlConnectionConfig, MySqlResultSink
from perf_benchmark.results.post_run import PostRunSyncService
from perf_benchmark.results.models import MYSQL_POST_PROCESS_KIND
from perf_benchmark.results.reducer import OnlineMetricsReducer
from perf_benchmark.results.schema import CURRENT_SCHEMA_VERSION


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


_CLIENTS = MappingProxyType(
    {
        **{
            name: (OpenAIChatClient, OpenAIChatTarget, True, ())
            for name in ("openai-chat", "mindie", "kts", "mistral-chat", "openai-multimodal")
        },
        "openai-completions": (OpenAICompletionClient, OpenAICompletionTarget, True, ()),
        "openai-embeddings": (OpenAIEmbeddingClient, OpenAIEmbeddingTarget, False, ()),
        "openai-rerank": (OpenAIRerankClient, OpenAIRerankTarget, False, ()),
        "openai-audio": (OpenAIAudioClient, OpenAIAudioTarget, True, ()),
        "mindie": (
            OpenAIChatClient,
            OpenAIChatTarget,
            True,
            (("request_id_header", "x-request-id"),),
        ),
    }
)
_EVENT_SUBSCRIBERS = MappingProxyType(
    {
        "online-metrics": (OnlineMetricsReducer.version, "synchronous", False),
        "first-turn-state": ("1", "warmup-synchronous", True),
        "sqlite-result-store": (CURRENT_SCHEMA_VERSION, "bounded-backpressure", False),
    }
)
_ACTIVE_SESSION_LIMITS = MappingProxyType(
    {
        FixedActiveSessionsConfig: lambda value: value.active_sessions,
        SessionRequestRateConfig: lambda value: value.max_active_sessions,
    }
)


async def run_benchmark(config: EffectiveConfig) -> ApplicationResult:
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
            "dataset": resolve_dataset_tokenizer(config.dataset, model),
        }
    )
    if config.output.remote_enabled:
        await asyncio.to_thread(_check_mysql_connection, config.output.remote)
    run_id = uuid.uuid4().hex
    pipeline, prepare_config, prepared = prepare_dataset(config.dataset, config.workload)
    try:
        return await _run_prepared_benchmark(config, run_id, prepared)
    finally:
        pipeline.release(prepared, prepare_config)


def prepare_dataset(dataset, workload, *, cache_policy: str | None = None):
    reader = _build_dataset_reader(dataset, workload)
    pipeline = DatasetPipeline(
        reader,
        _build_normalizer(dataset),
        _build_dataset_builder(dataset),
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
) -> ApplicationResult:
    store = SqliteResultStore(
        config.output.result_db,
        batch_size=config.output.result_batch_size,
        flush_interval_s=config.output.result_flush_interval_s,
        queue_size=config.output.result_queue_size,
    )
    sampling_service = SamplingService(config.output.result_db.parent / "selections")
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
    redacted = config.redacted_dict()
    store.begin_run(
        run_id,
        effective_config=redacted,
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
            "components": {
                "protocol": {
                    "name": config.target.protocol,
                    "implementation": _CLIENTS[config.target.protocol][0].__name__,
                    "version": "1",
                },
                "controllers": [
                    {"name": name, "version": "1"}
                    for name in sorted({plan.workload.kind for plan in plans})
                ],
                "request_middleware": request_middleware_manifest(
                    config.target,
                    config.target.timeout_s,
                    dict(_CLIENTS[config.target.protocol][3]).get("request_id_header"),
                ),
                "event_subscribers": [
                    {"name": name, "version": version, "critical": True, "delivery": delivery}
                    for name, (version, delivery, warmup_only) in _EVENT_SUBSCRIBERS.items()
                    if not warmup_only
                    or any(getattr(plan.workload, "warmup_first_turn", False) for plan in plans)
                ],
            },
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
                asdict(selection.manifest)
                if config.sweep is None or not config.sweep.length_pairs
                else {str(pair): asdict(item.manifest) for pair, item in selections.items()}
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
            max_connections=max(_max_in_flight(plan.workload) for plan in plans),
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
                    store,
                    client,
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
                    store,
                    client,
                )
                trials.append(trial)
        store.complete_run(
            run_id,
            outbox_kinds=(MYSQL_POST_PROCESS_KIND,) if config.output.remote_enabled else (),
        )
    except BaseException as error:
        store.fail_run(run_id, error)
        raise
    finally:
        if client is not None:
            await client.close()
    mysql_ok = True
    if config.output.remote_enabled:
        mysql_ok = await _sync_mysql_outbox(store, run_id, config.output.remote)
    if not config.output.save_local and mysql_ok:
        config.output.result_db.unlink(missing_ok=True)
    return ApplicationResult(
        run_id,
        tuple(trials),
        config.output.result_db,
        capacity_search,
    )


def _runtime_memory_bounds(dataset, workload) -> dict[str, int]:
    active_sessions, context_bytes = (
        _ACTIVE_SESSION_LIMITS.get(type(workload), lambda _value: 0)(workload),
        getattr(getattr(workload, "context", None), "max_bytes", 0),
    )
    return {
        "data_plane_budget_bytes": dataset.memory_budget_mb * 1024 * 1024,
        "active_sessions": active_sessions,
        "per_session_context_bytes": context_bytes,
        "active_context_bytes": active_sessions * context_bytes,
    }


async def _sync_mysql_outbox(
    store: SqliteResultStore,
    run_id: str,
    config: RemoteSyncConfig,
) -> bool:
    try:
        summary = await asyncio.to_thread(_deliver_mysql_outbox, store, config)
        return summary.failed == 0
    except Exception as error:
        try:
            store.record_post_process_failure(run_id, MYSQL_POST_PROCESS_KIND, error)
        except Exception:
            pass
        return False


def _check_mysql_connection(config: RemoteSyncConfig) -> None:
    connection = MySqlConnectionConfig(
        host=config.host,
        port=config.port,
        user=config.user,
        password=config.password.get_secret_value(),
        database=config.database,
        connect_timeout_s=config.connect_timeout_s,
    )
    MySqlResultSink(connection).check_connection()


def _deliver_mysql_outbox(store: SqliteResultStore, config: RemoteSyncConfig):
    connection = MySqlConnectionConfig(
        host=config.host,
        port=config.port,
        user=config.user,
        password=config.password.get_secret_value(),
        database=config.database,
        connect_timeout_s=config.connect_timeout_s,
    )
    return PostRunSyncService(
        store, {MYSQL_POST_PROCESS_KIND: MySqlResultSink(connection)}
    ).sync_pending()


async def _run_trial(
    run_id,
    plan: TrialPlan,
    selection,
    config,
    store: SqliteResultStore,
    client,
) -> TrialApplicationResult:
    store.begin_trial(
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
    cursor = first_turn_state = publisher = None
    try:
        first_turn_warmup = getattr(plan.workload, "warmup_first_turn", False)
        warmup_phase = config.warmup is not None or first_turn_warmup
        if first_turn_warmup:
            first_turn_state = FirstTurnStateStore(
                config.dataset.work_dir / f"first-turn-{uuid.uuid4().hex}.db"
            )
        reducer = OnlineMetricsReducer()
        publisher = EventPublisher(
            reducer.feed,
            critical_sinks=((first_turn_state.capture,) if first_turn_state else ())
            + (store.handle_event,),
            default_phase=RunPhase.WARMUP if warmup_phase else RunPhase.STEADY,
        )
        await store.start()
        await publisher.publish(run_id, plan.trial_id, TrialStarted(plan.workload.kind))
        if warmup_phase:
            await _run_warmups(run_id, plan, selection, config, publisher, client, first_turn_state)
        cursor = WorkloadCursor(
            selection,
            rank_start=plan.rank_start,
            rank_count=plan.rank_count,
            cycle=(
                isinstance(plan.workload, FixedConcurrencyConfig)
                and plan.workload.on_exhaustion is ExhaustionPolicy.CYCLE
            ),
        )
        engine = LoadEngine(
            client,
            publisher,
            fetch_max_units=config.dataset.prefetch_units,
            fetch_max_bytes=config.dataset.prefetch_bytes,
        )
        started_ns, started_cpu_ns = time.monotonic_ns(), time.process_time_ns()
        engine_result = await engine.run(
            run_id=run_id,
            trial_id=plan.trial_id,
            cursor=cursor,
            controller=_build_controller(plan.workload, first_turn_state),
            drain_timeout_s=plan.workload.drain_timeout_s,
        )
        duration_ns = max(1, time.monotonic_ns() - started_ns)
        await store.close()
        online_metrics = reducer.snapshot()
        summary = store.finalize_trial(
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
                "actual_request_rate": engine_result.total * 1e9 / duration_ns,
                "target_active_sessions": _runtime_memory_bounds(config.dataset, plan.workload)[
                    "active_sessions"
                ],
                "actual_active_sessions": online_metrics["actual_active_sessions"],
                "unmet_permits": engine_result.unmet_permits,
                "max_dispatch_lag_ms": engine_result.max_dispatch_lag_ns / 1e6,
                "max_active_sessions": engine_result.max_active_sessions,
                **asdict(cursor.diagnostics),
                "scheduler_wait_s": engine_result.scheduler_wait_ns / 1e9,
                "max_event_loop_lag_ms": (engine_result.max_event_loop_lag_ns / 1e6),
                "process_cpu_s": (time.process_time_ns() - started_cpu_ns) / 1e9,
                "process_rss_high_water_bytes": process_rss_high_water_bytes(),
                "dropped_best_effort_events": sum(
                    failure.count for failure in publisher.subscriber_failures.values()
                ),
                "online_metrics": online_metrics,
                "result_queue_high_water": store.queue_high_water,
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
            await store.close()
        except ResultPersistenceError as persistence_error:
            await _fail_trial(store, publisher, run_id, plan.trial_id, persistence_error)
            raise persistence_error from error
        await _fail_trial(store, publisher, run_id, plan.trial_id, error)
        raise
    finally:
        if cursor is not None:
            cursor.close()
        if first_turn_state is not None:
            first_turn_state.close()


async def _fail_trial(store, publisher, run_id, trial_id, error) -> None:
    store.fail_trial(trial_id, error)
    if publisher is not None:
        await publisher.publish(
            run_id, trial_id, TrialFailed(type(error).__name__, str(error)[:1024])
        )


def _criteria(configured) -> tuple[MetricCriterion, ...]:
    return tuple(MetricCriterion(item.metric, item.operator, item.threshold) for item in configured)


def _build_client(target, *, timeout_s: float, max_connections: int):
    common = {
        "base_url": target.base_url,
        "endpoint": target.endpoint,
        "model": target.model,
        "api_key": target.api_key.get_secret_value(),
        "extra_headers": target.extra_headers,
        "extra_body": target.extra_body,
    }
    try:
        client_type, target_type, supports_stream, extra = _CLIENTS[target.protocol]
    except KeyError as error:
        raise ValueError(f"unsupported protocol: {target.protocol!r}") from error
    if supports_stream:
        common["stream"] = target.stream
    common.update(extra)
    return client_type(target_type(**common), timeout_s=timeout_s, max_connections=max_connections)
