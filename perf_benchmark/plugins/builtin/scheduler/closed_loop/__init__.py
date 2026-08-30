from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import suppress
import logging
from time import perf_counter_ns
from typing import TypeVar, cast

from perf_benchmark.core.lifecycle import (
    REQUEST_QUEUED,
    RUNTIME_CLOSE_BEFORE,
    RUNTIME_CLOSED,
    RUNTIME_CREATED,
    RUNTIME_PREPARE_BEFORE,
    RUNTIME_PREPARE_COMPLETED,
    RUNTIME_PREPARE_FAILED,
    RUNTIME_PREPARE_STARTED,
    SCHEDULER_CONCURRENCY_CHANGED,
    SCHEDULER_QUEUE_CHANGED,
    SCHEDULER_WORKER_STARTED,
    SCHEDULER_WORKER_STOPPED,
    SESSION_COMPLETED,
    SESSION_STARTED,
    TRIAL_COMPLETED,
    TRIAL_STARTED,
    TURN_ATTEMPT_COMPLETED,
    TURN_ATTEMPT_FAILED,
    TURN_ATTEMPT_STARTED,
    TURN_CANCELLED,
    TURN_COMPLETED,
    TURN_FAILED,
    TURN_STARTED,
)
from perf_benchmark.core.models import Run, Session, Trial, Turn
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.contracts import ExecutorFactory, ExecutorRuntime
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry

logger = logging.getLogger("perf_benchmark.scheduler.closed_loop")
T = TypeVar("T")


async def _interruptible(operation: Callable[[], Awaitable[T]], ctx: StageContext) -> tuple[bool, T | None]:
    if ctx.run.cancellation.is_cancelled():
        return False, None
    task = asyncio.create_task(operation())
    cancellation = asyncio.create_task(ctx.run.cancellation.wait())
    done, _ = await asyncio.wait({task, cancellation}, return_when=asyncio.FIRST_COMPLETED)
    if cancellation in done:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        return False, None
    cancellation.cancel()
    with suppress(asyncio.CancelledError):
        await cancellation
    return True, await task


class ClosedLoopScheduler:
    async def schedule(self, run: Run, ctx: StageContext) -> Run:
        if "concurrency" not in ctx.settings:
            raise ValueError("concurrency is required")
        concurrency = int(ctx.settings["concurrency"])
        if concurrency <= 0:
            raise ValueError("concurrency must be positive")
        if not any(turn.status == "pending" for turn in run.turns):
            logger.info("closed-loop scheduler has no pending Turns run_id=%s", run.id)
            return run
        if not callable(ctx.run.executor_factory):
            raise RuntimeError("executor factory is not bound")
        factory = cast(ExecutorFactory, ctx.run.executor_factory)
        runtime: ExecutorRuntime = factory()
        await ctx.run.events.emit(RUNTIME_CREATED, stage="scheduler", data={"runtime": type(runtime).__name__})
        logger.info(
            "closed-loop scheduler starting run_id=%s concurrency=%d sessions=%d turns=%d",
            run.id, concurrency, len(run.sessions), len(run.turns),
        )
        try:
            if not await self._prepare(runtime, run, ctx):
                await self._cancel_pending(run, ctx)
                return run
            for trial in run.trials:
                if ctx.run.cancellation.is_cancelled():
                    await self._cancel_trial(trial, ctx)
                    trial.finish()
                    continue
                await self._run_trial(trial, runtime, concurrency, ctx)
            return run
        finally:
            await ctx.run.events.emit(RUNTIME_CLOSE_BEFORE, {}, stage="scheduler")
            await runtime.close()
            await ctx.run.events.emit(RUNTIME_CLOSED, stage="scheduler")

    async def _prepare(self, runtime: ExecutorRuntime, run: Run, ctx: StageContext) -> bool:
        await ctx.run.events.emit(RUNTIME_PREPARE_BEFORE, {"run_id": run.id}, stage="scheduler")
        await ctx.run.events.emit(RUNTIME_PREPARE_STARTED, stage="scheduler")
        try:
            completed, _ = await _interruptible(lambda: runtime.prepare(run, ctx.run), ctx)
        except Exception as exc:
            await ctx.run.events.emit(
                RUNTIME_PREPARE_FAILED,
                stage="scheduler",
                data={"error": f"{type(exc).__name__}: {exc}"},
            )
            raise
        if not completed:
            await ctx.run.events.emit(
                RUNTIME_PREPARE_FAILED,
                stage="scheduler",
                data={"error": ctx.run.cancellation.reason},
            )
            return False
        await ctx.run.events.emit(RUNTIME_PREPARE_COMPLETED, stage="scheduler")
        return True

    async def _run_trial(
        self,
        trial: Trial,
        runtime: ExecutorRuntime,
        concurrency: int,
        ctx: StageContext,
    ) -> None:
        trial.start()
        now = perf_counter_ns()
        trial.measurements.update({
            "target_concurrency": concurrency,
            "in_flight_timeline": [(now, 0)],
            "active_sessions_timeline": [(now, 0)],
            "_in_flight": 0,
            "_active_sessions": 0,
        })
        await ctx.run.events.emit(TRIAL_STARTED, stage="scheduler", trial_id=trial.id)
        queue: asyncio.Queue[Session] = asyncio.Queue()
        for session in trial.sessions:
            if any(turn.status == "pending" for turn in session.turns):
                queue.put_nowait(session)
        await ctx.run.events.emit(
            SCHEDULER_QUEUE_CHANGED,
            stage="scheduler",
            trial_id=trial.id,
            data={"depth": queue.qsize()},
        )

        async def worker(worker_id: int) -> None:
            await ctx.run.events.emit(
                SCHEDULER_WORKER_STARTED,
                stage="scheduler",
                trial_id=trial.id,
                data={"worker": worker_id},
            )
            try:
                while not ctx.run.cancellation.is_cancelled():
                    try:
                        session = queue.get_nowait()
                    except asyncio.QueueEmpty:
                        return
                    await ctx.run.events.emit(
                        SCHEDULER_QUEUE_CHANGED,
                        stage="scheduler",
                        trial_id=trial.id,
                        session_id=session.id,
                        data={"depth": queue.qsize(), "worker": worker_id},
                    )
                    try:
                        await self._run_session(trial, session, runtime, ctx)
                    finally:
                        queue.task_done()
            finally:
                await ctx.run.events.emit(
                    SCHEDULER_WORKER_STOPPED,
                    stage="scheduler",
                    trial_id=trial.id,
                    data={"worker": worker_id},
                )

        worker_count = min(concurrency, queue.qsize())
        await asyncio.gather(*(worker(index + 1) for index in range(worker_count)))
        if ctx.run.cancellation.is_cancelled():
            await self._cancel_trial(trial, ctx)
        trial.measurements.pop("_in_flight", None)
        trial.measurements.pop("_active_sessions", None)
        trial.finish()
        await ctx.run.events.emit(
            TRIAL_COMPLETED,
            stage="scheduler",
            trial_id=trial.id,
            data={"status": trial.status},
        )

    async def _run_session(
        self,
        trial: Trial,
        session: Session,
        runtime: ExecutorRuntime,
        ctx: StageContext,
    ) -> None:
        session.start()
        await self._occupancy(trial, "active_sessions", 1, ctx)
        await ctx.run.events.emit(
            SESSION_STARTED,
            stage="scheduler",
            trial_id=trial.id,
            session_id=session.id,
        )
        try:
            for position, turn in enumerate(session.turns):
                if turn.status != "pending":
                    continue
                if ctx.run.cancellation.is_cancelled():
                    await self._cancel_turn(trial, session, turn, ctx)
                    break
                turn.measurements["scheduled_ns"] = perf_counter_ns()
                turn.measurements["attempts"] = 1
                turn.start()
                await ctx.run.events.emit(
                    TURN_STARTED,
                    stage="scheduler",
                    trial_id=trial.id,
                    session_id=session.id,
                    turn_id=turn.id,
                )
                await ctx.run.events.emit(
                    TURN_ATTEMPT_STARTED,
                    stage="scheduler",
                    trial_id=trial.id,
                    session_id=session.id,
                    turn_id=turn.id,
                    attempt=1,
                )
                await ctx.run.events.emit(
                    REQUEST_QUEUED,
                    stage="scheduler",
                    trial_id=trial.id,
                    session_id=session.id,
                    turn_id=turn.id,
                    attempt=1,
                )
                await self._occupancy(trial, "in_flight", 1, ctx)
                try:
                    completed, response = await _interruptible(
                        lambda: runtime.execute_turn(session, turn, ctx.run),
                        ctx,
                    )
                    if not completed:
                        await self._cancel_turn(trial, session, turn, ctx)
                        break
                except Exception as exc:
                    turn.fail(f"{type(exc).__name__}: {exc}")
                    logger.exception("turn failed trial_id=%s session_id=%s turn_id=%s", trial.id, session.id, turn.id)
                    await ctx.run.events.emit(
                        TURN_ATTEMPT_FAILED,
                        stage="scheduler",
                        trial_id=trial.id,
                        session_id=session.id,
                        turn_id=turn.id,
                        attempt=1,
                        data={"error": turn.error},
                    )
                    await self._finish_turn(trial, session, turn, ctx, attempt=1)
                    for pending in session.turns[position + 1:]:
                        if pending.status == "pending":
                            pending.skip("previous turn failed")
                            await self._finish_turn(trial, session, pending, ctx)
                    break
                else:
                    turn.succeed(response or {})
                    await ctx.run.events.emit(
                        TURN_ATTEMPT_COMPLETED,
                        stage="scheduler",
                        trial_id=trial.id,
                        session_id=session.id,
                        turn_id=turn.id,
                        attempt=1,
                    )
                    await self._finish_turn(trial, session, turn, ctx, attempt=1)
                finally:
                    await self._occupancy(trial, "in_flight", -1, ctx)
        finally:
            await self._occupancy(trial, "active_sessions", -1, ctx)
            session.finish()
            await ctx.run.events.emit(
                SESSION_COMPLETED,
                stage="scheduler",
                trial_id=trial.id,
                session_id=session.id,
                data={"status": session.status},
            )

    @staticmethod
    async def _occupancy(trial: Trial, name: str, delta: int, ctx: StageContext) -> None:
        private = f"_{name}"
        value = int(trial.measurements.get(private, 0)) + delta
        at_ns = perf_counter_ns()
        trial.measurements[private] = value
        trial.measurements[f"{name}_timeline"].append((at_ns, value))
        await ctx.run.events.emit(
            SCHEDULER_CONCURRENCY_CHANGED,
            stage="scheduler",
            trial_id=trial.id,
            data={"kind": name, "value": value},
            at_ns=at_ns,
        )

    @staticmethod
    async def _finish_turn(
        trial: Trial,
        session: Session,
        turn: Turn,
        ctx: StageContext,
        *,
        attempt: int | None = None,
    ) -> None:
        name = TURN_COMPLETED if turn.status == "succeeded" else TURN_FAILED
        await ctx.run.events.emit(
            name,
            stage="scheduler",
            trial_id=trial.id,
            session_id=session.id,
            turn_id=turn.id,
            attempt=attempt,
            data={"status": turn.status, "error": turn.error},
        )

    @staticmethod
    async def _cancel_turn(trial: Trial, session: Session, turn: Turn, ctx: StageContext) -> None:
        if turn.status not in {"pending", "running"}:
            return
        turn.cancel(ctx.run.cancellation.reason)
        await ctx.run.events.emit(
            TURN_CANCELLED,
            stage="scheduler",
            trial_id=trial.id,
            session_id=session.id,
            turn_id=turn.id,
            attempt=1 if turn.measurements.get("attempts") else None,
            data={"reason": turn.error},
        )

    async def _cancel_trial(self, trial: Trial, ctx: StageContext) -> None:
        for session in trial.sessions:
            was_pending = session.status == "pending"
            for turn in session.turns:
                await self._cancel_turn(trial, session, turn, ctx)
            if was_pending:
                session.finish()
                await ctx.run.events.emit(
                    SESSION_COMPLETED,
                    stage="scheduler",
                    trial_id=trial.id,
                    session_id=session.id,
                    data={"status": session.status},
                )

    async def _cancel_pending(self, run: Run, ctx: StageContext) -> None:
        for trial in run.trials:
            await self._cancel_trial(trial, ctx)
            if trial.status == "pending":
                trial.finish()


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        name="closed-loop",
        stage="scheduler",
        entrypoint=ClosedLoopScheduler,
        version="1",
        description="Execute Sessions with fixed closed-loop concurrency",
    ))


__all__ = ["ClosedLoopScheduler", "register"]
