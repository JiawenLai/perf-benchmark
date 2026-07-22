from __future__ import annotations
import asyncio
import heapq
import time
from perf_benchmark.core.events import (
    PermitCreated,
    PermitUnmet,
    QueueSampled,
    SessionReady,
    SessionThinking,
)
from perf_benchmark.core.models import ConversationTraceRef
from perf_benchmark.engine.session import (
    ReadySessionQueue,
    SessionAdmissionAction,
    SessionRuntime,
)


async def run_session_request_rate(
    engine, run_id: str, trial_id: str, cursor, controller, state
) -> None:
    runner = _SessionRateRunner(engine, run_id, trial_id, cursor, controller, state)
    await runner.run()


class _SessionRateRunner:
    def __init__(self, engine, run_id, trial_id, cursor, controller, state) -> None:
        self.engine = engine
        self.run_id = run_id
        self.trial_id = trial_id
        self.cursor = cursor
        self.controller = controller
        self.state = state
        self.active: dict[str, SessionRuntime] = {}
        self.ready = ReadySessionQueue(controller.ready_dispatch, controller.seed)
        self.thinking: list[tuple[int, int, str]] = []
        self.task_sessions: dict[asyncio.Task, str] = {}
        self.timer_sequence = 0
        self.pending_unit: ConversationTraceRef | None = None

    async def run(self) -> None:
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
            await self._publish(
                QueueSampled(
                    int(self.pending_unit is not None),
                    len(self.ready),
                    len(self.active),
                    len(self.state.tasks),
                )
            )
            if len(self.state.tasks) >= self.controller.max_in_flight:
                self.controller.unmet_permits += 1
                await self._publish(PermitUnmet(due_offset_ns, "max_in_flight"))
                continue
            pending = await self._peek_pending()
            decision = self.controller.admission.choose(
                has_ready=bool(self.ready),
                can_admit=(
                    len(self.active) < self.controller.max_active_sessions and pending is not None
                ),
                now_offset_ns=self.engine.clock.monotonic_ns() - origin_ns,
                pending_session=pending,
            )
            if decision is not None and await self._dispatch(decision):
                await self.engine._sample_lag(
                    self.run_id, self.trial_id, self.state, due_offset_ns, due_ns
                )
                continue
            self.controller.unmet_permits += 1
            await self._publish(PermitUnmet(due_offset_ns, "no_ready_or_admissible_session"))

    async def _wait_until(self, due_ns: int) -> bool:
        while self.engine.clock.monotonic_ns() < due_ns:
            wake_ns = min(
                due_ns,
                self.thinking[0][0] if self.thinking else due_ns,
            )
            timer = asyncio.create_task(self.engine.clock.sleep_until(wake_ns))
            wait_started = time.perf_counter_ns()
            done, _ = await asyncio.wait(
                set(self.state.tasks) | {timer},
                return_when=asyncio.FIRST_COMPLETED,
            )
            self.state.scheduler_wait_ns += time.perf_counter_ns() - wait_started
            if timer not in done:
                timer.cancel()
                await asyncio.gather(timer, return_exceptions=True)
            await self._advance()
            if self._finished():
                return True
        return False

    async def _dispatch(self, decision: SessionAdmissionAction) -> bool:
        if decision is SessionAdmissionAction.NEW:
            unit = self.pending_unit
            if unit is None:
                return False
            self.pending_unit = None
            runtime = await self.engine._begin_session(
                self.run_id,
                self.trial_id,
                self.cursor,
                self.controller,
                self.state,
                unit,
            )
            if runtime is None:
                return True
            session_id = runtime.session_id
            self.active[session_id] = runtime
            self.ready.register(session_id)
            self.state.max_active_sessions = max(self.state.max_active_sessions, len(self.active))
        else:
            session_id = self.ready.pop()
        runtime = self.active[session_id]
        spec = await self.engine._schedule_session_request(
            self.run_id, self.trial_id, self.cursor, self.controller, runtime
        )
        task = asyncio.create_task(self.engine._execute(self.run_id, self.trial_id, spec))
        self.state.tasks.add(task)
        self.task_sessions[task] = session_id
        self.state.max_in_flight = max(self.state.max_in_flight, len(self.state.tasks))
        return True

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
            self.state.tasks.remove(task)
            session_id = self.task_sessions.pop(task)
            runtime = self.active[session_id]
            result = task.result()
            self.engine._record_result(self.state, result)
            current_turn, continues = await self.engine._advance_session(
                self.run_id,
                self.trial_id,
                self.controller,
                self.state,
                runtime,
                result,
            )
            if not continues:
                self.ready.remove(session_id)
                del self.active[session_id]
                continue
            next_turn = await self.engine._fetch_turn(
                self.cursor, runtime.ref.unit_id, runtime.next_ordinal
            )
            delay_ns = self.controller.think_time.delay_ns(current_turn, next_turn, result)
            if delay_ns == 0:
                self.ready.add(session_id)
                await self._publish(SessionReady(session_id, next_turn.turn_id))
            else:
                self.timer_sequence += 1
                due = self.engine.clock.monotonic_ns() + delay_ns
                heapq.heappush(self.thinking, (due, self.timer_sequence, session_id))
                await self._publish(SessionThinking(session_id, due))

    def _finished(self) -> bool:
        return (
            not self.active
            and not self.state.tasks
            and self.pending_unit is None
            and self.cursor.exhausted()
        )

    async def _peek_pending(self) -> ConversationTraceRef | None:
        if self.pending_unit is None:
            units = await self.engine._fetch_units(self.cursor, 1)
            if not units:
                return None
            unit = units[0]
            if not isinstance(unit, ConversationTraceRef):
                raise TypeError("session request rate requires conversation traces")
            self.pending_unit = unit
        return self.pending_unit

    async def _publish(self, payload) -> None:
        await self.engine.publisher.publish(self.run_id, self.trial_id, payload)
