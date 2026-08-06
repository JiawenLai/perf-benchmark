from __future__ import annotations

import asyncio
import json
import sqlite3
import hashlib
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from aiohttp import web

from perf_benchmark.application import run_benchmark
from perf_benchmark.application.provenance import runtime_memory_bounds
from perf_benchmark.application.client_health import (
    MeasuredResourceObserver,
    ProcessResourceSnapshot,
    capture_process_resources,
    evaluate,
)
from perf_benchmark.application.selection_assembly import (
    configured_selection_assembly as SelectionAssemblyService,
)
from perf_benchmark.config import (
    AppendActualOutputContextConfig,
    DatasetConfig,
    EffectiveConfig,
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    ResultsConfig,
    SelectionConfigModel,
    TargetConfig,
    ZeroThinkTimeConfig,
    ClientHealthConfig,
)
from perf_benchmark.datasets.pipeline.builders import (
    ConversationTraceBuilder,
    IndependentRequestBuilder,
)
from perf_benchmark.core.models import FeedPlan
from perf_benchmark.datasets.pipeline.feed import SqliteWorkloadFeed
from perf_benchmark.datasets.adapters.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.io.readers import JsonlReader
from perf_benchmark.results.reports import ReportService
from perf_benchmark.results.formulas import FORMULA_VERSION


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
    assert diagnostics.staging_db_bytes == 0
    assert diagnostics.data_plane == "arrow-record-batch"
    assert diagnostics.prepared_db_bytes > 0
    assert diagnostics.external_sort_duration_s == 0
    assert diagnostics.process_rss_high_water_bytes > 0

    cached = pipeline.prepare(source, prepare_config)
    assert cached.manifest.diagnostics.cache_status == "hit"
    assert cached.manifest.diagnostics.cache_key == prepared.snapshot_id

    selection = SelectionAssemblyService(
        tmp_path / "selections", SelectionConfigModel()
    ).apply(
        prepared,
        run_id="health-run",
    )
    assert selection.manifest.database_bytes > 0
    assert selection.manifest.build_duration_s > 0


def test_client_health_thresholds_are_explicit_and_unavailable_facts_fail() -> None:
    health = evaluate(
        ClientHealthConfig(max_event_loop_lag_ms=10, max_rss_utilization=0.8),
        max_event_loop_lag_ms=11,
        max_dispatch_lag_ms=0,
        process_cpu_utilization=0.2,
        rss_utilization=None,
        result_queue_utilization=0.1,
    )

    assert health["healthy"] is False
    assert health["checks"]["max_event_loop_lag_ms"]["passed"] is False
    assert health["checks"]["rss_utilization"]["passed"] is False
    assert health["checks"]["max_dispatch_lag_ms"]["passed"] is True


def test_extended_client_health_thresholds_are_independent() -> None:
    health = evaluate(
        ClientHealthConfig(
            max_fd_utilization=0.5,
            max_connector_utilization=0.8,
            max_connection_acquisition_wait_ms=20,
            max_feed_starvation_ms=10,
        ),
        fd_utilization=0.4,
        connector_utilization=0.9,
        connection_acquisition_wait_ms=21,
        feed_starvation_ms=5,
    )

    assert health["healthy"] is False
    assert health["checks"]["fd_utilization"]["passed"] is True
    assert health["checks"]["connector_utilization"]["passed"] is False
    assert health["checks"]["connection_acquisition_wait_ms"]["passed"] is False
    assert health["checks"]["feed_starvation_ms"]["passed"] is True


def test_process_fd_snapshot_is_bounded_and_reports_platform_availability() -> None:
    snapshot = capture_process_resources()

    assert snapshot.fd_count is None or snapshot.fd_count > 0
    assert snapshot.fd_limit is None or snapshot.fd_limit >= snapshot.fd_count
    assert snapshot.fd_utilization is None or 0 < snapshot.fd_utilization <= 1


@pytest.mark.asyncio
async def test_measured_resource_observer_retains_transient_fd_peak_and_stops_task() -> None:
    samples = [
        ProcessResourceSnapshot(10, 100),
        ProcessResourceSnapshot(90, 100),
        ProcessResourceSnapshot(20, 100),
    ]

    def capture():
        return samples.pop(0) if len(samples) > 1 else samples[0]

    observer = MeasuredResourceObserver(capture, interval_s=0.001)

    await observer.start()
    await asyncio.sleep(0.003)
    result = await observer.stop()

    assert result["fd_baseline_count"] == 10
    assert result["fd_final_count"] == 20
    assert result["fd_peak_count"] == 90
    assert result["fd_peak_utilization"] == 0.9
    assert observer.task.done()


@pytest.mark.asyncio
async def test_measured_resource_observer_final_capture_does_not_mask_primary_failure() -> None:
    calls = 0

    def capture():
        nonlocal calls
        calls += 1
        if calls > 1:
            raise OSError("final capture failed")
        return ProcessResourceSnapshot(10, 100)

    observer = MeasuredResourceObserver(capture, interval_s=60)
    await observer.start()

    result = await observer.stop()

    assert result["fd_final_count"] == 10
    assert result["fd_unavailable_reason"] == "OSError"
    assert observer.task.done()


def test_fd_unavailability_has_an_explicit_health_reason() -> None:
    health = evaluate(
        ClientHealthConfig(max_fd_utilization=0.5),
        unavailable_reasons={"fd_utilization": "fd_limit_unavailable"},
        fd_utilization=None,
    )

    assert health["healthy"] is False
    assert health["checks"]["fd_utilization"]["unavailable_reason"] == "fd_limit_unavailable"


def test_conversation_manifest_records_external_sort_duration(tmp_path: Path, write_jsonl) -> None:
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


@pytest.mark.asyncio
async def test_feed_reports_prefetch_high_water_and_feeder_wait(
    tmp_path: Path, write_jsonl, openai_rows
) -> None:
    source = write_jsonl("requests.jsonl", openai_rows)
    prepared = _pipeline(IndependentRequestBuilder()).prepare(
        source,
        DatasetPrepareConfig(work_dir=tmp_path / "work"),
    )
    selection = SelectionAssemblyService(
        tmp_path / "selections", SelectionConfigModel()
    ).apply(
        prepared,
        run_id="feed-health",
    )

    feed = SqliteWorkloadFeed(
        selection, FeedPlan(max_units=2, max_bytes=1024 * 1024)
    )
    try:
        units = await feed.fetch_units_async()
        diagnostics = feed.diagnostics
    finally:
        await feed.close()

    assert len(units) == 2
    assert diagnostics.prefetch_units_high_water == 2
    assert diagnostics.prefetch_mb_high_water > 0
    assert diagnostics.feeder_wait_s > 0
    assert diagnostics.feed_starvation_s == 0
    assert diagnostics.feed_starvation_count == 0


def test_append_actual_context_memory_upper_bound_is_computed_before_run(tmp_path: Path) -> None:
    bounds = runtime_memory_bounds(
        DatasetConfig(path=tmp_path / "data.jsonl", normalizer={"kind": "openai-messages"}, work_dir=tmp_path / "work"),
        FixedActiveSessionsConfig(
            active_sessions=3,
            max_in_flight_requests=2,
            think_time=ZeroThinkTimeConfig(),
            context=AppendActualOutputContextConfig(max_mb=2),
        ),
    )

    assert bounds["data_plane_budget_mb"] == 512
    assert bounds["prefetch_mb"] == 64
    assert bounds["active_sessions"] == 3
    assert bounds["per_session_context_mb"] == 2
    assert bounds["active_context_mb"] == 6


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
    tmp_path: Path, write_jsonl, caplog, monkeypatch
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
    api_key = "unique-api-key-must-not-persist"
    metadata_marker = "metadata-marker"
    header_secret = "unique-header-secret-must-not-persist"
    monkeypatch.setenv("PERF_TARGET_API_KEY", api_key)
    async with _chat_server() as base_url:
        result = await run_benchmark(
            EffectiveConfig(
                metadata={
                    "cpu": "test-cpu",
                    "gpu": "test-gpu",
                    "gpu_count": 2,
                    "replica_count": 1,
                    "engine": "vllm",
                    "engine_params": {"marker": metadata_marker},
                    "software_info": {"engine": "vllm", "version": "1.2.3"},
                    "hardware_info": {"gpu": "test-gpu", "gpu_count": 2},
                },
                    target=TargetConfig(
                        base_url=base_url,
                        model="m",
                        protocol={"kind": "openai-chat", "stream": False},
                    extra_headers={"X-Tenant": header_secret},
                ),
                dataset=DatasetConfig(path=source, normalizer={"kind": "openai-messages"}, work_dir=tmp_path / "work"),
                workload=FixedConcurrencyConfig(concurrency=2),
                results=ResultsConfig(database=result_db, reporters=()),
            )
        )

    with sqlite3.connect(result_db) as connection:
        manifest = json.loads(
            connection.execute(
                "SELECT manifest_json FROM runs WHERE run_id=?",
                (result.run_id,),
            ).fetchone()[0]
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
                    "SELECT effective_config_json FROM runs WHERE run_id=?",
                    (result.run_id,),
                ).fetchone()[0]
            ),
            sort_keys=True,
            separators=(",", ":"),
        )

    assert manifest["dataset"]["raw_count"] == 4
    assert manifest["metadata"] == {
        "cpu": "test-cpu",
        "gpu": "test-gpu",
        "gpu_count": 2,
        "replica_count": 1,
        "engine": "vllm",
        "engine_params": {"marker": metadata_marker},
        "software_info": {"engine": "vllm", "version": "1.2.3"},
        "hardware_info": {"gpu": "test-gpu", "gpu_count": 2},
    }
    assert manifest["effective_config"] == json.loads(effective)
    assert manifest["effective_config_hash"] == hashlib.sha256(effective.encode()).hexdigest()
    assert manifest["target_model"] == "m"
    assert manifest["runtime"]["tool_version"]
    assert {"machine", "processor"} <= manifest["runtime"].keys()
    assert manifest["runtime"]["clock_anchor"]["wall_time_ns"] > 0
    assert manifest["runtime"]["clock_anchor"]["monotonic_ns"] > 0
    assert manifest["memory_bounds"] == {
        "data_plane_budget_mb": 512,
        "prefetch_mb": 64,
        "active_sessions": 0,
        "per_session_context_mb": 0,
        "active_context_mb": 0,
    }
    components = manifest["components"]
    assert components["protocol"]["category"] == "protocol-client"
    assert components["protocol"]["name"] == "openai-chat"
    assert components["protocol"]["config"]["implementation"] == "OpenAIChatClient"
    workload_bindings = next(iter(components["workload"].values()))
    assert [item["name"] for item in workload_bindings] == [
        "fixed-concurrency",
        "capacity",
        "always-admit",
        "not-applicable",
        "not-applicable",
        "not-applicable",
        "not-applicable",
    ]
    assert components["request_middleware"] == [
        {
                "name": "request-headers",
                "version": "1",
                "config": {
                    "header_names": ["X-Tenant"],
                    "request_id_header": None,
                },
        },
        {"name": "timeout", "version": "1", "config": {"timeout_s": 21600}},
    ]
    assert len(manifest["component_graph_hash"]) == 64
    assert {item["slot"] for item in manifest["component_graph"]} >= {
        "dataset-reader",
        "record-normalizer",
        "workload-builder",
        "selector",
        "orderer",
        "trial-planner",
        "warmup-planner",
        "workload-controller",
        "protocol-client",
        "request-middleware",
        "response-observer",
    }
    assert all("plugin" in item and "category" not in item for item in manifest["component_graph"])
    assert manifest["phase_order"] == ["warmup", "steady", "drain"]
    assert manifest["dataset"]["diagnostics"]["cache_status"] == "miss"
    selection_manifest = next(iter(manifest["selection"].values()))
    assert selection_manifest["selected_count"] == 4
    assert manifest["result_store"] == {
        "batch_size": 200,
        "flush_interval_s": 0.2,
        "queue_size": 1000,
    }
    assert selection["selection_id"] == selection_manifest["selection_id"]
    assert selection["selected_ids_hash"] == selection_manifest["selected_ids_hash"]
    assert selection["input_condition"] == "none"
    assert selection["output_tokens"] is None
    assert selection["eligible_count"] == 4
    assert selection["required_units"] == 4
    assert selection["allocation_hash"]
    assert selection["warmup"]["rank_start"] == 0
    assert selection["warmup"]["count"] == 1
    assert selection["warmup"]["ids_hash"]
    assert selection["measured"]["rank_start"] == 1
    assert selection["measured"]["count"] == 3
    assert selection["measured"]["ids_hash"]
    assert diagnostics["max_in_flight"] == 2
    assert diagnostics["target_request_rate"] is None
    assert diagnostics["actual_request_rate"] > 0
    assert diagnostics["actual_request_rate"] == diagnostics["admitted_logical_request_rate"]
    assert diagnostics["attempt_send_rate"] == diagnostics["admitted_logical_request_rate"]
    assert diagnostics["prefetch_units_high_water"] == 3
    assert diagnostics["prefetch_mb_high_water"] > 0
    assert diagnostics["feeder_wait_s"] > 0
    assert diagnostics["scheduler_wait_s"] >= 0
    assert diagnostics["max_event_loop_lag_ms"] >= 0
    assert diagnostics["process_cpu_s"] >= 0
    assert diagnostics["process_rss_high_water_bytes"] > 0
    assert diagnostics["dropped_best_effort_events"] == 0
    assert diagnostics["online_metrics"]["requests"] == {
        "total": 3,
        "offered": 3,
        "admitted": 3,
        "succeeded": 3,
        "failed": 0,
        "rejected": 0,
        "expired": 0,
        "attempts": 3,
        "retries": 0,
    }
    assert diagnostics["online_metrics"]["permits"] == {"unmet": 0}
    assert diagnostics["online_metrics"]["formula_version"] == FORMULA_VERSION
    phase_windows = diagnostics["online_metrics"]["phase_windows"]
    assert set(phase_windows) == {"warmup", "steady", "drain"}
    assert (
        phase_windows["warmup"]["started_offset_ns"]
        <= phase_windows["warmup"]["ended_offset_ns"]
        <= phase_windows["steady"]["started_offset_ns"]
        <= phase_windows["steady"]["ended_offset_ns"]
        == phase_windows["drain"]["started_offset_ns"]
        <= phase_windows["drain"]["ended_offset_ns"]
    )
    assert 0 < diagnostics["result_queue_high_water"] <= 1000
    assert not hasattr(result.summary, "process_rss_high_water_bytes")

    report = ReportService(result_db).load_trial(result.trial_id)
    assert report.diagnostics == diagnostics
    output = ReportService(result_db).export(result.trial_id, "html", tmp_path / "report.html")
    rendered = output.read_text(encoding="utf-8")
    assert "Client diagnostics" in rendered
    assert all(
        value in rendered
        for value in (
                "模型服务与环境元信息", "软件信息", "硬件信息", "test-gpu",
            "指标统计摘要", "Median", "P95",
        )
    )
    assert api_key not in effective
    assert header_secret in effective
    assert api_key not in output.read_text(encoding="utf-8")
    assert header_secret in output.read_text(encoding="utf-8")
    assert api_key not in caplog.text
    assert header_secret not in caplog.text
