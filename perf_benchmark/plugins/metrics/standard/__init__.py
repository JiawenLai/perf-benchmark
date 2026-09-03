from __future__ import annotations

from perf_benchmark.pipeline.contracts import MetricsPlugin

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.contracts import ResultPublisher
from perf_benchmark.plugins import register_plugin
from perf_benchmark.plugins.metrics.standard.runtime import (
    StandardMetricsCollector,
    StandardMetricsRuntime,
)


@register_plugin(
    stage="metrics",
    name="standard",
    description="Run-level five-window metrics and repetition aggregates",
)
class StandardMetrics(MetricsPlugin):
    async def bind(
        self,
        run: Run,
        ctx: StageContext,
        *,
        publish_results: ResultPublisher,
    ) -> StandardMetricsRuntime:
        del run
        runtime = StandardMetricsRuntime(ctx, publish_results)
        await runtime.start()
        return runtime


__all__ = [
    "StandardMetrics",
    "StandardMetricsCollector",
    "StandardMetricsRuntime",
]
