from __future__ import annotations

from perf_benchmark.pipeline.contracts import TrialSpec
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.plugins import register_plugin
from perf_benchmark.plugins.scheduler._closed_loop import (
    run_closed_loop,
)


@register_plugin(
    stage="scheduler",
    name="closed-loop",
    description="One bounded fixed-concurrency Trial",
)
class ClosedLoopScheduler:
    async def schedule(self, trials, ctx: StageContext) -> None:
        if "concurrency" not in ctx.settings:
            raise ValueError("concurrency is required")
        concurrency = int(ctx.settings["concurrency"])
        if concurrency <= 0:
            raise ValueError("concurrency must be positive")
        if ctx.cancellation.is_cancelled():
            return
        spec = TrialSpec(
            name=f"concurrency-{concurrency}",
            parameters={"concurrency": concurrency},
        )
        async with trials.open(spec) as execution:
            await run_closed_loop(execution, concurrency, ctx)


__all__ = ["ClosedLoopScheduler"]
