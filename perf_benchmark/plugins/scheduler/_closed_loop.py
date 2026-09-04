from __future__ import annotations

import asyncio
import math

from perf_benchmark.pipeline.contracts.stages import SchedulerPlugin, TrialSpec
from perf_benchmark.runtime.attempt import AttemptPlan, NextTurn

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


def validate_scheduler_settings(settings):
    retry = settings.get("retry", {})
    attempts, delay = retry.get("max_attempts", 1), retry.get("delay_s", 0.2)
    if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts <= 0:
        raise ValueError("retry.max_attempts must be a positive integer")
    if (
        isinstance(delay, bool)
        or not isinstance(delay, (float, int))
        or not math.isfinite(delay)
        or delay < 0
    ):
        raise ValueError("retry.delay_s must be finite and nonnegative")
    AttemptPlan(**settings.get("control", {}))
    for name in ("continue_on_cancel", "retain_partial"):
        if name in settings and not isinstance(settings[name], bool):
            raise ValueError(f"{name} must be a boolean")
    return settings


class SessionScheduler(SchedulerPlugin):
    def trial_specs(self, ctx):
        concurrency = ctx.settings.get("concurrency")
        if isinstance(concurrency, bool) or not isinstance(concurrency, int) or concurrency <= 0:
            raise ValueError("concurrency must be a positive integer")
        yield TrialSpec(f"concurrency-{concurrency}", {"concurrency": concurrency})

    async def schedule(self, trials, ctx):
        validate_scheduler_settings(ctx.settings)
        for spec in self.trial_specs(ctx):
            if ctx.cancellation.is_cancelled():
                return
            async with trials.open(spec, policy=self) as execution:
                await run_closed_loop(execution, spec.parameters["concurrency"], ctx)

    async def admit_session(self, session, ctx):
        pass

    async def admit_attempt(self, turn, attempt, ctx):
        pass

    def plan_attempt(self, turn, attempt, ctx):
        return AttemptPlan(**ctx.settings.get("control", {}))

    def retry_delay(self, result, ctx):
        retry = ctx.settings.get("retry", {})
        attempts, delay = retry.get("max_attempts", 1), retry.get("delay_s", 0.2)
        return (
            delay
            if result.status == "failed"
            and result.retryable
            and result.recoverable
            and result.attempt < attempts
            else None
        )

    def next_turn(self, turn, result, ctx):
        proceed = result.status == "succeeded" or (
            result.status == "cancelled" and ctx.settings.get("continue_on_cancel", False)
        )
        return NextTurn(proceed, bool(ctx.settings.get("retain_partial", False)))

    async def run_turn(self, turn, control, ctx):
        result = await control.send()
        while (delay := self.retry_delay(result, ctx)) is not None:
            result = await control.retry(delay)
        return result


__all__ = ["SessionScheduler", "run_closed_loop"]
