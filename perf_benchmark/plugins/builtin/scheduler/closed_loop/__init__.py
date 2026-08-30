from __future__ import annotations

import asyncio
from contextlib import suppress
from time import perf_counter_ns

from perf_benchmark.core.lifecycle import (
    REQUEST_QUEUED, RUNTIME_CLOSE_BEFORE, RUNTIME_CLOSED, RUNTIME_CREATED,
    RUNTIME_PREPARE_BEFORE, RUNTIME_PREPARE_COMPLETED, RUNTIME_PREPARE_FAILED,
    RUNTIME_PREPARE_STARTED, SCHEDULER_CONCURRENCY_CHANGED,
    SCHEDULER_QUEUE_CHANGED, SCHEDULER_WORKER_STARTED, SCHEDULER_WORKER_STOPPED,
    SESSION_COMPLETED, SESSION_STARTED, TRIAL_COMPLETED, TRIAL_STARTED,
    TURN_ATTEMPT_COMPLETED, TURN_ATTEMPT_FAILED, TURN_ATTEMPT_STARTED,
    TURN_CANCELLED, TURN_COMPLETED, TURN_FAILED, TURN_STARTED,
)
from perf_benchmark.core.models import Run, Session, Turn
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry

_STOP = object()


async def _interruptible(operation, ctx: StageContext):
    if ctx.run.cancellation.is_cancelled():
        return False, None
    task = asyncio.create_task(operation())
    cancelled = asyncio.create_task(ctx.run.cancellation.wait())
    done, _ = await asyncio.wait({task, cancelled}, return_when=asyncio.FIRST_COMPLETED)
    if cancelled in done:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        return False, None
    cancelled.cancel()
    with suppress(asyncio.CancelledError):
        await cancelled
    return True, await task


class ClosedLoopScheduler:
    async def schedule(self, run, sessions, runtime, metrics, sink, ctx: StageContext) -> None:
        if "concurrency" not in ctx.settings:
            raise ValueError("concurrency is required")
        concurrency = int(ctx.settings["concurrency"])
        if concurrency <= 0:
            raise ValueError("concurrency must be positive")
        trial = ctx.run.trial
        trial.start()
        trial.measurements["target_concurrency"] = concurrency
        await sink.write_trial(trial)
        await ctx.run.events.emit(TRIAL_STARTED, stage="scheduler", trial_id=trial.id)
        await ctx.run.events.emit(
            RUNTIME_CREATED, stage="scheduler", data={"runtime": type(runtime).__name__}
        )
        try:
            await ctx.run.events.emit(RUNTIME_PREPARE_BEFORE, {}, stage="scheduler")
            await ctx.run.events.emit(RUNTIME_PREPARE_STARTED, stage="scheduler")
            prepared, _ = await _interruptible(lambda: runtime.prepare(run, ctx.run), ctx)
            if not prepared:
                await ctx.run.events.emit(
                    RUNTIME_PREPARE_FAILED, stage="scheduler",
                    data={"error": ctx.run.cancellation.reason},
                )
                trial.cancelled_turns += 1
                return
            await ctx.run.events.emit(RUNTIME_PREPARE_COMPLETED, stage="scheduler")
            await self._workers(run, sessions, runtime, metrics, sink, ctx, concurrency)
        except Exception as exc:
            await ctx.run.events.emit(
                RUNTIME_PREPARE_FAILED, stage="scheduler",
                data={"error": f"{type(exc).__name__}: {exc}"},
            )
            raise
        finally:
            await ctx.run.events.emit(RUNTIME_CLOSE_BEFORE, {}, stage="scheduler")
            await runtime.close()
            await ctx.run.events.emit(RUNTIME_CLOSED, stage="scheduler")
            if ctx.run.cancellation.is_cancelled() and not trial.cancelled_turns:
                trial.cancelled_turns = 1
            trial.finish()
            await sink.write_trial(trial)
            await ctx.run.events.emit(
                TRIAL_COMPLETED, stage="scheduler", trial_id=trial.id,
                data={"status": trial.status, "sessions": trial.session_count,
                      "turns": trial.turn_count},
            )

    async def _workers(self, run, sessions, runtime, metrics, sink, ctx, concurrency):
        queue: asyncio.Queue = asyncio.Queue(maxsize=2 * concurrency)
        active = 0
        in_flight = 0

        async def occupancy(kind: str, delta: int) -> None:
            nonlocal active, in_flight
            if kind == "active_sessions":
                active += delta
                value = active
            else:
                in_flight += delta
                value = in_flight
            at_ns = perf_counter_ns()
            await ctx.run.record(
                "scheduler.occupancy", at_ns=at_ns, data={"kind": kind, "value": value}
            )
            await ctx.run.events.emit(
                SCHEDULER_CONCURRENCY_CHANGED, stage="scheduler",
                trial_id=ctx.run.trial.id, at_ns=at_ns,
                data={"kind": kind, "value": value},
            )

        async def produce() -> None:
            try:
                async for session in sessions:
                    if ctx.run.cancellation.is_cancelled():
                        break
                    await queue.put(session)
                    await ctx.run.events.emit(
                        SCHEDULER_QUEUE_CHANGED, stage="scheduler",
                        trial_id=ctx.run.trial.id, session_id=session.id,
                        data={"depth": queue.qsize()},
                    )
            finally:
                for _ in range(concurrency):
                    await queue.put(_STOP)

        async def worker(worker_id: int) -> None:
            await ctx.run.events.emit(
                SCHEDULER_WORKER_STARTED, stage="scheduler",
                trial_id=ctx.run.trial.id, data={"worker": worker_id},
            )
            try:
                while True:
                    item = await queue.get()
                    try:
                        if item is _STOP:
                            return
                        session: Session = item
                        if ctx.run.cancellation.is_cancelled():
                            await self._cancel_session(session, metrics, sink, ctx)
                        else:
                            await occupancy("active_sessions", 1)
                            try:
                                await self._run_session(
                                    session, runtime, metrics, sink, ctx, occupancy
                                )
                            finally:
                                await occupancy("active_sessions", -1)
                        ctx.run.trial.observe(session)
                        run.counts["sessions"] = run.counts.get("sessions", 0) + 1
                        run.counts["turns"] = run.counts.get("turns", 0) + len(session.turns)
                    finally:
                        queue.task_done()
            finally:
                await ctx.run.events.emit(
                    SCHEDULER_WORKER_STOPPED, stage="scheduler",
                    trial_id=ctx.run.trial.id, data={"worker": worker_id},
                )

        producer = asyncio.create_task(produce())
        workers = [asyncio.create_task(worker(index + 1)) for index in range(concurrency)]
        await asyncio.gather(producer, *workers)

    async def _run_session(self, session, runtime, metrics, sink, ctx, occupancy) -> None:
        session.start()
        await sink.write_session(session)
        await ctx.run.events.emit(
            SESSION_STARTED, stage="scheduler", trial_id=ctx.run.trial.id,
            session_id=session.id,
        )
        for turn in session.turns:
            if ctx.run.cancellation.is_cancelled():
                turn.cancel(ctx.run.cancellation.reason)
                await self._finish_turn(turn, metrics, sink, ctx)
                continue
            turn.start()
            turn.measurements["attempts"] = 1
            await ctx.run.events.emit(
                TURN_STARTED, stage="scheduler", trial_id=ctx.run.trial.id,
                session_id=session.id, turn_id=turn.id,
            )
            await ctx.run.events.emit(
                TURN_ATTEMPT_STARTED, stage="scheduler", trial_id=ctx.run.trial.id,
                session_id=session.id, turn_id=turn.id, attempt=1,
            )
            await ctx.run.events.emit(
                REQUEST_QUEUED, stage="scheduler", trial_id=ctx.run.trial.id,
                session_id=session.id, turn_id=turn.id, attempt=1,
            )
            await occupancy("in_flight", 1)
            try:
                completed, response = await _interruptible(
                    lambda: runtime.execute_turn(session, turn, ctx.run), ctx
                )
                if not completed:
                    turn.cancel(ctx.run.cancellation.reason)
                else:
                    turn.succeed(response or [])
            except Exception as exc:
                turn.fail(f"{type(exc).__name__}: {exc}")
                await ctx.run.events.emit(
                    TURN_ATTEMPT_FAILED, stage="scheduler", trial_id=ctx.run.trial.id,
                    session_id=session.id, turn_id=turn.id, attempt=1,
                    data={"error": turn.error},
                )
            else:
                if turn.status == "succeeded":
                    await ctx.run.events.emit(
                        TURN_ATTEMPT_COMPLETED, stage="scheduler",
                        trial_id=ctx.run.trial.id, session_id=session.id,
                        turn_id=turn.id, attempt=1,
                    )
            finally:
                await occupancy("in_flight", -1)
            await self._finish_turn(turn, metrics, sink, ctx)
            if turn.status != "succeeded":
                break
        for turn in session.turns:
            if turn.status == "pending":
                turn.cancel("previous turn did not succeed")
                await self._finish_turn(turn, metrics, sink, ctx)
        session.finish()
        duration = session.measurements["completed_ns"] - session.measurements["started_ns"]
        session.metrics["session_duration"] = _scalar(duration / 1e6, "ms", "scheduler")
        session.metrics["session_turns"] = _scalar(len(session.turns), "turns", "scheduler")
        await ctx.run.record(
            "session.completed", session_id=session.id,
            data={"status": session.status, "duration_ms": duration / 1e6,
                  "turns": len(session.turns)},
        )
        await sink.write_session(session)
        await ctx.run.events.emit(
            SESSION_COMPLETED, stage="scheduler", trial_id=ctx.run.trial.id,
            session_id=session.id, data={"status": session.status},
        )

    async def _finish_turn(self, turn: Turn, metrics, sink, ctx) -> None:
        await metrics.complete_turn(turn)
        await sink.write_turn(turn)
        name = (
            TURN_COMPLETED if turn.status == "succeeded"
            else TURN_CANCELLED if turn.status == "cancelled"
            else TURN_FAILED
        )
        await ctx.run.events.emit(
            name, stage="scheduler", trial_id=ctx.run.trial.id,
            session_id=turn.session_id, turn_id=turn.id,
            data={"status": turn.status, "error": turn.error},
        )

    async def _cancel_session(self, session, metrics, sink, ctx) -> None:
        session.start()
        await sink.write_session(session)
        for turn in session.turns:
            turn.cancel(ctx.run.cancellation.reason)
            await self._finish_turn(turn, metrics, sink, ctx)
        session.finish()
        await sink.write_session(session)


def _scalar(value, unit, source):
    return {
        "unit": unit, "availability": "available", "unavailable_reason": None,
        "source": source, "statistics": {"value": value},
    }


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "closed-loop", "scheduler", ClosedLoopScheduler, "2",
        "Bounded fixed-concurrency Session scheduler",
    ))


__all__ = ["ClosedLoopScheduler", "register"]
