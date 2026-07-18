from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from perf_benchmark.config import (
    AppendActualOutputContextConfig,
    ArrivalGapApproximationThinkTimeConfig,
    EffectiveConfig,
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    FixedThinkTimeConfig,
    HistoricalReplayConfig,
    RecordedCompletionGapThinkTimeConfig,
    RequestRateConfig,
    SessionRequestRateConfig,
)
from perf_benchmark.datasets.builders import (
    ConversationTraceBuilder,
    IndependentRequestBuilder,
)
from perf_benchmark.datasets.cursor import WorkloadCursor
from perf_benchmark.datasets.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.openai_vectors import (
    OpenAIEmbeddingsNormalizer,
    OpenAIRerankNormalizer,
)
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.readers import (
    CsvReader,
    JsonArrayReader,
    JsonlReader,
    ParquetReader,
    XlsxReader,
)
from perf_benchmark.datasets.sampling import SamplingConfig, SamplingService
from perf_benchmark.engine.events import EventPublisher
from perf_benchmark.engine.arrival import HistoricalReplayController, RequestRateController
from perf_benchmark.engine.fixed_concurrency import FixedConcurrencyController
from perf_benchmark.engine.load_engine import LoadEngine
from perf_benchmark.engine.session import (
    AppendActualOutputPolicy,
    ArrivalGapApproximationThinkTime,
    FixedActiveSessionsController,
    FixedThinkTime,
    RecordedCompletionGapThinkTime,
    RecordedContextPolicy,
    SessionRequestRateController,
    WeightedReadyVsNewAdmission,
    ZeroThinkTime,
)
from perf_benchmark.protocols.openai_chat import OpenAIChatClient, OpenAIChatTarget
from perf_benchmark.protocols.openai_vectors import (
    OpenAIEmbeddingClient,
    OpenAIEmbeddingTarget,
    OpenAIRerankClient,
    OpenAIRerankTarget,
)
from perf_benchmark.results.store import SqliteResultStore, TrialSummary


@dataclass(frozen=True, slots=True)
class ApplicationResult:
    run_id: str
    trial_id: str
    summary: TrialSummary
    result_db: Path


async def run_benchmark(config: EffectiveConfig) -> ApplicationResult:
    run_id = config.run_id or uuid.uuid4().hex
    trial_id = f"{run_id}-trial-0001"
    reader = _build_reader(
        config.dataset.format,
        batch_rows=config.dataset.ingest_batch_rows,
    )
    pipeline = DatasetPipeline(
        reader,
        _build_normalizer(config.dataset.adapter),
        _build_dataset_builder(config.dataset),
    )
    prepared = pipeline.prepare(
        config.dataset.path,
        DatasetPrepareConfig(
            work_dir=config.dataset.work_dir,
            memory_budget_mb=config.dataset.memory_budget_mb,
            ingest_batch_rows=config.dataset.ingest_batch_rows,
            ingest_batch_bytes=config.dataset.ingest_batch_bytes,
            cache_policy=config.dataset.cache_policy,
        ),
    )

    store = SqliteResultStore(
        config.output.result_db,
        batch_size=config.output.result_batch_size,
        flush_interval_s=config.output.result_flush_interval_s,
        queue_size=config.output.result_queue_size,
    )
    store.begin_run(
        run_id,
        effective_config=config.redacted_dict(),
        manifest={
            "snapshot_id": prepared.snapshot_id,
            "dataset": prepared.manifest.source_hash,
        },
    )
    selection = SamplingService(config.output.result_db.parent / "selections").apply(
        prepared,
        SamplingConfig(**config.sampling.model_dump()),
        run_id=run_id,
    )
    store.begin_trial(
        trial_id,
        run_id,
        workload_kind=config.workload.kind,
        config=config.workload.model_dump(mode="json"),
    )

    controller = _build_controller(config.workload)
    client = _build_client(
        config.target,
        timeout_s=config.target.timeout_s,
        max_connections=_max_in_flight(config.workload),
    )
    cursor = WorkloadCursor(selection)
    publisher = EventPublisher(store.handle_event)
    engine = LoadEngine(
        client,
        publisher,
        fetch_max_bytes=config.dataset.prefetch_bytes,
    )

    await store.start()
    started_ns = time.monotonic_ns()
    try:
        await engine.run(
            run_id=run_id,
            trial_id=trial_id,
            cursor=cursor,
            controller=controller,
        )
        duration_ns = max(1, time.monotonic_ns() - started_ns)
        await store.close()
        summary = store.finalize_trial(trial_id, duration_ns=duration_ns)
        store.complete_run(run_id)
    except BaseException as error:
        await store.close()
        store.fail_trial(trial_id, error)
        store.fail_run(run_id, error)
        raise
    finally:
        cursor.close()
        await client.close()

    if config.output.console:
        _print_summary(run_id, summary)
    return ApplicationResult(run_id, trial_id, summary, config.output.result_db)


def _print_summary(run_id: str, summary: TrialSummary) -> None:
    print(
        f"run={run_id} total={summary.total} success={summary.succeeded} "
        f"failed={summary.failed} rps={summary.request_throughput:.2f}"
    )


def _build_controller(workload):
    if isinstance(workload, FixedConcurrencyConfig):
        return FixedConcurrencyController(workload.concurrency)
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
        )
    if isinstance(workload, SessionRequestRateConfig):
        think_time, context = _build_session_policies(workload)
        return SessionRequestRateController(
            request_rate=workload.request_rate,
            arrival=workload.arrival,
            burstiness=workload.burstiness,
            seed=workload.seed,
            max_active_sessions=workload.max_active_sessions,
            max_in_flight=workload.max_in_flight_requests,
            think_time=think_time,
            context=context,
            admission=WeightedReadyVsNewAdmission(
                ready_weight=workload.session_admission.ready_weight,
                new_session_weight=workload.session_admission.new_session_weight,
                seed=workload.session_admission.seed,
            ),
        )
    raise TypeError(f"unsupported workload config: {type(workload)!r}")


def _max_in_flight(workload) -> int:
    if isinstance(workload, FixedConcurrencyConfig):
        return workload.concurrency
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


def _build_normalizer(adapter: str):
    normalizers = {
        "openai-messages": OpenAIMessagesNormalizer,
        "openai-embeddings": OpenAIEmbeddingsNormalizer,
        "openai-rerank": OpenAIRerankNormalizer,
    }
    return normalizers[adapter]()


def _build_reader(format: str, *, batch_rows: int):
    readers = {
        "jsonl": JsonlReader,
        "json-array": JsonArrayReader,
        "csv": CsvReader,
        "xlsx": XlsxReader,
    }
    if format == "parquet":
        return ParquetReader(batch_rows=batch_rows)
    return readers[format]()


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
    if target.protocol == "openai-chat":
        return OpenAIChatClient(
            OpenAIChatTarget(stream=target.stream, **common), **options
        )
    if target.protocol == "openai-embeddings":
        return OpenAIEmbeddingClient(OpenAIEmbeddingTarget(**common), **options)
    if target.protocol == "openai-rerank":
        return OpenAIRerankClient(OpenAIRerankTarget(**common), **options)
    raise ValueError(f"unsupported protocol: {target.protocol!r}")


def _build_session_policies(workload):
    if isinstance(workload.think_time, FixedThinkTimeConfig):
        think_time = FixedThinkTime(workload.think_time.seconds)
    elif isinstance(workload.think_time, RecordedCompletionGapThinkTimeConfig):
        think_time = RecordedCompletionGapThinkTime()
    elif isinstance(workload.think_time, ArrivalGapApproximationThinkTimeConfig):
        think_time = ArrivalGapApproximationThinkTime()
    else:
        think_time = ZeroThinkTime()
    context = (
        AppendActualOutputPolicy()
        if isinstance(workload.context, AppendActualOutputContextConfig)
        else RecordedContextPolicy()
    )
    return think_time, context
