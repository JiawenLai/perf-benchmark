from __future__ import annotations
import asyncio
import heapq
import time
import uuid
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Callable
from perf_benchmark.core.events import (
    ClientLagSampled,
    FirstOutputReceived,
    PermitCreated,
    PermitUnmet,
    QueueSampled,
    RequestCancelled,
    RequestCompleted,
    RequestFailed,
    RequestScheduled,
    RequestStarted,
    SessionCompleted,
    SessionFailed,
    SessionReady,
    SessionStarted,
    SessionThinking,
    TrialDrainTimedOut,
    TrialDraining,
    RunPhase,
)
from perf_benchmark.core.models import (
    ConversationTraceRef,
    IndependentRequest,
    RequestTemplate,
    SessionErrorAction,
)
from perf_benchmark.core.runtime import (
    DrainTimeoutError,
    RequestOutcome,
    RequestResult,
    RequestSpec,
)
from perf_benchmark.engine.arrival import HistoricalReplayController, RequestRateController
from perf_benchmark.engine.clock import SystemClock
from perf_benchmark.engine.events import EventPublisher
from perf_benchmark.engine.fixed_concurrency import FixedConcurrencyController
from perf_benchmark.engine.legacy_lanes import LegacyClientLanesController, run_legacy_client_lanes
from perf_benchmark.engine.session import (
    FixedActiveSessionsController,
    SessionRequestRateController,
    SessionRuntime,
    prepare_session_runtime,
)
from perf_benchmark.engine.session_rate import run_session_request_rate


@dataclass(frozen=True, slots=True)
class EngineResult:
    total: int
    succeeded: int
    failed: int
    max_in_flight: int
    unmet_permits: int = 0
    max_dispatch_lag_ns: int = 0
    sessions_started: int = 0
    sessions_completed: int = 0
    sessions_failed: int = 0
    max_active_sessions: int = 0
    scheduler_wait_ns: int = 0
    max_event_loop_lag_ns: int = 0


@dataclass(slots=True)
class _RunState:
    tasks: set[asyncio.Task[RequestResult]] = field(default_factory=set)
    total: int = 0
    succeeded: int = 0
    failed: int = 0
    max_in_flight: int = 0
    max_dispatch_lag_ns: int = 0
    sessions_started: int = 0
    sessions_completed: int = 0
    sessions_failed: int = 0
    max_active_sessions: int = 0
    scheduler_wait_ns: int = 0
    active_sessions: int = 0
    current_in_flight: int = 0


class _EventLoopLagProbe:
    def __init__(self, interval_s: float) -> None:
        self.interval_s = interval_s
        self.maximum_ns = 0

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        due = loop.time() + self.interval_s
        while True:
            await asyncio.sleep(max(0.0, due - loop.time()))
            now = loop.time()
            self.maximum_ns = max(self.maximum_ns, int(max(0.0, now - due) * 1e9))
            due = now + self.interval_s


class LoadEngine:
    def __init__(
        self,
        client,
        publisher: EventPublisher,
        *,
        id_factory: Callable[[], str] | None = None,
        fetch_max_units: int = 256,
        fetch_max_bytes: int = 64 * 1024 * 1024,
        event_loop_probe_interval_s: float = 0.1,
        clock=None,
    ) -> None:
        self.client = client
        self.publisher = publisher
        self.id_factory = id_factory or (lambda: uuid.uuid4().hex)
        if min(fetch_max_units, fetch_max_bytes, event_loop_probe_interval_s) <= 0:
            raise ValueError("engine limits must be positive")
        self.fetch_max_units = fetch_max_units
        self.fetch_max_bytes = fetch_max_bytes
        self.event_loop_probe_interval_s = event_loop_probe_interval_s
        self.clock = clock or SystemClock()

    async def run(
        self, *, run_id: str, trial_id: str, cursor, controller, drain_timeout_s: float = 60
    ) -> EngineResult:
        state = _RunState()
        lag_probe = _EventLoopLagProbe(self.event_loop_probe_interval_s)
        lag_task = asyncio.create_task(lag_probe.run())
        await asyncio.sleep(0)
        try:
            try:
                route, unmet_field = _CONTROLLER_ROUTES[type(controller)]
            except KeyError:
                raise TypeError(f"unsupported workload controller: {type(controller)!r}")
            await route(self, run_id, trial_id, cursor, controller, state)
            unmet = getattr(controller, unmet_field) if unmet_field else 0
            if self.publisher.default_phase is not RunPhase.WARMUP:
                await self.publisher.change_phase(run_id, trial_id, RunPhase.DRAIN)
                await self.publisher.publish(run_id, trial_id, TrialDraining(len(state.tasks)))
            try:
                await asyncio.wait_for(self._drain(state), drain_timeout_s)
            except asyncio.TimeoutError as error:
                pending = len(state.tasks)
                await self.publisher.publish(
                    run_id, trial_id, TrialDrainTimedOut(pending, drain_timeout_s)
                )
                await self._cancel(state)
                raise DrainTimeoutError(pending, drain_timeout_s) from error
        except asyncio.CancelledError:
            await self._cancel(state)
            raise
        except BaseException:
            await asyncio.gather(*state.tasks, return_exceptions=True)
            state.tasks.clear()
            raise
        finally:
            lag_task.cancel()
            await asyncio.gather(lag_task, return_exceptions=True)
        return EngineResult(
            state.total,
            state.succeeded,
            state.failed,
            state.max_in_flight,
            unmet,
            state.max_dispatch_lag_ns,
            state.sessions_started,
            state.sessions_completed,
            state.sessions_failed,
            state.max_active_sessions,
            state.scheduler_wait_ns,
            lag_probe.maximum_ns,
        )

    async def _drain(self, state) -> None:
        while state.tasks:
            await self._reap_one(state)

    @staticmethod
    async def _cancel(state) -> None:
        for task in state.tasks:
            task.cancel()
        await asyncio.gather(*state.tasks, return_exceptions=True)
        state.tasks.clear()

    async def _run_fixed_sessions(self, run_id, trial_id, cursor, controller, state) -> None:
        active: dict[str, SessionRuntime] = {}
        ready: list[str] = []
        thinking: list[tuple[int, int, str]] = []
        task_sessions: dict[asyncio.Task[RequestResult], str] = {}
        timer_sequence = 0
        deadline_ns = (
            None
            if controller.duration_s is None
            else self.clock.monotonic_ns() + int(controller.duration_s * 1e9)
        )
        while active or state.tasks or ready or thinking or not cursor.exhausted():
            admission_open = deadline_ns is None or self.clock.monotonic_ns() < deadline_ns
            if not admission_open and not state.tasks:
                await self._expire_sessions(run_id, trial_id, active, ready, thinking, state)
                break
            while (
                admission_open
                and len(active) < controller.active_sessions
                and not cursor.exhausted()
            ):
                units = await self._fetch_units(cursor, 1)
                if not units:
                    break
                unit = units[0]
                if not isinstance(unit, ConversationTraceRef):
                    raise TypeError("fixed active sessions require conversation traces")
                runtime = await self._begin_session(
                    run_id, trial_id, cursor, controller, state, unit
                )
                if runtime is None:
                    continue
                session_id = runtime.session_id
                active[session_id] = runtime
                state.max_active_sessions = max(state.max_active_sessions, len(active))
                ready.append(session_id)
            now = self.clock.monotonic_ns()
            while admission_open and thinking and thinking[0][0] <= now:
                _due, _sequence, session_id = heapq.heappop(thinking)
                if session_id in active:
                    ready.append(session_id)
                    runtime = active[session_id]
                    next_turn = await self._fetch_turn(
                        cursor, runtime.ref.unit_id, runtime.next_ordinal
                    )
                    await self.publisher.publish(
                        run_id, trial_id, SessionReady(session_id, next_turn.turn_id)
                    )
            await self.publisher.publish(
                run_id,
                trial_id,
                QueueSampled(0, len(ready), len(active), len(state.tasks)),
            )
            while admission_open and ready and len(state.tasks) < controller.max_in_flight:
                session_id = ready.pop(0)
                runtime = active[session_id]
                spec = await self._schedule_session_request(
                    run_id, trial_id, cursor, controller, runtime
                )
                task = asyncio.create_task(self._execute(run_id, trial_id, spec))
                state.tasks.add(task)
                task_sessions[task] = session_id
                state.max_in_flight = max(state.max_in_flight, len(state.tasks))
            if state.tasks:
                wait_started = time.perf_counter_ns()
                done = await self._wait_session_tasks_or_timer(state.tasks, thinking)
                state.scheduler_wait_ns += time.perf_counter_ns() - wait_started
                for task in done:
                    state.tasks.remove(task)
                    session_id = task_sessions.pop(task)
                    runtime = active[session_id]
                    result = task.result()
                    self._record_result(state, result)
                    current_turn, continues = await self._advance_session(
                        run_id, trial_id, controller, state, runtime, result
                    )
                    if not continues:
                        del active[session_id]
                        continue
                    next_turn = await self._fetch_turn(
                        cursor, runtime.ref.unit_id, runtime.next_ordinal
                    )
                    delay_ns = controller.think_time.delay_ns(current_turn, next_turn, result)
                    if delay_ns == 0:
                        ready.append(session_id)
                        await self.publisher.publish(
                            run_id, trial_id, SessionReady(session_id, next_turn.turn_id)
                        )
                    else:
                        due = self.clock.monotonic_ns() + delay_ns
                        timer_sequence += 1
                        heapq.heappush(thinking, (due, timer_sequence, session_id))
                        await self.publisher.publish(
                            run_id, trial_id, SessionThinking(session_id, due)
                        )
            elif thinking and admission_open:
                wait_started = time.perf_counter_ns()
                due_ns = thinking[0][0]
                if deadline_ns is not None:
                    due_ns = min(due_ns, deadline_ns)
                await self.clock.sleep_until(due_ns)
                state.scheduler_wait_ns += time.perf_counter_ns() - wait_started
            elif not ready and cursor.exhausted() and not active:
                break

    async def _expire_sessions(self, run_id, trial_id, active, ready, thinking, state) -> None:
        ready.clear()
        thinking.clear()
        for session_id, runtime in tuple(active.items()):
            state.sessions_failed += 1
            await self.publisher.publish(
                run_id,
                trial_id,
                SessionFailed(session_id, runtime.turns_completed, "duration_exhausted"),
            )
            del active[session_id]

    async def _wait_session_tasks_or_timer(self, tasks, thinking):
        waiters = set(tasks)
        timer = None
        if thinking:
            timer = asyncio.create_task(self.clock.sleep_until(thinking[0][0]))
            waiters.add(timer)
        done, _ = await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
        if timer is not None:
            done.discard(timer)
            if not timer.done():
                timer.cancel()
                await asyncio.gather(timer, return_exceptions=True)
        return {task for task in done if task in tasks}

    async def _run_fixed(self, run_id, trial_id, cursor, controller, state) -> None:
        origin_ns = self.clock.monotonic_ns()
        deadline_ns = None if controller.duration_ns is None else origin_ns + controller.duration_ns
        while True:
            await self._reap_ready(state)
            admission_open = deadline_ns is None or self.clock.monotonic_ns() < deadline_ns
            if not state.tasks and (cursor.exhausted() or not admission_open):
                break
            capacity = controller.available_slots(len(state.tasks))
            if admission_open and capacity and not cursor.exhausted():
                units = await self._fetch_units(cursor, capacity)
                for unit in units:
                    if deadline_ns is not None and self.clock.monotonic_ns() >= deadline_ns:
                        break
                    await self._dispatch(run_id, trial_id, unit, state)
            if state.tasks:
                await self._reap_one(state)
            elif admission_open and not cursor.exhausted():
                await asyncio.sleep(0)

    async def _run_rate(self, run_id, trial_id, cursor, controller, state) -> None:
        origin_ns = self.clock.monotonic_ns()
        pending = await self._fetch_one(cursor)
        while pending is not None:
            due_offset = controller.next_due_ns()
            if controller.duration_ns is not None and due_offset > controller.duration_ns:
                break
            await self.publisher.publish(run_id, trial_id, PermitCreated(due_offset))
            due_ns = origin_ns + due_offset
            await self._wait_until_or_completion(state, due_ns)
            await self._reap_ready(state)
            if len(state.tasks) < controller.max_in_flight:
                await self._dispatch(run_id, trial_id, pending, state)
                await self._sample_lag(run_id, trial_id, state, due_offset, due_ns)
                pending = await self._fetch_one(cursor)
            else:
                controller.unmet_permits += 1
                await self.publisher.publish(
                    run_id, trial_id, PermitUnmet(due_offset, "max_in_flight")
                )

    async def _run_historical(self, run_id, trial_id, cursor, controller, state) -> None:
        origin_ns = self.clock.monotonic_ns()
        pending = await self._fetch_one(cursor)
        while pending is not None:
            due_offset = controller.due_offset_ns(pending)
            due_ns = origin_ns + due_offset
            while len(state.tasks) >= controller.max_in_flight:
                await self._reap_one(state)
            await self._wait_until_or_completion(state, due_ns)
            await self._reap_ready(state)
            await self._dispatch(run_id, trial_id, pending, state)
            await self._sample_lag(run_id, trial_id, state, due_offset, due_ns)
            pending = await self._fetch_one(cursor)

    async def _dispatch(self, run_id, trial_id, unit, state) -> None:
        if not isinstance(unit, IndependentRequest):
            raise TypeError("current controllers require independent requests")
        spec = self._make_spec(run_id, trial_id, unit.request, unit.request.input)
        await self.publisher.publish(
            run_id, trial_id, RequestScheduled(spec.request_id, spec.source_request_id)
        )
        state.tasks.add(asyncio.create_task(self._execute(run_id, trial_id, spec)))
        state.max_in_flight = max(state.max_in_flight, len(state.tasks))

    async def _sample_lag(self, run_id, trial_id, state, due_offset, due_ns) -> None:
        lag = max(0, self.clock.monotonic_ns() - due_ns)
        state.max_dispatch_lag_ns = max(state.max_dispatch_lag_ns, lag)
        await self.publisher.publish(run_id, trial_id, ClientLagSampled(due_offset, lag))

    async def _fetch_one(self, cursor):
        if cursor.exhausted():
            return None
        units = await self._fetch_units(cursor, 1)
        return units[0] if units else None

    async def _fetch_units(self, cursor, max_units: int):
        max_units = min(max_units, self.fetch_max_units)
        method = getattr(cursor, "fetch_units_async", None)
        if method is not None:
            return await method(max_units, self.fetch_max_bytes)
        return cursor.fetch_units(max_units, self.fetch_max_bytes)

    @staticmethod
    async def _fetch_turn(cursor, unit_id: str, ordinal: int):
        method = getattr(cursor, "fetch_turn_async", None)
        if method is not None:
            return await method(unit_id, ordinal)
        return cursor.fetch_turn(unit_id, ordinal)

    async def _wait_until_or_completion(self, state: _RunState, due_ns: int) -> None:
        while self.clock.monotonic_ns() < due_ns:
            timer = asyncio.create_task(self.clock.sleep_until(due_ns))
            waiters = set(state.tasks)
            waiters.add(timer)
            wait_started = time.perf_counter_ns()
            done, _ = await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
            state.scheduler_wait_ns += time.perf_counter_ns() - wait_started
            if timer not in done:
                timer.cancel()
                await asyncio.gather(timer, return_exceptions=True)
            await self._reap_ready(state)

    async def _reap_ready(self, state: _RunState) -> None:
        done = {task for task in state.tasks if task.done()}
        if done:
            self._consume_done(state, done)

    async def _reap_one(self, state: _RunState) -> None:
        if not state.tasks:
            return
        wait_started = time.perf_counter_ns()
        done, _ = await asyncio.wait(state.tasks, return_when=asyncio.FIRST_COMPLETED)
        state.scheduler_wait_ns += time.perf_counter_ns() - wait_started
        self._consume_done(state, done)

    def _consume_done(self, state: _RunState, done) -> None:
        state.tasks.difference_update(done)
        for task in done:
            self._record_result(state, task.result())

    @staticmethod
    def _record_result(state: _RunState, result: RequestResult) -> None:
        state.total += 1
        if result.outcome is RequestOutcome.SUCCESS:
            state.succeeded += 1
        else:
            state.failed += 1

    def _make_spec(
        self,
        run_id,
        trial_id,
        request: RequestTemplate,
        request_input,
        session_id=None,
        turn_id=None,
    ) -> RequestSpec:
        return RequestSpec(
            run_id,
            trial_id,
            self.id_factory(),
            self.id_factory(),
            request.source_request_id,
            session_id,
            turn_id,
            request_input,
            request.max_output_tokens,
            self.publisher.monotonic_ns() - self.publisher.origin_ns,
            self.publisher.origin_ns,
        )

    async def _begin_session(self, run_id, trial_id, cursor, controller, state, unit):
        session_id = self.id_factory()
        first_turn = (
            await self._fetch_turn(cursor, unit.unit_id, 0)
            if controller.first_turn_state is not None
            else None
        )
        runtime = prepare_session_runtime(unit, session_id, controller, first_turn)
        state.sessions_started += 1
        await self.publisher.publish(run_id, trial_id, SessionStarted(session_id, unit.unit_id))
        if runtime.next_ordinal < runtime.end_ordinal:
            return runtime
        state.sessions_completed += 1
        await self.publisher.publish(run_id, trial_id, SessionCompleted(session_id, 0))
        return None

    async def _schedule_session_request(
        self, run_id, trial_id, cursor, controller, runtime
    ) -> RequestSpec:
        turn = runtime.current_turn or await self._fetch_turn(
            cursor, runtime.ref.unit_id, runtime.next_ordinal
        )
        request_input = runtime.current_input or controller.context.build(
            runtime.context_state, turn
        )
        runtime.current_turn, runtime.current_input = turn, request_input
        spec = self._make_spec(
            run_id,
            trial_id,
            turn.request,
            request_input,
            runtime.session_id,
            turn.turn_id,
        )
        await self.publisher.publish(
            run_id, trial_id, RequestScheduled(spec.request_id, spec.source_request_id)
        )
        return spec

    async def _advance_session(self, run_id, trial_id, controller, state, runtime, result):
        current_turn = runtime.current_turn
        assert current_turn is not None
        succeeded = result.outcome is RequestOutcome.SUCCESS
        action = None if succeeded else controller.error_policy.on_error(runtime.turn_failures)
        if succeeded:
            runtime.turns_completed, runtime.turn_failures = runtime.turns_completed + 1, 0
            controller.context.on_result(runtime.context_state, current_turn, result)
        elif action is SessionErrorAction.RETRY_TURN:
            runtime.turn_failures += 1
        else:
            runtime.turn_failures = 0
        if succeeded or action is SessionErrorAction.SKIP_TURN:
            runtime.next_ordinal += 1
            runtime.current_turn = runtime.current_input = None
        if (
            succeeded or action in {SessionErrorAction.SKIP_TURN, SessionErrorAction.RETRY_TURN}
        ) and (runtime.next_ordinal < runtime.end_ordinal):
            return current_turn, True
        if succeeded or action is SessionErrorAction.SKIP_TURN:
            state.sessions_completed += 1
            payload = SessionCompleted(runtime.session_id, runtime.turns_completed)
        else:
            state.sessions_failed += 1
            payload = SessionFailed(runtime.session_id, runtime.turns_completed, result.error_code)
        await self.publisher.publish(run_id, trial_id, payload)
        if action is SessionErrorAction.ABORT_TRIAL:
            raise RuntimeError(f"error policy aborted trial after {result.error_code}")
        return current_turn, False

    async def _execute(self, run_id, trial_id, spec: RequestSpec) -> RequestResult:
        started = self.publisher.monotonic_ns() - self.publisher.origin_ns
        await self.publisher.publish(run_id, trial_id, RequestStarted(spec.request_id))
        observer = _FirstOutputObserver(self.publisher, run_id, trial_id, spec.request_id)
        try:
            try:
                result = await self.client.execute(spec, observer)
            except Exception as error:
                result = RequestResult(
                    spec,
                    RequestOutcome.CLIENT_ERROR,
                    0,
                    0,
                    None,
                    0,
                    error_code=type(error).__name__,
                    error_message=str(error),
                )
            await observer.finish()
        except asyncio.CancelledError:
            await observer.cancel()
            result = RequestResult(
                spec,
                RequestOutcome.CANCELLED,
                spec.scheduled_offset_ns,
                started,
                None,
                self.publisher.monotonic_ns() - self.publisher.origin_ns,
            )
            await self.publisher.publish(
                run_id, trial_id, RequestCancelled(spec.request_id, result)
            )
            raise
        payload = (
            RequestCompleted(spec.request_id, result)
            if result.outcome is RequestOutcome.SUCCESS
            else RequestFailed(spec.request_id, result)
        )
        await self.publisher.publish(run_id, trial_id, payload)
        return result


class _FirstOutputObserver:
    def __init__(self, publisher, run_id, trial_id, request_id) -> None:
        self.publisher, self.run_id, self.trial_id = publisher, run_id, trial_id
        self.request_id, self.task = request_id, None

    def on_first_output(self, offset_ns: int) -> None:
        if self.task is None:
            self.task = asyncio.create_task(
                self.publisher.publish(
                    self.run_id,
                    self.trial_id,
                    FirstOutputReceived(self.request_id, offset_ns),
                    phase=self.publisher.default_phase,
                )
            )

    def on_token(self, offset_ns: int) -> None:
        pass

    async def finish(self) -> None:
        if self.task is not None:
            await self.task

    async def cancel(self) -> None:
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)


_CONTROLLER_ROUTES = MappingProxyType(
    {
        FixedConcurrencyController: (LoadEngine._run_fixed, None),
        RequestRateController: (LoadEngine._run_rate, "unmet_permits"),
        HistoricalReplayController: (LoadEngine._run_historical, None),
        FixedActiveSessionsController: (LoadEngine._run_fixed_sessions, None),
        SessionRequestRateController: (run_session_request_rate, "unmet_permits"),
        LegacyClientLanesController: (run_legacy_client_lanes, None),
    }
)
