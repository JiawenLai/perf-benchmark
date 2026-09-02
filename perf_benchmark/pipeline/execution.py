from __future__ import annotations

import asyncio
from contextlib import suppress
from time import perf_counter_ns

from perf_benchmark.core.lifecycle import (
    REQUEST_QUEUED,
    RUNTIME_CLOSE_COMPLETED,
    RUNTIME_CLOSE_FAILED,
    RUNTIME_CLOSE_STARTED,
    RUNTIME_CREATED,
    RUNTIME_PREPARE_COMPLETED,
    RUNTIME_PREPARE_FAILED,
    RUNTIME_PREPARE_STARTED,
    SCHEDULER_CONCURRENCY_CHANGED,
    SESSION_BEFORE_START,
    SESSION_COMPLETED,
    SESSION_STARTED,
    TURN_ATTEMPT_COMPLETED,
    TURN_ATTEMPT_FAILED,
    TURN_ATTEMPT_STARTED,
    TURN_BEFORE_EXECUTE,
    TURN_CANCELLED,
    TURN_COMPLETED,
    TURN_FAILED,
    TURN_STARTED,
)
from perf_benchmark.core.models import MetricValue, Run, Session, Trial, Turn
from perf_benchmark.pipeline.context import TrialContext

_MISSING = object()


class ExecutionEngine:
    def __init__(
        self,
        run: Run,
        runtime,
        metrics,
        sink,
        ctx: TrialContext,
    ) -> None:
        self.domain_run = run
        self.runtime = runtime
        self.metrics = metrics
        self.sink = sink
        self.ctx = ctx
        self.trial: Trial = ctx.trial
        self.active_sessions = 0
        self.in_flight = 0
        self.prepared = False
        self.cancellation_watcher: asyncio.Task[None] | None = None
        self.interruptible_tasks: set[asyncio.Task] = set()
        self.ready_slots: asyncio.Semaphore | None = None
        self.ready_turns: dict[str, object] = {}
        self.closed = False

    def open_ready_window(self, capacity: int) -> None:
        if capacity <= 0:
            raise ValueError("request-ready window capacity must be positive")
        if self.ready_slots is not None:
            raise RuntimeError("request-ready window is already open")
        self.ready_slots = asyncio.Semaphore(capacity)

    async def prepare_session(self, session: Session) -> None:
        slots = self.ready_slots
        if slots is None:
            raise RuntimeError("request-ready window is not open")
        if not session.turns:
            raise ValueError("Session must contain at least one Turn")
        turn = session.turns[0]
        await slots.acquire()
        try:
            prepared = await self.runtime.prepare_turn(
                session, turn, {}, self.ctx
            )
            if prepared is None:
                raise RuntimeError("executor returned no prepared request")
            self.ready_turns[turn.id] = prepared
        except BaseException:
            slots.release()
            raise

    def _take_ready(self, turn: Turn) -> object | None:
        prepared = self.ready_turns.pop(turn.id, _MISSING)
        if prepared is _MISSING:
            return None
        assert self.ready_slots is not None
        self.ready_slots.release()
        return prepared

    async def open(self) -> bool:
        self.cancellation_watcher = asyncio.create_task(
            self._cancel_active_tasks()
        )
        await self.ctx.events.emit(
            RUNTIME_CREATED,
            stage="executor",
            trial_id=self.trial.id,
            data={"runtime": type(self.runtime).__name__},
        )
        if self.ctx.cancellation.is_cancelled():
            return False
        await self.ctx.events.emit(
            RUNTIME_PREPARE_STARTED,
            stage="executor",
            trial_id=self.trial.id,
        )
        try:
            completed, _ = await self._interruptible(
                lambda: self.runtime.prepare(self.domain_run, self.ctx),
            )
        except BaseException as exc:
            await self.ctx.events.emit(
                RUNTIME_PREPARE_FAILED,
                stage="executor",
                trial_id=self.trial.id,
                data={"error": f"{type(exc).__name__}: {exc}"},
            )
            raise
        if not completed:
            await self.ctx.events.emit(
                RUNTIME_PREPARE_FAILED,
                stage="executor",
                trial_id=self.trial.id,
                data={
                    "error": self.ctx.cancellation.reason,
                    "cancelled": True,
                },
            )
            return False
        self.prepared = True
        await self.ctx.events.emit(
            RUNTIME_PREPARE_COMPLETED,
            stage="executor",
            trial_id=self.trial.id,
        )
        return True

    async def run(self, session: Session) -> None:
        if self.ctx.cancellation.is_cancelled():
            await self.cancel(session, self.ctx.cancellation.reason)
            return
        payload = await self.ctx.events.intercept(
            SESSION_BEFORE_START,
            {"metadata": dict(session.metadata)},
            stage="scheduler",
            trial_id=self.trial.id,
            session_id=session.id,
        )
        if not isinstance(payload["metadata"], dict):
            raise TypeError("session.before_start metadata must be an object")
        session.metadata = dict(payload["metadata"])
        prepared = self._take_ready(session.turns[0])
        if prepared is None:
            raise RuntimeError("Session entered execution without a ready request")
        session.start()
        await self.sink.write_session(session)
        await self.ctx.events.emit(
            SESSION_STARTED,
            stage="scheduler",
            trial_id=self.trial.id,
            session_id=session.id,
        )
        await self._occupancy("active_sessions", 1)
        live_history: dict[str, bytes] = {}
        try:
            for index, turn in enumerate(session.turns):
                if self.ctx.cancellation.is_cancelled():
                    turn.cancel(self.ctx.cancellation.reason)
                    await self._finish_turn(turn)
                    continue
                await self._run_turn(
                    session,
                    turn,
                    prepared if index == 0 else None,
                    live_history,
                )
                if turn.status != "succeeded":
                    break
            for turn in session.turns:
                if turn.status == "pending":
                    turn.cancel("previous turn did not succeed")
                    await self._finish_turn(turn)
            await self._finish_session(session)
        finally:
            live_history.clear()
            await self._occupancy("active_sessions", -1)

    async def cancel(self, session: Session, reason: str) -> None:
        if session.turns:
            self._take_ready(session.turns[0])
        session.start()
        await self.sink.write_session(session)
        await self.ctx.events.emit(
            SESSION_STARTED,
            stage="scheduler",
            trial_id=self.trial.id,
            session_id=session.id,
            data={"cancelled": True},
        )
        for turn in session.turns:
            turn.cancel(reason)
            await self._finish_turn(turn)
        await self._finish_session(session)

    async def close(
        self,
        outcome: str,
        error: BaseException | None = None,
    ) -> None:
        if self.closed:
            return
        close_error: BaseException | None = None
        await self.ctx.events.emit(
            RUNTIME_CLOSE_STARTED,
            stage="executor",
            trial_id=self.trial.id,
        )
        try:
            await self.runtime.close()
        except BaseException as exc:
            close_error = exc
            await self.ctx.events.emit(
                RUNTIME_CLOSE_FAILED,
                stage="executor",
                trial_id=self.trial.id,
                data={"error": f"{type(exc).__name__}: {exc}"},
            )
        else:
            await self.ctx.events.emit(
                RUNTIME_CLOSE_COMPLETED,
                stage="executor",
                trial_id=self.trial.id,
            )
        self.ready_turns.clear()
        self.ready_slots = None
        if self.cancellation_watcher is not None:
            self.cancellation_watcher.cancel()
            with suppress(asyncio.CancelledError):
                await self.cancellation_watcher
            self.cancellation_watcher = None
        if outcome == "cancelled":
            self.trial.finish(
                cancellation_reason=self.ctx.cancellation.reason
            )
        elif outcome == "failed":
            reason = (
                f"{type(error).__name__}: {error}"
                if error is not None
                else "execution failed"
            )
            self.trial.finish(failure_reason=reason)
        else:
            self.trial.finish()
        self.closed = True
        if close_error is not None:
            raise close_error

    async def _run_turn(
        self,
        session: Session,
        turn: Turn,
        prepared: object | None,
        live_history: dict[str, bytes],
    ) -> None:
        payload = await self.ctx.events.intercept(
            TURN_BEFORE_EXECUTE,
            {
                "metadata": dict(turn.metadata),
            },
            stage="executor",
            trial_id=self.trial.id,
            session_id=session.id,
            turn_id=turn.id,
        )
        metadata = payload["metadata"]
        if not isinstance(metadata, dict):
            raise TypeError("turn.before_execute requires a metadata object")
        turn.metadata = dict(metadata)
        turn.start()
        turn.measurements.request.attempts = 1
        await self.ctx.events.emit(
            TURN_STARTED,
            stage="scheduler",
            trial_id=self.trial.id,
            session_id=session.id,
            turn_id=turn.id,
        )
        await self.ctx.events.emit(
            TURN_ATTEMPT_STARTED,
            stage="scheduler",
            trial_id=self.trial.id,
            session_id=session.id,
            turn_id=turn.id,
            attempt=1,
        )
        occupied = False
        try:
            if prepared is None:
                completed, prepared = await self._interruptible(
                    lambda: self.runtime.prepare_turn(
                        session, turn, live_history, self.ctx
                    ),
                )
            else:
                completed = True
            if not completed:
                turn.cancel(self.ctx.cancellation.reason)
            else:
                if prepared is None:
                    raise RuntimeError("executor returned no prepared request")
                await self.ctx.events.emit(
                    REQUEST_QUEUED,
                    stage="scheduler",
                    trial_id=self.trial.id,
                    session_id=session.id,
                    turn_id=turn.id,
                    attempt=1,
                )
                await self._occupancy("in_flight", 1)
                occupied = True
                completed, result = await self._interruptible(
                    lambda: self.runtime.execute_turn(
                        session, turn, prepared, self.ctx
                    ),
                )
                if not completed:
                    turn.cancel(self.ctx.cancellation.reason)
                else:
                    if result is None:
                        raise RuntimeError("executor returned no Turn result")
                    turn.measurements.request.output_chars = result.output_chars
                    if result.continuation_payload is not None:
                        live_history[turn.id] = result.continuation_payload
                    turn.succeed()
        except Exception as exc:
            turn.fail(f"{type(exc).__name__}: {exc}")
            await self.ctx.events.emit(
                TURN_ATTEMPT_FAILED,
                stage="scheduler",
                trial_id=self.trial.id,
                session_id=session.id,
                turn_id=turn.id,
                attempt=1,
                data={"error": turn.error},
            )
        else:
            if turn.status == "succeeded":
                await self.ctx.events.emit(
                    TURN_ATTEMPT_COMPLETED,
                    stage="scheduler",
                    trial_id=self.trial.id,
                    session_id=session.id,
                    turn_id=turn.id,
                    attempt=1,
                )
        finally:
            if occupied:
                await self._occupancy("in_flight", -1)
        await self._finish_turn(turn)

    async def _finish_turn(self, turn: Turn) -> None:
        self.metrics.record_turn(turn)
        await asyncio.sleep(0)
        event_name = (
            TURN_COMPLETED
            if turn.status == "succeeded"
            else TURN_CANCELLED
            if turn.status == "cancelled"
            else TURN_FAILED
        )
        await self.ctx.events.emit(
            event_name,
            stage="scheduler",
            trial_id=self.trial.id,
            session_id=turn.session_id,
            turn_id=turn.id,
            data={"status": turn.status, "error": turn.error},
        )

    async def _finish_session(self, session: Session) -> None:
        session.finish()
        started_ns = session.measurements.lifecycle.started_ns
        completed_ns = session.measurements.lifecycle.completed_ns
        if started_ns is None or completed_ns is None:
            raise RuntimeError("session lifecycle measurements are incomplete")
        duration = completed_ns - started_ns
        session.metrics["session_duration"] = _scalar(
            duration / 1e6, "ms", "scheduler"
        )
        session.metrics["session_turns"] = _scalar(
            len(session.turns), "turns", "scheduler"
        )
        self.metrics.record_session(session)
        await self.sink.write_session(session)
        await self.ctx.events.emit(
            SESSION_COMPLETED,
            stage="scheduler",
            trial_id=self.trial.id,
            session_id=session.id,
            data={"status": session.status},
        )
        self.trial.observe(session)

    async def _occupancy(self, kind: str, delta: int) -> None:
        if kind == "active_sessions":
            self.active_sessions += delta
            value = self.active_sessions
        else:
            self.in_flight += delta
            value = self.in_flight
        at_ns = perf_counter_ns()
        self.metrics.record_occupancy(kind, at_ns, value)
        await self.ctx.events.emit(
            SCHEDULER_CONCURRENCY_CHANGED,
            stage="scheduler",
            trial_id=self.trial.id,
            at_ns=at_ns,
            data={"kind": kind, "value": value},
        )

    async def _interruptible(self, operation):
        if self.ctx.cancellation.is_cancelled():
            return False, None
        if self.cancellation_watcher is None:
            raise RuntimeError("execution engine is not open")
        task = asyncio.current_task()
        if task is None:
            raise RuntimeError("interruptible operation has no asyncio Task")
        self.interruptible_tasks.add(task)
        try:
            result = await operation()
            if self.ctx.cancellation.is_cancelled():
                return False, None
            return True, result
        except asyncio.CancelledError:
            if not self.ctx.cancellation.is_cancelled():
                raise
            if task.uncancel():
                raise
            return False, None
        finally:
            self.interruptible_tasks.discard(task)

    async def _cancel_active_tasks(self) -> None:
        await self.ctx.cancellation.wait()
        for task in tuple(self.interruptible_tasks):
            task.cancel()


def _scalar(value, unit, source):
    return MetricValue(
        unit=unit,
        availability="available",
        unavailable_reason=None,
        source=source,
        statistics={"value": value},
    )


__all__ = ["ExecutionEngine"]
