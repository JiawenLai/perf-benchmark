"""prometheus-telemetry Plugin owns PrometheusTelemetrySink (TDD seam)."""

from __future__ import annotations

def test_prometheus_telemetry_sink_renders_series() -> None:
    from perf_benchmark.application.observability.telemetry import TelemetrySample
    from perf_benchmark.plugins.observation.prometheus_telemetry.sink import (
        PrometheusTelemetrySink,
    )

    sink = PrometheusTelemetrySink(max_series=8)

    async def _publish() -> None:
        await sink.publish(
            TelemetrySample(
                "run-1",
                "trial-1",
                20,
                {"cpu_utilization_percent": 12.5},
                10,
            )
        )

    import asyncio

    asyncio.run(_publish())
    text = sink.render()
    assert "perf_benchmark_telemetry_samples_total 1" in text
    assert "cpu_utilization_percent" in text
