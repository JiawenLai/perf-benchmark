from __future__ import annotations
import asyncio
import heapq
import time
from perf_benchmark.core.events import (
    PermitCreated,
    PermitUnmet,
    QueueSampled,
    SessionFailed,
    SessionReady,
)
from perf_benchmark.core.models import ConversationTraceRef, ReadyDispatch
from perf_benchmark.engine.session import (
    AdmitSession,
    DeferSession,
    DispatchReadySession,
    ReadySessionQueue,
    SessionRuntime,
    SessionSchedulerSnapshot,
)


async def run_fixed_active_sessions(
    engine, run_id: str, trial_id: str, cursor, controller, state
) -> None:
    runner = _SessionRunner(
        engine, run_id, trial_id, cursor, controller, state, ReadyDispatch.FIFO, 0
    )
    await runner.run_fixed()


async def run_session_request_rate(
    engine, run_id: str, trial_id: str, cursor, controller, state
) -> None:
    runner = _SessionRunner(
        engine,
        run_id,
        trial_id,
        cursor,
        controller,
        state,
        controller.ready_dispatch,
        controller.seed,
    )
    await runner.run_rate()


class _SessionRunner:
    """Shared bounded state machine for every session-aware workload."""

    def __init__(
        self, engine, run_id, trial_id, cursor, controller, state, ready_mode, seed
    ) -> None:
        self.engine = engine
        self.run_id = run_id
        self.trial_id = trial_id
        self.cursor = cursor
        self.controller = controller
        self.state = state
        self.active: dict[str, SessionRuntime] = {}
        self.ready = ReadySessionQueue(ready_mode, seed)
        self.thinking: list[tuple[int, int, str]] = []
        self.task_sessions: dict[asyncio.Task, str] = {}
        self.timer_sequence = 0
        self.pending_unit: ConversationTraceRef | None = None

    async def run_fixed(self) -> None:
        deadline_ns = (
            None
            if self.controller.duration_s is None
            else self.engine.clock.monotonic_ns() + int(self.controller.duration_s * 1e9)
        )
        while True:
            admission_open = (
                deadline_ns is None or self.engine.clock.monotonic_ns() < deadline_ns
            )
            if not admission_open and not self.state.tasks:
                await self._expire_active()
                return
            if admission_open:
                await self._fill_active(self.controller.active_sessions)
            await self._advance()
            await self._publish_queue()
            while (
                admission_open
                and self.ready
                and len(self.state.tasks) < self.controller.max_in_flight
            ):
                await self._apply_admission(DispatchReadySession())
            if self.state.tasks:
                await self._wait_once()
            elif self.thinking and admission_open:
                await self._wait_once(deadline_ns)
            elif self._finished():
                return

    async def run_rate(self) -> None:
        origin_ns = self.engine.clock.monotonic_ns()
        while True:
            await self._advance()
            if self._finished():
                return
            due_offset_ns = self.controller.next_due_ns()
            due_ns = origin_ns + due_offset_ns
            if await self._wait_until(due_ns):
                return
            await self._publish(PermitCreated(due_offset_ns))
            await self._advance()
            await self._publish_queue()
            if len(self.state.tasks) >= self.controller.max_in_flight:
                self.controller.unmet_permits += 1
                await self._publish(PermitUnmet(due_offset_ns, "max_in_flight"))
                continue
            pending = await self._peek_pending()
            command = self.controller.admission.choose(
                SessionSchedulerSnapshot(
                    now_offset_ns=self.engine.clock.monotonic_ns() - origin_ns,
                    ready_count=len(self.ready),
                    active_count=len(self.active),
                    max_active_sessions=self.controller.max_active_sessions,
                    pending_session=pending,
                )
            )
            if await self._apply_admission(command):
                await self.engine._sample_lag(
                    self.run_id, self.trial_id, self.state, due_offset_ns, due_ns
                )
                continue
            self.controller.unmet_permits += 1
            await self._publish(PermitUnmet(due_offset_ns, "no_ready_or_admissible_session"))

    async def _fill_active(self, limit: int) -> None:
        while len(self.active) < limit:
            unit = await self._peek_pending()
            if unit is None:
                return
            await self._apply_admission(AdmitSession(unit.unit_id))

    async def _apply_admission(self, command) -> bool:
        if isinstance(command, DeferSession):
            return False
        if isinstance(command, AdmitSession):
            unit = self.pending_unit
            if unit is None or unit.unit_id != command.unit_id:
                raise ValueError("admission command does not match the pending session")
            active_limit = getattr(self.controller, "max_active_sessions", None)
            active_limit = active_limit or self.controller.active_sessions
            if len(self.active) >= active_limit:
                raise ValueError("admission command exceeds the active session limit")
            self.pending_unit = None
            session_id = await self._begin(unit, make_ready=True)
            if session_id is None:
                return True
            if hasattr(self.controller, "admission"):
                await self._apply_admission(DispatchReadySession(session_id))
            return True
        if not isinstance(command, DispatchReadySession):
            raise TypeError(f"unsupported session admission command: {type(command)!r}")
        session_id = (
            self.ready.pop()
            if command.session_id is None
            else self.ready.take(command.session_id)
        )
        await self._dispatch(session_id)
        return True

    async def _begin(self, unit: ConversationTraceRef, *, make_ready: bool) -> str | None:
        runtime = await self.engine._begin_session(
            self.run_id,
            self.trial_id,
            self.cursor,
            self.controller,
            self.state,
            unit,
        )
        if runtime is None:
            return None
        session_id = runtime.session_id
        self.active[session_id] = runtime
        self.ready.register(session_id)
        if make_ready:
            self.ready.add(session_id)
        self.state.max_active_sessions = max(self.state.max_active_sessions, len(self.active))
        return session_id

    async def _dispatch(self, session_id: str) -> None:
        runtime = self.active[session_id]
        spec = await self.engine._schedule_session_request(
            self.run_id, self.trial_id, self.cursor, self.controller, runtime
        )
        task = await self.engine._start_request(
            self.run_id,
            self.trial_id,
            spec,
            self.state,
            publish_result=False,
        )
        self.task_sessions[task] = session_id

    async def _wait_until(self, due_ns: int) -> bool:
        while self.engine.clock.monotonic_ns() < due_ns:
            await self._wait_once(due_ns)
            if self._finished():
                return True
        return False

    async def _wait_once(self, limit_ns: int | None = None) -> None:
        wake_times = ([self.thinking[0][0]] if self.thinking else []) + (
            [limit_ns] if limit_ns is not None else []
        )
        timer = (
            asyncio.create_task(self.engine.clock.sleep_until(min(wake_times)))
            if wake_times
            else None
        )
        waiters = set(self.state.tasks)
        if timer is not None:
            waiters.add(timer)
        wait_started = time.perf_counter_ns()
        done, _ = await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
        self.state.scheduler_wait_ns += time.perf_counter_ns() - wait_started
        if timer is not None and timer not in done:
            timer.cancel()
            await asyncio.gather(timer, return_exceptions=True)
        await self._advance()

    async def _advance(self) -> None:
        now = self.engine.clock.monotonic_ns()
        while self.thinking and self.thinking[0][0] <= now:
            _due, _sequence, session_id = heapq.heappop(self.thinking)
            if session_id in self.active:
                self.ready.add(session_id)
                runtime = self.active[session_id]
                turn = await self.engine._fetch_turn(
                    self.cursor, runtime.ref.unit_id, runtime.next_ordinal
                )
                await self._publish(SessionReady(session_id, turn.turn_id))
        for task in {item for item in self.state.tasks if item.done()}:
            self.timer_sequence = await self.engine._complete_session_task(
                self.run_id,
                self.trial_id,
                self.cursor,
                self.controller,
                self.state,
                task,
                self.task_sessions,
                self.active,
                self.ready,
                self.thinking,
                self.timer_sequence,
            )

    async def _expire_active(self) -> None:
        for session_id, runtime in tuple(self.active.items()):
            self.state.sessions_failed += 1
            await self._publish(
                SessionFailed(session_id, runtime.turns_completed, "duration_exhausted")
            )
            self.ready.remove(session_id)
            del self.active[session_id]

    async def _peek_pending(self) -> ConversationTraceRef | None:
        if self.pending_unit is None:
            units = await self.engine._fetch_units(self.cursor, 1)
            if not units:
                return None
            unit = units[0]
            if not isinstance(unit, ConversationTraceRef):
                raise TypeError("session workloads require conversation traces")
            self.pending_unit = unit
        return self.pending_unit

    def _finished(self) -> bool:
        return (
            not self.active
            and not self.state.tasks
            and self.pending_unit is None
            and self.cursor.exhausted()
        )

    async def _publish_queue(self) -> None:
        await self._publish(
            QueueSampled(
                int(self.pending_unit is not None),
                len(self.ready),
                len(self.active),
                len(self.state.tasks),
            )
        )

    async def _publish(self, payload) -> None:
        await self.engine.publisher.publish(self.run_id, self.trial_id, payload)
