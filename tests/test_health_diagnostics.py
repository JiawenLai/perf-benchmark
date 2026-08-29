from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from perf_benchmark.application.preparation.dataset_preparation import (
    prepare_application_dataset,
    resolve_dataset_preparation_route,
    resolve_dataset_profile_binding,
)
from perf_benchmark.application.observability.client_health import (
    MeasuredResourceObserver,
    ProcessResourceSnapshot,
    capture_process_resources,
    evaluate,
)
from perf_benchmark.application.preparation.selection_assembly import (
    configured_selection_assembly as SelectionAssemblyService,
)
from perf_benchmark.config import (
    DatasetConfig,
)
from perf_benchmark.datasets.selection_config import SelectionConfigModel
from perf_benchmark.results.quality_config import ClientHealthConfig
from perf_benchmark.scheduling.specs import (
    FixedConcurrencyConfig,
)
from perf_benchmark.core.models import FeedPlan
from perf_benchmark.application.preparation.workload_feed import ParquetWorkloadFeed
from perf_benchmark.datasets.preparation.media import MediaLimits


def test_client_health_gates_only_cpu_and_rss_ceilings() -> None:
    health = evaluate(
        ClientHealthConfig(max_cpu_utilization=0.5, max_rss_utilization=0.8),
        process_cpu_utilization=0.6,
        rss_utilization=None,
    )

    assert health["healthy"] is False
    assert health["checks"]["process_cpu_utilization"]["passed"] is False
    assert health["checks"]["rss_utilization"]["passed"] is False
    assert set(health["checks"]) == {"process_cpu_utilization", "rss_utilization"}


def test_client_health_rejects_tool_bottleneck_threshold_fields() -> None:
    with pytest.raises(ValueError, match="max_event_loop_lag_ms"):
        ClientHealthConfig(max_event_loop_lag_ms=10)


def test_omitted_resource_ceilings_leave_client_healthy() -> None:
    health = evaluate(
        ClientHealthConfig(),
        process_cpu_utilization=0.99,
        rss_utilization=0.99,
    )
    assert health["healthy"] is True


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


def test_rss_unavailability_has_an_explicit_health_reason() -> None:
    health = evaluate(
        ClientHealthConfig(max_rss_utilization=0.5),
        unavailable_reasons={"rss_utilization": "memory_limit_unavailable"},
        rss_utilization=None,
    )

    assert health["healthy"] is False
    assert health["checks"]["rss_utilization"]["unavailable_reason"] == "memory_limit_unavailable"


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
