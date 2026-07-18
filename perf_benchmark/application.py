from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path

from perf_benchmark.config import (
    AppendActualOutputContextConfig,
    ArrivalGapApproximationThinkTimeConfig,
    EffectiveConfig,
    DistributionThinkTimeConfig,
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    FixedThinkTimeConfig,
    HistoricalReplayConfig,
    LegacyClientLanesConfig,
    MySqlSyncConfig,
    RecordedCompletionGapThinkTimeConfig,
    RequestRateConfig,
    SessionRequestRateConfig,
)
from perf_benchmark.datasets.builders import (
    ConversationTraceBuilder,
    IndependentRequestBuilder,
)
from perf_benchmark.datasets.cursor import WorkloadCursor
from perf_benchmark.datasets.costrict import CostrictNormalizer
from perf_benchmark.datasets.conversation_recipes import (
    ConversationTurnNormalizer,
    ConversationTurnReader,
)
from perf_benchmark.datasets.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.mapped import DATASET_RECIPES, MappedDatasetNormalizer
from perf_benchmark.datasets.tokenizers import HuggingFaceTokenCounter
from perf_benchmark.datasets.openai_completions import OpenAICompletionsNormalizer
from perf_benchmark.datasets.openai_audio import OpenAIAudioNormalizer
from perf_benchmark.datasets.openai_vectors import (
    OpenAIEmbeddingsNormalizer,
    OpenAIRerankNormalizer,
)
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.policies import FixedOutputTokenPolicy
from perf_benchmark.datasets.pipeline import dataset_manifest_dict
from perf_benchmark.datasets.readers import (
    ArrowReader,
    CsvReader,
    DirectoryReader,
    HuggingFaceReader,
    JsonArrayReader,
    JsonlReader,
    JsonObjectArrayReader,
    JsonObjectReader,
    ParquetReader,
    SyntheticTokenReader,
    XlsxReader,
)
from perf_benchmark.datasets.sampling import SamplingConfig, SamplingService
from perf_benchmark.engine.events import EventPublisher
from perf_benchmark.core.diagnostics import process_rss_high_water_bytes
from perf_benchmark.core.events import RunPhase
from perf_benchmark.engine.arrival import HistoricalReplayController, RequestRateController
from perf_benchmark.engine.fixed_concurrency import FixedConcurrencyController
from perf_benchmark.engine.load_engine import LoadEngine
from perf_benchmark.engine.legacy_lanes import LegacyClientLanesController
from perf_benchmark.engine.session import (
    AppendActualOutputPolicy,
    ArrivalGapApproximationThinkTime,
    FixedActiveSessionsController,
    FixedSessionArrivalRateAdmission,
    FixedThinkTime,
    DistributionThinkTime,
    HistoricalSessionArrivalAdmission,
    RecordedCompletionGapThinkTime,
    RecordedContextPolicy,
    SessionRequestRateController,
    WeightedReadyVsNewAdmission,
    ZeroThinkTime,
)
from perf_benchmark.engine.session_warmup import FirstTurnStateStore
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
from perf_benchmark.planning.sweep import SweepPlanner, TrialPlan
from perf_benchmark.planning.tuner import AdaptiveSweepPlanner
from perf_benchmark.results.store import SqliteResultStore, TrialSummary
from perf_benchmark.results.quality import MetricCriterion
from perf_benchmark.results.mysql import MySqlConnectionConfig, MySqlResultSink
from perf_benchmark.results.post_run import PostRunSyncService


@dataclass(frozen=True, slots=True)
class TrialApplicationResult:
    trial_id: str
    summary: TrialSummary


@dataclass(frozen=True, slots=True)
class TuningOutcome:
    best_concurrency: int | None
    tested: tuple[tuple[int, bool], ...]


@dataclass(frozen=True, slots=True)
class ApplicationResult:
    run_id: str
    trials: tuple[TrialApplicationResult, ...]
    result_db: Path
    tuning: TuningOutcome | None = None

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


async def run_benchmark(config: EffectiveConfig) -> ApplicationResult:
    run_id = config.run_id or uuid.uuid4().hex
    reader = _build_dataset_reader(config.dataset, config.workload)
    pipeline = DatasetPipeline(
        reader,
        _build_normalizer(config.dataset),
        _build_dataset_builder(config.dataset),
    )
    prepare_config = DatasetPrepareConfig(
        work_dir=config.dataset.work_dir,
        memory_budget_mb=config.dataset.memory_budget_mb,
        ingest_batch_rows=config.dataset.ingest_batch_rows,
        ingest_batch_bytes=config.dataset.ingest_batch_bytes,
        cache_policy=config.dataset.cache_policy,
        cache_ttl_hours=config.dataset.cache_ttl_hours,
        max_work_db_bytes=config.dataset.max_work_db_bytes,
    )
    prepared = pipeline.prepare(config.dataset.path, prepare_config)
    try:
        return await _run_prepared_benchmark(config, run_id, prepared)
    finally:
        pipeline.release(prepared, prepare_config)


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
    selection = SamplingService(config.output.result_db.parent / "selections").apply(
        prepared,
        SamplingConfig(**config.sampling.model_dump()),
        run_id=run_id,
    )
    store.begin_run(
        run_id,
        effective_config=config.redacted_dict(),
        manifest={
            "snapshot_id": prepared.snapshot_id,
            "dataset": dataset_manifest_dict(prepared.manifest),
            "selection": asdict(selection.manifest),
            "result_store": {
                "queue_size": config.output.result_queue_size,
                "batch_size": config.output.result_batch_size,
                "flush_interval_s": config.output.result_flush_interval_s,
            },
        },
    )
    plans = SweepPlanner().plan(
        run_id=run_id,
        workload=config.workload,
        sweep=config.sweep,
        selected_count=selection.manifest.selected_count,
    )
    client = _build_client(
        config.target,
        timeout_s=config.target.timeout_s,
        max_connections=max(_max_in_flight(plan.workload) for plan in plans),
    )

    trials: list[TrialApplicationResult] = []
    tuning = None
    try:
        if config.sweep is not None and config.sweep.auto_tune:
            adaptive = AdaptiveSweepPlanner(
                run_id=run_id,
                workload=config.workload,
                sweep=config.sweep,
                selected_count=selection.manifest.selected_count,
            )
            while (plan := adaptive.next_plan()) is not None:
                trial = await _run_trial(
                    run_id,
                    plan,
                    selection,
                    config,
                    store,
                    client,
                )
                trials.append(trial)
                adaptive.record(plan, passed=trial.summary.sla.passed)
            tuning = TuningOutcome(adaptive.best_concurrency, adaptive.tested)
        else:
            for plan in plans:
                trials.append(
                    await _run_trial(
                        run_id,
                        plan,
                        selection,
                        config,
                        store,
                        client,
                    )
                )
        outbox_kinds = ("mysql",) if config.output.mysql is not None else ()
        store.complete_run(run_id, outbox_kinds=outbox_kinds)
    except BaseException as error:
        store.fail_run(run_id, error)
        raise
    finally:
        await client.close()

    if config.output.mysql is not None:
        await _sync_mysql_outbox(store, run_id, config.output.mysql)
    if config.output.console:
        for trial in trials:
            _print_summary(run_id, trial.summary)
    return ApplicationResult(run_id, tuple(trials), config.output.result_db, tuning)


async def _sync_mysql_outbox(
    store: SqliteResultStore,
    run_id: str,
    config: MySqlSyncConfig,
) -> None:
    try:
        await asyncio.to_thread(_deliver_mysql_outbox, store, config)
    except Exception as error:
        try:
            store.record_post_process_failure(run_id, "mysql", error)
        except Exception:
            pass


def _deliver_mysql_outbox(
    store: SqliteResultStore, config: MySqlSyncConfig
) -> None:
    connection = MySqlConnectionConfig(
        host=config.host,
        port=config.port,
        user=config.user,
        password=config.password.get_secret_value(),
        database=config.database,
        connect_timeout_s=config.connect_timeout_s,
    )
    PostRunSyncService(store, {"mysql": MySqlResultSink(connection)}).sync_pending()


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
    )
    cursor = None
    first_turn_state = None
    try:
        if config.warmup is not None:
            await _run_warmup(
                run_id,
                plan,
                selection,
                config,
                store,
                client,
            )
        if isinstance(
            plan.workload,
            (FixedActiveSessionsConfig, SessionRequestRateConfig),
        ) and plan.workload.warmup_first_turn:
            first_turn_state = await _run_session_first_turn_warmup(
                run_id,
                plan,
                selection,
                config,
                store,
                client,
            )
        cursor = WorkloadCursor(
            selection,
            rank_start=plan.rank_start,
            rank_count=plan.rank_count,
            cycle=(
                isinstance(plan.workload, FixedConcurrencyConfig)
                and plan.workload.on_exhaustion == "cycle"
            ),
        )
        engine = LoadEngine(
            client,
            EventPublisher(store.handle_event),
            fetch_max_units=config.dataset.prefetch_units,
            fetch_max_bytes=config.dataset.prefetch_bytes,
        )
        await store.start()
        started_ns = time.monotonic_ns()
        engine_result = await engine.run(
            run_id=run_id,
            trial_id=plan.trial_id,
            cursor=cursor,
            controller=_build_controller(plan.workload, first_turn_state),
        )
        duration_ns = max(1, time.monotonic_ns() - started_ns)
        await store.close()
        summary = store.finalize_trial(
            plan.trial_id,
            duration_ns=duration_ns,
            goodput_criteria=_criteria(config.quality.goodput),
            sla_criteria=_criteria(config.quality.sla),
            sla_logic=config.quality.sla_logic,
            diagnostics={
                "max_in_flight": engine_result.max_in_flight,
                "unmet_permits": engine_result.unmet_permits,
                "max_dispatch_lag_ms": engine_result.max_dispatch_lag_ns / 1e6,
                "max_active_sessions": engine_result.max_active_sessions,
                **asdict(cursor.diagnostics),
                "scheduler_wait_s": engine_result.scheduler_wait_ns / 1e9,
                "max_event_loop_lag_ms": (
                    engine_result.max_event_loop_lag_ns / 1e6
                ),
                "process_rss_high_water_bytes": process_rss_high_water_bytes(),
            },
        )
        return TrialApplicationResult(plan.trial_id, summary)
    except BaseException as error:
        await store.close()
        store.fail_trial(plan.trial_id, error)
        raise
    finally:
        if cursor is not None:
            cursor.close()
        if first_turn_state is not None:
            first_turn_state.close()


async def _run_warmup(
    run_id,
    plan: TrialPlan,
    selection,
    config,
    store: SqliteResultStore,
    client,
) -> None:
    warmup = config.warmup
    assert warmup is not None
    cursor = WorkloadCursor(
        selection,
        rank_start=plan.rank_start,
        rank_count=min(warmup.requests, plan.rank_count),
    )
    engine = LoadEngine(
        client,
        EventPublisher(
            store.handle_event,
            default_phase=RunPhase.WARMUP,
        ),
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


async def _run_session_first_turn_warmup(
    run_id,
    plan: TrialPlan,
    selection,
    config,
    store: SqliteResultStore,
    client,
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
    active_sessions = (
        workload.active_sessions
        if isinstance(workload, FixedActiveSessionsConfig)
        else workload.max_active_sessions
    )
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


def _print_summary(run_id: str, summary: TrialSummary) -> None:
    print(
        f"run={run_id} total={summary.total} success={summary.succeeded} "
        f"failed={summary.failed} rps={summary.request_throughput:.2f}"
    )


def _criteria(configured) -> tuple[MetricCriterion, ...]:
    return tuple(
        MetricCriterion(item.metric, item.operator, item.threshold)
        for item in configured
    )


def _build_controller(workload, first_turn_state=None):
    if isinstance(workload, FixedConcurrencyConfig):
        return FixedConcurrencyController(workload.concurrency, workload.duration_s)
    if isinstance(workload, RequestRateConfig):
        return RequestRateController(
            request_rate=workload.request_rate,
            arrival=workload.arrival,
            burstiness=workload.burstiness,
            seed=workload.seed,
            max_in_flight=workload.max_in_flight_requests,
            duration_s=workload.duration_s,
        )
    if isinstance(workload, HistoricalReplayConfig):
        return HistoricalReplayController(
            time_scale=workload.time_scale,
            max_in_flight=workload.max_in_flight_requests,
        )
    if isinstance(workload, FixedActiveSessionsConfig):
        think_time, context = _build_session_policies(workload)
        return FixedActiveSessionsController(
            active_sessions=workload.active_sessions,
            max_in_flight=workload.max_in_flight_requests,
            think_time=think_time,
            context=context,
            skip_first_turn=workload.skip_first_turn,
            max_request_turns=workload.max_request_turns,
            first_turn_state=first_turn_state,
            duration_s=workload.duration_s,
        )
    if isinstance(workload, SessionRequestRateConfig):
        think_time, context = _build_session_policies(workload)
        admission = workload.session_admission
        if admission.kind == "weighted-ready-vs-new":
            admission_policy = WeightedReadyVsNewAdmission(
                admission.ready_weight, admission.new_session_weight, admission.seed
            )
        elif admission.kind == "fixed-session-arrival-rate":
            admission_policy = FixedSessionArrivalRateAdmission(
                admission.session_rate,
                admission.arrival,
                admission.burstiness,
                admission.seed,
            )
        else:
            admission_policy = HistoricalSessionArrivalAdmission(admission.time_scale)
        return SessionRequestRateController(
            request_rate=workload.request_rate,
            arrival=workload.arrival,
            burstiness=workload.burstiness,
            seed=workload.seed,
            max_active_sessions=workload.max_active_sessions,
            max_in_flight=workload.max_in_flight_requests,
            think_time=think_time,
            context=context,
            admission=admission_policy,
            ready_dispatch=workload.ready_dispatch,
            skip_first_turn=workload.skip_first_turn,
            max_request_turns=workload.max_request_turns,
            first_turn_state=first_turn_state,
        )
    if isinstance(workload, LegacyClientLanesConfig):
        return LegacyClientLanesController(
            clients=workload.clients,
            per_client_request_rate=workload.per_client_request_rate,
            max_active_sessions_per_client=workload.max_active_sessions_per_client,
            conversation_sampling=workload.conversation_sampling,
            seed=workload.seed,
            context=_build_context_policy(workload.context),
            skip_first_turn=workload.skip_first_turn,
            max_request_turns=workload.max_request_turns,
        )
    raise TypeError(f"unsupported workload config: {type(workload)!r}")


def _max_in_flight(workload) -> int:
    if isinstance(workload, FixedConcurrencyConfig):
        return workload.concurrency
    if isinstance(workload, LegacyClientLanesConfig):
        return workload.clients
    return workload.max_in_flight_requests


def _build_dataset_builder(dataset):
    if dataset.builder == "independent":
        return IndependentRequestBuilder()
    if dataset.builder == "conversation":
        return ConversationTraceBuilder(
            allow_user_key_fallback=dataset.allow_user_key_fallback,
            idle_gap_seconds=dataset.idle_gap_seconds,
        )
    raise ValueError(f"unsupported dataset builder: {dataset.builder!r}")


def _build_normalizer(dataset):
    if dataset.adapter == "conversation-recipe":
        counter = (
            None
            if dataset.tokenizer is None
            else HuggingFaceTokenCounter(
                dataset.tokenizer.model,
                trust_remote_code=dataset.tokenizer.trust_remote_code,
            )
        )
        normalizer = ConversationTurnNormalizer(dataset.recipe, token_counter=counter)
    elif dataset.adapter == "mapped-chat":
        counter = (
            None
            if dataset.tokenizer is None
            else HuggingFaceTokenCounter(
                dataset.tokenizer.model,
                trust_remote_code=dataset.tokenizer.trust_remote_code,
            )
        )
        normalizer = MappedDatasetNormalizer(
            DATASET_RECIPES[dataset.recipe], token_counter=counter
        )
    else:
        normalizers = {
            "openai-messages": OpenAIMessagesNormalizer,
            "openai-completions": OpenAICompletionsNormalizer,
            "openai-embeddings": OpenAIEmbeddingsNormalizer,
            "openai-rerank": OpenAIRerankNormalizer,
            "openai-audio": OpenAIAudioNormalizer,
            "costrict": CostrictNormalizer,
        }
        normalizer = normalizers[dataset.adapter]()
    if dataset.fixed_output_tokens is not None:
        normalizer = FixedOutputTokenPolicy(
            normalizer, dataset.fixed_output_tokens
        )
    return normalizer


def _build_reader(format: str, *, batch_rows: int):
    readers = {
        "jsonl": JsonlReader,
        "json-array": JsonArrayReader,
        "json-object": JsonObjectReader,
        "json-object-arrays": JsonObjectArrayReader,
        "csv": CsvReader,
        "xlsx": XlsxReader,
    }
    if format == "parquet":
        return ParquetReader(batch_rows=batch_rows)
    if format == "arrow":
        return ArrowReader(batch_rows=batch_rows)
    if format == "huggingface":
        return HuggingFaceReader()
    if format == "synthetic-token":
        return SyntheticTokenReader()
    if format == "directory":
        return DirectoryReader(batch_rows=batch_rows)
    return readers[format]()


def _build_dataset_reader(dataset, workload):
    reader = _build_reader(dataset.format, batch_rows=dataset.ingest_batch_rows)
    if dataset.adapter != "conversation-recipe":
        return reader
    context_mode = (
        "append-actual"
        if isinstance(workload.context, AppendActualOutputContextConfig)
        else "recorded"
    )
    return ConversationTurnReader(
        reader,
        recipe=dataset.recipe,
        context_mode=context_mode,
        shared_prefix=dataset.shared_prefix,
    )


def _build_client(target, *, timeout_s: float, max_connections: int):
    common = {
        "base_url": target.base_url,
        "endpoint": target.endpoint,
        "model": target.model,
        "api_key": target.api_key.get_secret_value(),
        "extra_headers": target.extra_headers,
        "extra_body": target.extra_body,
    }
    options = {"timeout_s": timeout_s, "max_connections": max_connections}
    if target.protocol in {
        "openai-chat",
        "mindie",
        "kts",
        "mistral-chat",
        "openai-multimodal",
    }:
        return OpenAIChatClient(
            OpenAIChatTarget(
                stream=target.stream,
                request_id_header=(
                    "x-request-id" if target.protocol == "mindie" else None
                ),
                **common,
            ),
            **options,
        )
    if target.protocol == "openai-completions":
        return OpenAICompletionClient(
            OpenAICompletionTarget(stream=target.stream, **common), **options
        )
    if target.protocol == "openai-embeddings":
        return OpenAIEmbeddingClient(OpenAIEmbeddingTarget(**common), **options)
    if target.protocol == "openai-rerank":
        return OpenAIRerankClient(OpenAIRerankTarget(**common), **options)
    if target.protocol == "openai-audio":
        return OpenAIAudioClient(
            OpenAIAudioTarget(stream=target.stream, **common), **options
        )
    raise ValueError(f"unsupported protocol: {target.protocol!r}")


def _build_session_policies(workload):
    if isinstance(workload.think_time, FixedThinkTimeConfig):
        think_time = FixedThinkTime(workload.think_time.seconds)
    elif isinstance(workload.think_time, DistributionThinkTimeConfig):
        think_time = DistributionThinkTime(
            distribution=workload.think_time.distribution,
            mean_seconds=workload.think_time.mean_seconds,
            stddev_seconds=workload.think_time.stddev_seconds,
            minimum_seconds=workload.think_time.minimum_seconds,
            maximum_seconds=workload.think_time.maximum_seconds,
            seed=workload.think_time.seed,
        )
    elif isinstance(workload.think_time, RecordedCompletionGapThinkTimeConfig):
        think_time = RecordedCompletionGapThinkTime()
    elif isinstance(workload.think_time, ArrivalGapApproximationThinkTimeConfig):
        think_time = ArrivalGapApproximationThinkTime()
    else:
        think_time = ZeroThinkTime()
    return think_time, _build_context_policy(workload.context)


def _build_context_policy(context):
    return (
        AppendActualOutputPolicy()
        if isinstance(context, AppendActualOutputContextConfig)
        else RecordedContextPolicy()
    )
