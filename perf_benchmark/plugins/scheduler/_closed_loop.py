from __future__ import annotations

import asyncio

from perf_benchmark.core.lifecycle import (
    SCHEDULER_QUEUE_CHANGED,
    SCHEDULER_WORKER_STARTED,
    SCHEDULER_WORKER_STOPPED,
)

_STOP = object()


async def run_closed_loop(execution, concurrency: int, ctx) -> None:
    queue: asyncio.Queue = asyncio.Queue(maxsize=concurrency)
    trial = execution.trial
    initial_ready = asyncio.Event()

    async def produce() -> None:
        try:
            async for session in execution.sessions:
                if ctx.run.cancellation.is_cancelled():
                    break
                await queue.put(session)
                if queue.qsize() >= concurrency:
                    initial_ready.set()
                await ctx.run.events.emit(
                    SCHEDULER_QUEUE_CHANGED,
                    stage="scheduler",
                    trial_id=trial.id,
                    session_id=session.id,
                    data={"depth": queue.qsize()},
                )
        finally:
            try:
                close = getattr(execution.sessions, "aclose", None)
                if close is not None:
                    await close()
            finally:
                initial_ready.set()
                for _ in range(concurrency):
                    await queue.put(_STOP)

    async def worker(worker_id: int) -> None:
        await ctx.run.events.emit(
            SCHEDULER_WORKER_STARTED,
            stage="scheduler",
            trial_id=trial.id,
            data={"worker": worker_id},
        )
        try:
            while True:
                item = await queue.get()
                try:
                    if item is _STOP:
                        return
                    if ctx.run.cancellation.is_cancelled():
                        await execution.runner.cancel(
                            item,
                            ctx.run.cancellation.reason,
                        )
                    else:
                        await execution.runner.run(item)
                finally:
                    queue.task_done()
        finally:
            await ctx.run.events.emit(
                SCHEDULER_WORKER_STOPPED,
                stage="scheduler",
                trial_id=trial.id,
                data={"worker": worker_id},
            )

    producer = asyncio.create_task(produce())
    await initial_ready.wait()
    tasks = [producer]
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


__all__ = ["run_closed_loop"]
