from __future__ import annotations

from perf_benchmark.pipeline.contracts import TrialSpec
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.plugins import register_plugin
from perf_benchmark.plugins.scheduler._closed_loop import (
    run_closed_loop,
)


@register_plugin(
    stage="scheduler",
    name="sweep-concurrency",
    description="Sequential closed-loop concurrency sweep",
)
class SweepConcurrencyScheduler:
    async def schedule(self, trials, ctx: StageContext) -> None:
        values = ctx.settings.get("concurrencies")
        if not isinstance(values, list) or not values:
            raise ValueError("concurrencies must be a non-empty list")
        if any(
            not isinstance(value, int) or isinstance(value, bool) or value <= 0 for value in values
        ):
            raise ValueError("concurrencies must contain positive integers")
        if len(set(values)) != len(values):
            raise ValueError("concurrencies must not contain duplicates")
        repetitions = ctx.settings.get("repetitions", 1)
        if not isinstance(repetitions, int) or isinstance(repetitions, bool) or repetitions <= 0:
            raise ValueError("repetitions must be a positive integer")
        for concurrency in values:
            for repetition in range(1, repetitions + 1):
                if ctx.cancellation.is_cancelled():
                    return
                point_id = f"concurrency-{concurrency}"
                spec = TrialSpec(
                    name=f"{point_id}-repetition-{repetition}",
                    parameters={
                        "concurrency": concurrency,
                        "repetition": repetition,
                        "expected_repetitions": repetitions,
                        "sweep_point_id": point_id,
                    },
                )
                async with trials.open(spec) as execution:
                    await run_closed_loop(execution, concurrency, ctx)


__all__ = ["SweepConcurrencyScheduler"]
