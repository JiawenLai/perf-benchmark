from __future__ import annotations

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.plugins.builtin.metrics.standard.runtime import (
    StandardMetricsCollector,
    StandardMetricsRuntime,
)


class StandardMetrics:
    async def bind(
        self,
        run: Run,
        ctx: StageContext,
    ) -> StandardMetricsRuntime:
        del run
        runtime = StandardMetricsRuntime(ctx)
        await runtime.start()
        return runtime


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "standard",
        "metrics",
        StandardMetrics,
        "5",
        "Run-level five-window metrics and repetition aggregates",
    ))


__all__ = [
    "StandardMetrics",
    "StandardMetricsCollector",
    "StandardMetricsRuntime",
    "register",
]
