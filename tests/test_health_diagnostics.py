from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from perf_benchmark.application.dataset_preparation import (
    prepare_application_dataset,
    resolve_dataset_preparation_route,
    resolve_dataset_profile_binding,
)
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
    DatasetConfig,
)
from perf_benchmark.datasets.selection_config import SelectionConfigModel
from perf_benchmark.results.quality_config import ClientHealthConfig
from perf_benchmark.scheduling.models import (
    AppendActualOutputContextConfig,
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    ZeroThinkTimeConfig,
)
from perf_benchmark.core.models import FeedPlan
from perf_benchmark.datasets.pipeline.feed import ParquetWorkloadFeed
from perf_benchmark.datasets.pipeline.media import MediaLimits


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


@pytest.mark.asyncio
async def test_feed_reports_prefetch_high_water_and_feeder_wait(
    tmp_path: Path, write_jsonl, openai_rows
) -> None:
    source = write_jsonl("requests.jsonl", openai_rows)
    dataset = DatasetConfig(
        path=source,
        profile="openai-messages",
        work_dir=tmp_path / "work",
    )
    workload = FixedConcurrencyConfig(concurrency=1)
    binding = resolve_dataset_profile_binding(dataset)
    prepared = prepare_application_dataset(
        dataset,
        workload,
        global_seed=2024,
        route=resolve_dataset_preparation_route(
            dataset, workload, profile_binding=binding
        ),
    )
    selection_service = SelectionAssemblyService(
        tmp_path / "selections", SelectionConfigModel(), media_limits=MediaLimits()
    )
    selection = selection_service.materialize(
        prepared,
        selection_service.select(prepared, run_id="feed-health"),
    )

    feed = ParquetWorkloadFeed(
        selection.prepared_workload, FeedPlan(max_units=2, max_bytes=1024 * 1024)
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
        DatasetConfig(path=tmp_path / "data.jsonl", profile="openai-messages", work_dir=tmp_path / "work"),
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
