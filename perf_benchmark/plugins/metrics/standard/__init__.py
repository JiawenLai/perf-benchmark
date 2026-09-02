from __future__ import annotations

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.contracts import ResultPublisher
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.plugins.metrics.standard.runtime import (
    StandardMetricsCollector,
    StandardMetricsRuntime,
)


class StandardMetrics:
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


def register(registry: StageRegistry) -> None:
    registry.register(
        PluginSpec(
            "standard",
            "metrics",
            StandardMetrics,
            "Run-level five-window metrics and repetition aggregates",
        )
    )


__all__ = [
    "StandardMetrics",
    "StandardMetricsCollector",
    "StandardMetricsRuntime",
    "register",
]
