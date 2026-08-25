from __future__ import annotations

import asyncio

import pytest

from perf_benchmark.application.telemetry import (
    PrometheusTelemetrySink,
    SystemTelemetrySampler,
    TelemetryCollector,
    TelemetrySample,
)


class Sampler:
    def provenance(self):
        return {"tool_version": "test-1", "hardware_identity": "host-a"}

    def sample(self):
        return {"cpu_utilization_percent": 42.0, "memory_used_bytes": 10.0}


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
    assert collector.provenance["tool_version"] == "test-1"


def test_sample_rejects_outside_time_window() -> None:
    with pytest.raises(ValueError, match="outside"):
        TelemetrySample("run", "trial", 11, {"cpu": 1}, 10, 10)


def test_telemetry_sampler_and_sink_are_directly_constructible() -> None:
    assert isinstance(SystemTelemetrySampler().sample(), dict)
    assert "perf_benchmark_telemetry_samples_total" in PrometheusTelemetrySink().render()


@pytest.mark.asyncio
async def test_slow_sink_causes_visible_bounded_queue_loss() -> None:
    collector = TelemetryCollector(Sampler(), (SlowSink(),), interval_s=0.001, queue_size=1)
    await collector.start(run_id="run", trial_id="trial")
    await asyncio.sleep(0.025)
    stats = await collector.stop()
    assert stats.dropped > 0
    assert stats.delivered < stats.sampled
