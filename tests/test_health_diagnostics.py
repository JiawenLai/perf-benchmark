from __future__ import annotations

import json
import sqlite3
import hashlib
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from aiohttp import web

from perf_benchmark.application import run_benchmark
from perf_benchmark.config import (
    DatasetConfig,
    EffectiveConfig,
    FixedConcurrencyConfig,
    OutputConfig,
    TargetConfig,
)
from perf_benchmark.datasets.builders import (
    ConversationTraceBuilder,
    IndependentRequestBuilder,
)
from perf_benchmark.datasets.cursor import WorkloadCursor
from perf_benchmark.datasets.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.readers import JsonlReader
from perf_benchmark.datasets.sampling import SamplingConfig, SamplingService
from perf_benchmark.results.reports import ReportService
from perf_benchmark.results.schema import CURRENT_SCHEMA_VERSION


def _pipeline(builder) -> DatasetPipeline:
    return DatasetPipeline(JsonlReader(), OpenAIMessagesNormalizer(), builder)


def test_dataset_and_selection_manifests_record_bounded_health_facts(
    tmp_path: Path, write_jsonl, openai_rows
) -> None:
    source = write_jsonl("requests.jsonl", openai_rows)
    pipeline = _pipeline(IndependentRequestBuilder())
    prepare_config = DatasetPrepareConfig(
        work_dir=tmp_path / "work",
        ingest_batch_rows=2,
        ingest_batch_bytes=1024,
    )

    prepared = pipeline.prepare(source, prepare_config)
    diagnostics = prepared.manifest.diagnostics

    assert diagnostics.cache_status == "miss"
    assert diagnostics.cache_key == prepared.snapshot_id
    assert diagnostics.ingest_duration_s > 0
    assert diagnostics.ingest_rows_per_s > 0
    assert diagnostics.ingest_bytes_per_s > 0
    assert diagnostics.staging_db_bytes > 0
    assert diagnostics.prepared_db_bytes > 0
    assert diagnostics.external_sort_duration_s == 0
    assert diagnostics.process_rss_high_water_bytes > 0

    cached = pipeline.prepare(source, prepare_config)
    assert cached.manifest.diagnostics.cache_status == "hit"
    assert cached.manifest.diagnostics.cache_key == prepared.snapshot_id

    selection = SamplingService(tmp_path / "selections").apply(
        prepared,
        SamplingConfig(selector="all", orderer="preserve"),
        run_id="health-run",
    )
    assert selection.manifest.database_bytes > 0
    assert selection.manifest.build_duration_s > 0


def test_conversation_manifest_records_external_sort_duration(
    tmp_path: Path, write_jsonl
) -> None:
    source = write_jsonl(
        "conversations.jsonl",
        [
            {
                "id": str(index),
                "conversation_id": "conversation",
                "created": 10 - index,
                "messages": [{"role": "user", "content": str(index)}],
            }
            for index in range(5)
        ],
    )

    prepared = _pipeline(ConversationTraceBuilder()).prepare(
        source,
        DatasetPrepareConfig(work_dir=tmp_path / "work"),
    )

    assert prepared.manifest.diagnostics.external_sort_duration_s > 0


def test_cursor_reports_prefetch_high_water_and_feeder_wait(
    tmp_path: Path, write_jsonl, openai_rows
) -> None:
    source = write_jsonl("requests.jsonl", openai_rows)
    prepared = _pipeline(IndependentRequestBuilder()).prepare(
        source,
        DatasetPrepareConfig(work_dir=tmp_path / "work"),
    )
    selection = SamplingService(tmp_path / "selections").apply(
        prepared,
        SamplingConfig(),
        run_id="cursor-health",
    )

    with WorkloadCursor(selection) as cursor:
        units = cursor.fetch_units(max_units=2, max_bytes=1024 * 1024)
        diagnostics = cursor.diagnostics

    assert len(units) == 2
    assert diagnostics.prefetch_units_high_water == 2
    assert diagnostics.prefetch_bytes_high_water > 0
    assert diagnostics.feeder_wait_s > 0


@asynccontextmanager
async def _chat_server():
    async def handler(_request: web.Request):
        return web.json_response(
            {
                "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                "usage": {"prompt_tokens": 2, "completion_tokens": 1},
            }
        )

    app = web.Application()
    app.router.add_post("/v1/chat/completions", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_application_persists_client_diagnostics_outside_metric_summary(
    tmp_path: Path, write_jsonl
) -> None:
    source = write_jsonl(
        "requests.jsonl",
        [
            {
                "id": f"request-{index}",
                "messages": [{"role": "user", "content": str(index)}],
            }
            for index in range(4)
        ],
    )
    result_db = tmp_path / "results.db"
    async with _chat_server() as base_url:
        result = await run_benchmark(
            EffectiveConfig(
                run_id="diagnostics-run",
                metadata={"case_id": "health", "owner": "qa"},
                target=TargetConfig(base_url=base_url, model="m", stream=False),
                dataset=DatasetConfig(path=source, work_dir=tmp_path / "work"),
                workload=FixedConcurrencyConfig(concurrency=2),
                output=OutputConfig(result_db=result_db, console=False),
            )
        )

    with sqlite3.connect(result_db) as connection:
        manifest = json.loads(
            connection.execute("SELECT manifest_json FROM runs").fetchone()[0]
        )
        diagnostics = json.loads(
            connection.execute(
                "SELECT diagnostics_json FROM trials WHERE trial_id=?",
                (result.trial_id,),
            ).fetchone()[0]
        )
        selection = json.loads(
            connection.execute(
                "SELECT selection_manifest_json FROM trials WHERE trial_id=?",
                (result.trial_id,),
            ).fetchone()[0]
        )
        effective = json.dumps(
            json.loads(
                connection.execute(
                    "SELECT effective_config_json FROM runs"
                ).fetchone()[0]
            ),
            sort_keys=True,
            separators=(",", ":"),
        )

    assert manifest["dataset"]["raw_count"] == 4
    assert manifest["metadata"] == {"case_id": "health", "owner": "qa"}
    assert manifest["effective_config_hash"] == hashlib.sha256(effective.encode()).hexdigest()
    assert manifest["runtime"]["tool_version"]
    assert manifest["components"] == {
        "protocol": {"name": "openai-chat", "implementation": "OpenAIChatClient", "version": "1"},
        "controllers": [{"name": "fixed-concurrency", "version": "1"}],
        "request_middleware": [
            {"name": "request-headers", "version": "1", "config": {
                "header_names": [], "request_id_header": None,
            }},
            {"name": "timeout", "version": "1", "config": {"timeout_s": 21600}},
        ],
        "event_subscribers": [
            {"name": "online-metrics", "version": "1", "critical": True,
             "delivery": "synchronous"},
            {"name": "sqlite-result-store", "version": CURRENT_SCHEMA_VERSION,
             "critical": True, "delivery": "bounded-backpressure"},
        ],
    }
    assert manifest["phase_order"] == ["steady", "drain"]
    assert manifest["dataset"]["diagnostics"]["cache_status"] == "miss"
    assert manifest["selection"]["selected_count"] == 4
    assert manifest["result_store"] == {
        "batch_size": 200,
        "flush_interval_s": 0.2,
        "queue_size": 1000,
    }
    assert selection == {
        "selection_id": manifest["selection"]["selection_id"],
        "selected_ids_hash": manifest["selection"]["selected_ids_hash"],
        "rank_start": 0,
        "rank_count": 4,
        "length_pair": None,
    }
    assert diagnostics["max_in_flight"] == 2
    assert diagnostics["prefetch_units_high_water"] == 2
    assert diagnostics["prefetch_bytes_high_water"] > 0
    assert diagnostics["feeder_wait_s"] > 0
    assert diagnostics["scheduler_wait_s"] >= 0
    assert diagnostics["max_event_loop_lag_ms"] >= 0
    assert diagnostics["process_rss_high_water_bytes"] > 0
    assert diagnostics["online_metrics"]["requests"] == {
        "total": 4, "succeeded": 4, "failed": 0,
    }
    assert diagnostics["online_metrics"]["formula_version"] == "1"
    assert 0 < diagnostics["result_queue_high_water"] <= 1000
    assert not hasattr(result.summary, "process_rss_high_water_bytes")

    report = ReportService(result_db)._load_trial(result.trial_id)
    assert report.diagnostics == diagnostics
    output = ReportService(result_db).export(
        result.trial_id, "html", tmp_path / "report.html"
    )
    assert "Client diagnostics" in output.read_text(encoding="utf-8")
