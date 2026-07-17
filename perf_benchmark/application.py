from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from perf_benchmark.config import EffectiveConfig
from perf_benchmark.core.events import EventEnvelope
from perf_benchmark.datasets.builders import IndependentRequestBuilder
from perf_benchmark.datasets.cursor import WorkloadCursor
from perf_benchmark.datasets.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.readers import JsonArrayReader, JsonlReader
from perf_benchmark.datasets.sampling import SamplingConfig, SamplingService
from perf_benchmark.engine.events import EventPublisher
from perf_benchmark.engine.fixed_concurrency import FixedConcurrencyController
from perf_benchmark.engine.load_engine import LoadEngine
from perf_benchmark.protocols.openai_chat import OpenAIChatClient, OpenAIChatTarget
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
    reader = JsonlReader() if config.dataset.format == "jsonl" else JsonArrayReader()
    pipeline = DatasetPipeline(
        reader,
        OpenAIMessagesNormalizer(),
        IndependentRequestBuilder(),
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

    target = OpenAIChatTarget(
        base_url=config.target.base_url,
        endpoint=config.target.endpoint,
        model=config.target.model,
        api_key=config.target.api_key.get_secret_value(),
        stream=config.target.stream,
        extra_headers=config.target.extra_headers,
        extra_body=config.target.extra_body,
    )
    client = OpenAIChatClient(
        target,
        timeout_s=config.target.timeout_s,
        max_connections=config.workload.concurrency,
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
            controller=FixedConcurrencyController(config.workload.concurrency),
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

