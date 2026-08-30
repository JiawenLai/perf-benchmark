from __future__ import annotations

import asyncio

from perf_benchmark.core.lifecycle import (
    SCHEDULER_QUEUE_CHANGED,
    SCHEDULER_WORKER_STARTED,
    SCHEDULER_WORKER_STOPPED,
)
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry

_STOP = object()


class ClosedLoopScheduler:
    async def schedule(self, sessions, runner, ctx: StageContext) -> None:
        if "concurrency" not in ctx.settings:
            raise ValueError("concurrency is required")
        concurrency = int(ctx.settings["concurrency"])
        if concurrency <= 0:
            raise ValueError("concurrency must be positive")
        ctx.run.trial.measurements["target_concurrency"] = concurrency
        queue: asyncio.Queue = asyncio.Queue(maxsize=2 * concurrency)

        async def produce() -> None:
            try:
                async for session in sessions:
                    if ctx.run.cancellation.is_cancelled():
                        break
                    await queue.put(session)
                    await ctx.run.events.emit(
                        SCHEDULER_QUEUE_CHANGED,
                        stage="scheduler",
                        trial_id=ctx.run.trial.id,
                        session_id=session.id,
                        data={"depth": queue.qsize()},
                    )
            finally:
                for _ in range(concurrency):
                    await queue.put(_STOP)

        async def worker(worker_id: int) -> None:
            await ctx.run.events.emit(
                SCHEDULER_WORKER_STARTED,
                stage="scheduler",
                trial_id=ctx.run.trial.id,
                data={"worker": worker_id},
            )
            try:
                while True:
                    item = await queue.get()
                    try:
                        if item is _STOP:
                            return
                        if ctx.run.cancellation.is_cancelled():
                            await runner.cancel(
                                item, ctx.run.cancellation.reason
                            )
                        else:
                            await runner.run(item)
                    finally:
                        queue.task_done()
            finally:
                await ctx.run.events.emit(
                    SCHEDULER_WORKER_STOPPED,
                    stage="scheduler",
                    trial_id=ctx.run.trial.id,
                    data={"worker": worker_id},
                )

        tasks = [asyncio.create_task(produce())]
        tasks.extend(
            asyncio.create_task(worker(index + 1))
            for index in range(concurrency)
        )
        try:
            await asyncio.gather(*tasks)
        except BaseException:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "closed-loop",
        "scheduler",
        ClosedLoopScheduler,
        "3",
        "Bounded fixed-concurrency Session admission scheduler",
    ))


__all__ = ["ClosedLoopScheduler", "register"]
