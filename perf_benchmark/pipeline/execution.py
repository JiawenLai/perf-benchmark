from __future__ import annotations

import asyncio
import math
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
    TURN_ATTEMPT_STARTED,
    TURN_BEFORE_EXECUTE,
    TURN_CANCELLED,
    TURN_COMPLETED,
    TURN_FAILED,
    TURN_STARTED,
)
from perf_benchmark.runtime.attempt import AttemptResult, AttemptSignal

from perf_benchmark.core.models import Run, Session, Trial, Turn
from perf_benchmark.pipeline.context import TrialContext
from perf_benchmark.pipeline.resources import finish_task

_MISSING = object()


class ExecutionEngine:
    def __init__(
        self,
        run: Run,
        runtime,
        metrics,
        sink,
        ctx: TrialContext,
        policy,
        policy_ctx,
    ) -> None:
        self.domain_run = run
        self.runtime = runtime
        self.metrics = metrics
        self.sink = sink
        self.ctx = ctx
        self.policy, self.policy_ctx = policy, policy_ctx
        self.controls = {}
        self.trial: Trial = ctx.trial
        self.active_sessions = 0
        self.in_flight = 0
        self.cancellation_watcher: asyncio.Task[None] | None = None
        self.interruptible_tasks: set[asyncio.Task] = set()
        self.ready_slots: asyncio.Semaphore | None = None
        self.ready_turns: dict[str, object] = {}

    def open_ready_window(self, capacity: int) -> None:
        if capacity <= 0:
            raise ValueError("request-ready window capacity must be positive")
        if self.ready_slots is not None:
            raise RuntimeError("request-ready window is already open")
        self.ready_slots = asyncio.Semaphore(capacity)

    async def prepare_session(self, session: Session) -> bool:
        completed, _ = await self._interruptible(lambda: self._prepare_session(session))
        return completed

    async def _prepare_session(self, session: Session) -> None:
        slots = self.ready_slots
        if slots is None:
            raise RuntimeError("request-ready window is not open")
        if not session.turns:
            raise ValueError("Session must contain at least one Turn")
        turn = session.turns[0]
        await slots.acquire()
        try:
            turn.measurements.total_started_ns = perf_counter_ns()
            target = turn.requested_output_tokens
            plan = self.policy.plan_attempt(turn, 1, self.policy_ctx)
            prepared = await self.runtime.prepare_attempt(session, turn, {}, self.ctx, 1)
            if prepared is None:
                raise RuntimeError("executor returned no prepared request")
            self.ready_turns[turn.id] = (prepared, plan, target)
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
        self.cancellation_watcher = asyncio.create_task(self._cancel_active_tasks())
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
        if session.status != "pending":
            raise RuntimeError("Session can only run once")
        completed, _ = await self._interruptible(
            lambda: self.policy.admit_session(session, self.policy_ctx),
        )
        if not completed:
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
            SESSION_STARTED, stage="scheduler", trial_id=self.trial.id, session_id=session.id
        )
        await self._occupancy("active_sessions", 1)
        history = {}
        try:
            for index, turn in enumerate(session.turns):
                if self.ctx.cancellation.is_cancelled():
                    break
                proceed = await self._run_turn(
                    session, turn, prepared if index == 0 else None, history
                )
                if not proceed:
                    break
            await self._finish_session(session)
        except BaseException as error:
            if session.status == "running":
                try:
                    await self._finish_session(session, error)
                except BaseException as exc:
                    error.add_note(f"session finalization failed: {type(exc).__name__}")
            raise
        finally:
            self.controls.pop(session.id, None)
            history.clear()
            await finish_task(asyncio.create_task(self.runtime.close_session(session)))
            await self._occupancy("active_sessions", -1)

    async def cancel(self, session: Session, reason: str) -> None:
        if session.id in self.controls:
            self.controls[session.id].cancel(reason)
        elif session.turns:
            ready = self._take_ready(session.turns[0])
            if ready is not None:
                await self.runtime.release(ready[0])

    async def close(self) -> None:
        # Release runtime even when emitting a lifecycle observation fails.
        try:
            await self.ctx.events.emit(
                RUNTIME_CLOSE_STARTED, stage="executor", trial_id=self.trial.id
            )
        finally:
            try:
                await self.runtime.close()
            except BaseException as exc:
                await self.ctx.events.emit(
                    RUNTIME_CLOSE_FAILED,
                    stage="executor",
                    trial_id=self.trial.id,
                    data={"error": f"{type(exc).__name__}: {exc}"},
                )
                raise
            finally:
                self.ready_turns.clear()
                self.ready_slots = None
                if self.cancellation_watcher is not None:
                    self.cancellation_watcher.cancel()
                    with suppress(asyncio.CancelledError):
                        await self.cancellation_watcher
        await self.ctx.events.emit(
            RUNTIME_CLOSE_COMPLETED, stage="executor", trial_id=self.trial.id
        )

    async def _run_turn(self, session, turn, prepared, history):
        payload = await self.ctx.events.intercept(
            TURN_BEFORE_EXECUTE,
            {"metadata": dict(turn.metadata)},
            stage="executor",
            trial_id=self.trial.id,
            session_id=session.id,
            turn_id=turn.id,
        )
        if not isinstance(payload["metadata"], dict):
            raise TypeError("turn.before_execute requires a metadata object")
        turn.metadata = dict(payload["metadata"])
        if turn.measurements.total_started_ns is None:
            turn.measurements.total_started_ns = perf_counter_ns()
        turn.start()
        await self.ctx.events.emit(
            TURN_STARTED,
            stage="scheduler",
            trial_id=self.trial.id,
            session_id=session.id,
            turn_id=turn.id,
        )
        control = TurnControl(self, session, turn, prepared, history)
        self.controls[session.id] = control
        try:
            completed, result = await self._interruptible(
                lambda: self.policy.run_turn(turn, control, self.policy_ctx),
            )
        except asyncio.CancelledError:
            if control.cancel_reason is None:
                raise
            completed = False
            result = None
        if completed and (result is None or result is not control.result):
            raise RuntimeError("Scheduler must return the actual TurnControl result")
        if not completed:
            result = control.result or AttemptResult(turn.id, 0, status="cancelled")
            if result.fatal_error is not None:
                turn.fail(result.error or type(result.fatal_error).__name__)
            else:
                turn.cancel(control.cancel_reason or self.ctx.cancellation.reason)
        elif result.status == "succeeded":
            turn.succeed()
        elif result.status == "cancelled":
            turn.cancel(result.error or "cancelled")
        else:
            turn.fail(result.error or "request failed")
        turn.scenario_passed = (
            all(control.assessments) if completed and control.assessments else None
        )
        if (
            turn.scenario_passed is True
            and result.scenario_passed is None
            and result.status != "succeeded"
        ):
            turn.scenario_passed = None
        if result.trace is not None:
            self.ctx.attach_response(result.trace)
        await self._finish_turn(turn)
        decision = self.policy.next_turn(turn, result, self.policy_ctx)
        if completed and (
            result.status == "succeeded" or (decision.proceed and decision.retain_partial)
        ):
            if not result.continuation_valid:
                raise ValueError("protocol cannot retain this partial response as live history")
            if result.continuation_payload is not None:
                history[turn.id] = result.continuation_payload
        result.continuation_payload = None
        self.controls.pop(session.id, None)
        if result.fatal_error is not None:
            raise result.fatal_error
        return completed and decision.proceed and not self.ctx.cancellation.is_cancelled()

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

    async def _finish_session(self, session: Session, error=None) -> None:
        session.finish()
        if error is not None:
            session.status, session.error = "failed", type(error).__name__
        self.metrics.record_session(session)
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
            if not task.cancelling():
                task.cancel()


class TurnControl:
    def __init__(self, engine, session, turn, prepared, history):
        self.engine, self.session, self.turn = engine, session, turn
        self.prepared, self.history = prepared, history
        self.target = prepared[2] if prepared else turn.requested_output_tokens
        self.result = self.signal = self.task = None
        self.assessments = []
        self.cancel_reason = None
        self.running = False

    async def send(self):
        if self.result is not None or self.running or self.turn.status != "running":
            raise RuntimeError("send requires a running Turn without an Attempt")
        return await self._execute(1)

    async def retry(self, delay):
        if (
            self.running
            or self.turn.status != "running"
            or self.result is None
            or self.result.status != "failed"
        ):
            raise RuntimeError("retry requires a completed failed Attempt in a running Turn")
        if not self.result.recoverable or self.result.fatal_error is not None:
            raise RuntimeError("runtime cannot safely retry this Attempt")
        if not math.isfinite(delay) or delay < 0:
            raise ValueError("retry delay must be finite and nonnegative")
        self.running = True
        try:
            await asyncio.sleep(delay)
        finally:
            self.running = False
        return await self._execute(self.result.attempt + 1)

    def cancel(self, reason):
        if self.turn.status != "running":
            raise RuntimeError("cannot cancel a terminal Turn")
        self.cancel_reason = reason
        if self.signal is not None and not self.signal.closed:
            self.signal.trigger(reason, action="cancel")
        elif self.task is not None:
            self.task.cancel()

    async def _execute(self, attempt):
        self.running, self.task = True, asyncio.current_task()
        engine, turn = self.engine, self.turn
        ctx, policy_ctx = engine.ctx, engine.policy_ctx
        ready, self.prepared = self.prepared, None
        plan = ready[1] if ready else engine.policy.plan_attempt(turn, attempt, policy_ctx)
        self.signal = AttemptSignal(plan)
        self.signal.bind(self.task.cancel)
        prepared = ready[0] if ready else None
        occupied = admitted = False
        fields = dict(
            stage="scheduler",
            trial_id=ctx.trial.id,
            session_id=self.session.id,
            turn_id=turn.id,
            attempt=attempt,
        )
        try:
            if ctx.cancellation.is_cancelled() or self.cancel_reason:
                raise asyncio.CancelledError
            await engine.policy.admit_attempt(turn, attempt, policy_ctx)
            admitted = True
            if prepared is None:
                turn.requested_output_tokens = self.target
                prepared = await engine.runtime.prepare_attempt(
                    self.session, turn, self.history, ctx, attempt
                )
            await ctx.events.emit(REQUEST_QUEUED, **fields)
            await ctx.events.emit(TURN_ATTEMPT_STARTED, **fields)
            await engine._occupancy("in_flight", 1)
            occupied = True
            result = await engine.runtime.execute_attempt(
                self.session, turn, prepared, ctx, attempt, self.signal
            )
        except asyncio.CancelledError:
            result = AttemptResult(
                turn.id,
                attempt,
                status="cancelled",
                error=self.cancel_reason or ctx.cancellation.reason,
                error_origin="client",
            )
        finally:
            self.running = False
            self.signal.close()
            if prepared is not None:
                await engine.runtime.release(prepared)
            if occupied:
                await engine._occupancy("in_flight", -1)
        if not isinstance(result, AttemptResult) or (result.turn_id, result.attempt) != (
            turn.id,
            attempt,
        ):
            raise TypeError("runtime returned a result for another Attempt")
        if admitted:
            result.request.attempts = attempt
            result.assess(plan)
            if result.scenario_passed is not None:
                self.assessments.append(result.scenario_passed)
        elif self.result is not None:
            result.attempt = self.result.attempt
            result.request, result.usage, result.trace = (
                self.result.request,
                self.result.usage,
                self.result.trace,
            )
        else:
            result.attempt = result.request.attempts = 0
        turn.measurements.request, turn.usage = result.request, dict(result.usage)
        self.result = result
        if admitted:
            engine.metrics.record_attempt(turn, result)
        else:
            return result
        await emit_attempt_observations(ctx, self.session, result)
        suffix = {"succeeded": "completed", "failed": "failed", "cancelled": "cancelled"}[
            result.status
        ]
        event = f"turn.attempt.{suffix}"
        await ctx.events.emit(
            event, **fields, data={"status": result.status, "error": result.error}
        )
        return result


async def emit_attempt_observations(ctx, session, result):
    fields = dict(
        stage="executor",
        trial_id=ctx.trial.id,
        session_id=session.id,
        turn_id=result.turn_id,
        attempt=result.attempt,
    )
    for name, at_ns in (
        ("request.started", result.request.started_ns),
        ("request.first_output", result.request.first_output_ns),
    ):
        if at_ns is not None:
            await ctx.events.emit(name, **fields, at_ns=at_ns)
    if result.usage:
        await ctx.events.emit("usage.received", **fields, data=dict(result.usage))
    suffix = {"succeeded": "completed", "failed": "failed", "cancelled": "cancelled"}[result.status]
    await ctx.events.emit(
        f"request.{suffix}",
        **fields,
        at_ns=result.request.response_completed_ns,
        data={
            "http_status": result.request.http_status,
            "error": result.error,
            "error_origin": result.error_origin,
        },
    )


__all__ = ["ExecutionEngine", "TurnControl"]
