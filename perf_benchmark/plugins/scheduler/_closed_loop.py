from __future__ import annotations

import asyncio

from perf_benchmark.pipeline.resources import finish_task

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
                if ctx.cancellation.is_cancelled():
                    break
                await queue.put(session)
                if queue.qsize() >= concurrency:
                    initial_ready.set()
                await ctx.events.emit(
                    SCHEDULER_QUEUE_CHANGED,
                    stage="scheduler",
                    trial_id=trial.id,
                    session_id=session.id,
                    data={"depth": queue.qsize()},
                )
        finally:
            initial_ready.set()
        # On failure gather cancels the workers; no consumer can drain sentinels.
        for _ in range(concurrency):
            await queue.put(_STOP)

    async def worker(worker_id: int) -> None:
        await ctx.events.emit(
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
                    if ctx.cancellation.is_cancelled():
                        await execution.runner.cancel(
                            item,
                            ctx.cancellation.reason,
                        )
                    else:
                        await execution.runner.run(item)
                finally:
                    queue.task_done()
        finally:
            await ctx.events.emit(
                SCHEDULER_WORKER_STOPPED,
                stage="scheduler",
                trial_id=trial.id,
                data={"worker": worker_id},
            )

    producer = asyncio.create_task(produce())
    tasks = [producer]
    try:
        await initial_ready.wait()
        tasks.extend(asyncio.create_task(worker(index + 1)) for index in range(concurrency))
        await asyncio.gather(*tasks)
    except BaseException as error:
        async def drain():
            for task in tasks:
                if not task.done() and not task.cancelling():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

        try:
            await finish_task(asyncio.create_task(drain()))
        except BaseException as exc:
            if exc is not error:
                error.add_note(f"scheduler drain: {type(exc).__name__}: {exc}")
        raise


__all__ = ["run_closed_loop"]
