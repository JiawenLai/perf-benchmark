from __future__ import annotations

import asyncio
import logging
import os
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from perf_benchmark.application.observability.telemetry import (
    OnlineObservationTracker,
    SystemTelemetrySampler,
    TelemetryCollector,
    TelemetrySample,
)
from perf_benchmark.plugins.observation.prometheus_telemetry.sink import PrometheusTelemetrySink
from perf_benchmark.core.events import (
    EventEnvelope,
    QueueSampled,
    RequestCancelled,
    RequestScheduled,
    RequestStarted,
    RunPhase,
)
from perf_benchmark.results.quality_config import ClientHealthConfig


class Sampler:
    def provenance(self):
        return {"tool_version": "test-1", "hardware_identity": "host-a"}

    def sample(self):
        return {
            "cpu_utilization_percent": 42.0,
            "process_cpu_percent": 18.0,
            "process_rss_bytes": 2048.0,
            "memory_used_bytes": 10.0,
        }


class SlowSink:
    dropped = 0

    async def publish(self, sample):
        await asyncio.sleep(0.01)

    async def close(self):
        return None


@pytest.mark.asyncio
async def test_collector_associates_window_and_publishes_without_blocking() -> None:
    sink = PrometheusTelemetrySink()
    collector = TelemetryCollector(
        Sampler(), (sink,), interval_s=0.001, queue_size=2, downsample_factor=2
    )
    window = await collector.start(run_id="run-1", trial_id="trial-1", start_ns=10)
    await asyncio.sleep(0.01)
    stats = await collector.stop(end_ns=100)
    assert window.run_id == "run-1"
    assert stats.sampled > 0
    assert stats.downsampled > 0
    assert stats.delivered == stats.sampled - stats.downsampled
    output = sink.render()
    assert 'run_id="run-1",trial_id="trial-1"' in output
    assert "perf_benchmark_telemetry_samples_total" in output
    assert "process_rss_bytes" in output or "process_rss_bytes" in output.replace(
        "perf_benchmark_telemetry_", ""
    )
    assert collector.provenance["tool_version"] == "test-1"
    assert collector.latest_sample is not None
    assert collector.latest_sample.values["process_rss_bytes"] == 2048.0


@pytest.mark.asyncio
async def test_collector_logs_lifecycle_summary(caplog) -> None:
    collector = TelemetryCollector(Sampler(), interval_s=0.001, isolate=False)
    with caplog.at_level(logging.INFO):
        await collector.start(run_id="run-log", trial_id="trial-log")
        await asyncio.sleep(0.005)
        await collector.stop()
    messages = tuple(record.getMessage() for record in caplog.records)
    assert any("telemetry_started run_id=run-log trial_id=trial-log" in item for item in messages)
    assert any("telemetry_stopped run_id=run-log trial_id=trial-log" in item for item in messages)


def test_sample_rejects_outside_time_window() -> None:
    with pytest.raises(ValueError, match="outside"):
        TelemetrySample("run", "trial", 11, {"cpu": 1}, 10, 10)


def test_telemetry_sampler_and_sink_are_directly_constructible() -> None:
    sample = SystemTelemetrySampler().sample()
    assert isinstance(sample, dict)
    assert sample["process_rss_bytes"] > 0
    assert "perf_benchmark_telemetry_samples_total" in PrometheusTelemetrySink().render()


@pytest.mark.asyncio
async def test_slow_sink_causes_visible_bounded_queue_loss() -> None:
    collector = TelemetryCollector(Sampler(), (SlowSink(),), interval_s=0.001, queue_size=1)
    await collector.start(run_id="run", trial_id="trial")
    await asyncio.sleep(0.025)
    stats = await collector.stop()
    assert stats.dropped > 0
    assert stats.delivered < stats.sampled


@pytest.mark.asyncio
async def test_measured_collector_exposes_process_series_via_prometheus_sink() -> None:
    sink = PrometheusTelemetrySink()
    collector = TelemetryCollector(Sampler(), (sink,), interval_s=0.001)
    await collector.start(run_id="run-obs", trial_id="trial-obs")
    await asyncio.sleep(0.01)
    await collector.stop()
    rendered = sink.render()
    assert 'run_id="run-obs",trial_id="trial-obs"' in rendered
    assert "perf_benchmark_telemetry_process_rss_bytes" in rendered
    assert "perf_benchmark_telemetry_process_cpu_percent" in rendered


def _envelope(payload, *, offset_ns=0) -> EventEnvelope:
    return EventEnvelope(
        event_id="e1",
        sequence=0,
        schema_version=1,
        run_id="run-1",
        trial_id="trial-1",
        phase=RunPhase.STEADY,
        wall_time=datetime.now(timezone.utc),
        monotonic_offset_ns=offset_ns,
        payload=payload,
    )


def _tracker(*, collector=None, max_in_flight=1):
    return OnlineObservationTracker(
        run_id="run-1",
        trial_id="trial-1",
        health_config=ClientHealthConfig(),
        max_in_flight=max_in_flight,
        collector=collector,
        ingestion=SimpleNamespace(patch_running_trial_diagnostics=lambda *_: None),
        interval_s=0.05,
        initial_phase="measured",
    )


@pytest.mark.asyncio
async def test_online_observation_tracker_builds_measured_envelope() -> None:
    sink = PrometheusTelemetrySink()
    collector = TelemetryCollector(Sampler(), (sink,), interval_s=0.001)
    tracker = _tracker(collector=collector, max_in_flight=4)
    await collector.start(run_id="run-1", trial_id="trial-1")
    await asyncio.sleep(0.01)
    tracker.offer(_envelope(QueueSampled(0, 0, 0, 2)))
    tracker.offer(_envelope(RequestStarted("r1")))
    observation = await tracker.snapshot()
    await collector.stop()
    assert observation.phase == "measured"
    assert observation.in_flight == 2
    assert observation.max_in_flight == 4
    assert observation.process_rss_bytes == 2048.0
    assert observation.client_healthy is not None
    assert "process_rss_bytes" not in observation.unavailable


@pytest.mark.asyncio
async def test_request_started_counts_in_flight_without_queue_sample() -> None:
    tracker = _tracker(max_in_flight=1)
    tracker.offer(_envelope(RequestScheduled("r1", "source"), offset_ns=10))
    tracker.offer(_envelope(RequestStarted("r1"), offset_ns=12_000_010))
    observation = await tracker.snapshot()
    assert observation.in_flight == 1
    assert observation.dispatch_lag_ms == 12.0
    tracker.offer(_envelope(RequestCancelled("r1", None)))
    observation = await tracker.snapshot()
    assert observation.in_flight == 0


@pytest.mark.asyncio
async def test_zero_rss_sample_is_unavailable() -> None:
    collector = SimpleNamespace(
        latest_sample=SimpleNamespace(
            values={"process_rss_bytes": 0.0, "process_cpu_percent": 3.0}
        )
    )
    observation = await _tracker(collector=collector).snapshot()
    assert observation.process_rss_bytes is None
    assert observation.unavailable["process_rss_bytes"] == "host_telemetry_unavailable"
    assert observation.process_cpu_percent == 3.0


@pytest.mark.asyncio
async def test_host_telemetry_collector_runs_in_sidecar_process() -> None:
    collector = TelemetryCollector(SystemTelemetrySampler(), interval_s=0.05)
    assert collector.isolate is True
    await collector.start(run_id="run-iso", trial_id="trial-iso")
    try:
        deadline = time.monotonic() + 2.0
        while collector.latest_sample is None and time.monotonic() < deadline:
            await asyncio.sleep(0.05)
        assert collector.provenance["isolation"] == "process"
        assert collector.provenance["sidecar_pid"] not in {None, os.getpid()}
        assert collector.latest_sample is not None
        assert collector.latest_sample.values["process_rss_bytes"] > 0
        assert "process_cpu_percent" in collector.latest_sample.values
    finally:
        await collector.stop()
