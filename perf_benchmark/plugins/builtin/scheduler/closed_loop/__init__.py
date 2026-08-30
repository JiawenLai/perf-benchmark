from __future__ import annotations

from perf_benchmark.pipeline.contracts import TrialSpec
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.plugins.builtin.scheduler._closed_loop import (
    run_closed_loop,
)


class ClosedLoopScheduler:
    async def schedule(self, trials, ctx: StageContext) -> None:
        if "concurrency" not in ctx.settings:
            raise ValueError("concurrency is required")
        concurrency = int(ctx.settings["concurrency"])
        if concurrency <= 0:
            raise ValueError("concurrency must be positive")
        if ctx.run.cancellation.is_cancelled():
            return
        spec = TrialSpec(
            name=f"concurrency-{concurrency}",
            parameters={"concurrency": concurrency},
        )
        async with trials.open(spec) as execution:
            await run_closed_loop(execution, concurrency, ctx)


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "closed-loop",
        "scheduler",
        ClosedLoopScheduler,
        "4",
        "One bounded fixed-concurrency Trial",
    ))


__all__ = ["ClosedLoopScheduler", "register"]
