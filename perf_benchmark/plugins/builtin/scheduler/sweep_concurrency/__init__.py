from __future__ import annotations

from perf_benchmark.pipeline.contracts import TrialSpec
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.plugins.builtin.scheduler._closed_loop import (
    run_closed_loop,
)


class SweepConcurrencyScheduler:
    async def schedule(self, trials, ctx: StageContext) -> None:
        values = ctx.settings.get("concurrencies")
        if not isinstance(values, list) or not values:
            raise ValueError("concurrencies must be a non-empty list")
        if any(
            not isinstance(value, int)
            or isinstance(value, bool)
            or value <= 0
            for value in values
        ):
            raise ValueError("concurrencies must contain positive integers")
        if len(set(values)) != len(values):
            raise ValueError("concurrencies must not contain duplicates")
        repetitions = ctx.settings.get("repetitions", 1)
        if (
            not isinstance(repetitions, int)
            or isinstance(repetitions, bool)
            or repetitions <= 0
        ):
            raise ValueError("repetitions must be a positive integer")
        for concurrency in values:
            for repetition in range(1, repetitions + 1):
                if ctx.run.cancellation.is_cancelled():
                    return
                point_id = f"concurrency-{concurrency}"
                spec = TrialSpec(
                    name=f"{point_id}-repetition-{repetition}",
                    parameters={
                        "concurrency": concurrency,
                        "repetition": repetition,
                        "sweep_point_id": point_id,
                    },
                )
                async with trials.open(spec) as execution:
                    await run_closed_loop(execution, concurrency, ctx)


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "sweep-concurrency",
        "scheduler",
        SweepConcurrencyScheduler,
        "1",
        "Sequential closed-loop concurrency sweep",
    ))


__all__ = ["SweepConcurrencyScheduler", "register"]
