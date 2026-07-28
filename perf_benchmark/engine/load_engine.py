from __future__ import annotations
import asyncio
import heapq
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Callable
from perf_benchmark.core.events import (
    AdmissionTerminalOutcome,
    ClientLagSampled,
    PermitCreated,
    PermitUnmet,
    RequestCancelled,
    RequestCompleted,
    RequestFailed,
    RequestRetried,
    RequestAdmissionTerminated,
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
    IndependentRequest,
    RequestTemplate,
    SessionErrorAction,
)
from perf_benchmark.core.runtime import (
    DrainTimeoutError,
    RequestLifecycle,
    RequestLifecycleState,
    RequestOutcome,
    RequestResult,
    RequestSpec,
)
from perf_benchmark.engine.clock import SystemClock
from perf_benchmark.engine.arrival import (
    ControlCommand,
    DispatchAvailable,
    SchedulePending,
    SchedulerSnapshot,
)
from perf_benchmark.engine.admission import (
    AdmitRequest,
    DeferRequest,
    RejectRequest,
    RequestAdmissionSnapshot,
)
from perf_benchmark.engine.events import EventPublisher
from perf_benchmark.engine.observers import build_response_observer
from perf_benchmark.engine.session import prepare_session_runtime
from perf_benchmark.engine.trial import (
    AdmitRequest as TrialAdmitRequest,
    AttemptCompletionRef,
    CandidateKind,
    CandidateRef,
    CompleteRequest,
    SchedulingSnapshot,
    SnapshotCause,
    TrialInput,
)


@dataclass(frozen=True, slots=True)
class TrialSummary:
    total: int
    succeeded: int
    failed: int
    attempts: int
    admitted: int
    rejected: int
    expired: int
    max_in_flight: int


@dataclass(frozen=True, slots=True)
class _BufferedIndependentRequest:
    candidate: CandidateRef
    unit: IndependentRequest


@dataclass(frozen=True, slots=True)
class _TrialAttempt:
    dispatch_sequence: int
    candidate: CandidateRef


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
    unmet_permits: int = 0
    admitted: int = 0
    rejected: int = 0
    expired: int = 0
    max_event_loop_lag_ns: int = 0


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
        lifecycle_observer=None,
        response_observers=(),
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
        self.lifecycle_observer = lifecycle_observer
        self.response_observers = response_observers

    async def run_trial(self, trial: TrialInput) -> TrialSummary:
        if not trial.policy.capacity_driven or trial.limits.max_active_sessions:
            raise NotImplementedError(
                "run_trial currently supports fixed-concurrency independent requests"
            )

        state = _RunState()
        buffered: deque[_BufferedIndependentRequest] = deque()
        attempts: dict[asyncio.Task[RequestResult], _TrialAttempt] = {}
        dispatch_sequence = 0
        candidate_sequence = 0
        try:
            while True:
                now_ns = self.clock.monotonic_ns()
                completed = self._ordered_trial_completions(attempts)

                if not completed and not buffered and not trial.cursor.exhausted():
                    fetched = await trial.cursor.fetch_units_async(
                        trial.limits.max_buffered_units,
                        trial.limits.max_buffered_bytes,
                    )
                    for unit in fetched:
                        if not isinstance(unit, IndependentRequest):
                            raise TypeError(
                                "fixed-concurrency Trial requires independent requests"
                            )
                        buffered.append(
                            _BufferedIndependentRequest(
                                CandidateRef(
                                    unit.request.source_request_id,
                                    generation=candidate_sequence,
                                    kind=CandidateKind.INDEPENDENT,
                                ),
                                unit,
                            )
                        )
                        candidate_sequence += 1
                    completed = self._ordered_trial_completions(attempts)

                if completed:
                    task, attempt = completed[0]
                    result = task.result()
                    completion = AttemptCompletionRef(
                        result.spec.attempt_id,
                        generation=attempt.candidate.generation,
                        candidate=attempt.candidate,
                        succeeded=result.outcome is RequestOutcome.SUCCESS,
                    )
                    command = trial.policy.decide(
                        SchedulingSnapshot(
                            SnapshotCause.ATTEMPT_COMPLETION,
                            now_ns,
                            len(attempts),
                            0,
                            completion=completion,
                        )
                    )
                    if command != CompleteRequest(completion):
                        raise ValueError(
                            "fixed-concurrency completion policy returned an invalid command"
                        )
                    self._record_result(state, result)
                    await self._publish_result(trial.run_id, trial.trial_id, result)
                    del attempts[task]
                    state.tasks.remove(task)
                    del command, completed, completion, result, task, attempt
                    continue

                if buffered and len(attempts) < trial.limits.max_in_flight:
                    pending = buffered[0]
                    command = trial.policy.decide(
                        SchedulingSnapshot(
                            SnapshotCause.INDEPENDENT_ADMISSION,
                            now_ns,
                            len(attempts),
                            0,
                            candidate=pending.candidate,
                        )
                    )
                    if command != TrialAdmitRequest(pending.candidate):
                        raise ValueError(
                            "fixed-concurrency admission policy must admit the candidate"
                        )
                    buffered.popleft()
                    request_id = self.id_factory()
                    lifecycle = RequestLifecycle(request_id, self.lifecycle_observer)
                    for phase in (
                        RequestLifecycleState.READY,
                        RequestLifecycleState.ADMISSION_PENDING,
                        RequestLifecycleState.ADMITTED,
                    ):
                        lifecycle.transition(phase)
                    spec = self._make_spec(
                        trial.run_id,
                        trial.trial_id,
                        pending.unit.request,
                        pending.unit.request.input,
                        request_id=request_id,
                    )
                    task = await self._start_request(
                        trial.run_id,
                        trial.trial_id,
                        spec,
                        state,
                        lifecycle=lifecycle,
                        publish_result=False,
                    )
                    attempts[task] = _TrialAttempt(dispatch_sequence, pending.candidate)
                    dispatch_sequence += 1
                    state.admitted += 1
                    continue

                if attempts:
                    await asyncio.wait(attempts, return_when=asyncio.FIRST_COMPLETED)
                    continue
                if buffered:
                    raise RuntimeError("fixed-concurrency Trial made no scheduling progress")
                if trial.cursor.exhausted():
                    break
                raise RuntimeError("bounded cursor returned no units before exhaustion")
        except BaseException:
            for task in attempts:
                task.cancel()
            await asyncio.gather(*attempts, return_exceptions=True)
            state.tasks.clear()
            attempts.clear()
            raise

        return TrialSummary(
            total=state.total,
            succeeded=state.succeeded,
            failed=state.failed,
            attempts=dispatch_sequence,
            admitted=state.admitted,
            rejected=state.rejected,
            expired=state.expired,
            max_in_flight=state.max_in_flight,
        )

    @staticmethod
    def _ordered_trial_completions(
        attempts: dict[asyncio.Task[RequestResult], _TrialAttempt],
    ) -> list[tuple[asyncio.Task[RequestResult], _TrialAttempt]]:
        return sorted(
            (item for item in attempts.items() if item[0].done()),
            key=lambda item: item[1].dispatch_sequence,
        )

    async def run(
        self, *, run_id: str, trial_id: str, cursor, controller, drain_timeout_s: float = 60
    ) -> _RunState:
        state = _RunState()
        lag_probe = _EventLoopLagProbe(self.event_loop_probe_interval_s)
        lag_task = asyncio.create_task(lag_probe.run())
        await asyncio.sleep(0)
        try:
            if hasattr(controller, "decide"):
                await self._run_independent_commands(run_id, trial_id, cursor, controller, state)
            else:
                driver = getattr(controller, "drive", None)
                if driver is None:
                    raise TypeError("workload controller has no scheduler interface")
                await driver(self, run_id, trial_id, cursor, state)
            state.unmet_permits = getattr(controller, "unmet_permits", 0)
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
        state.max_event_loop_lag_ns = lag_probe.maximum_ns
        return state

    async def _drain(self, state) -> None:
        while state.tasks:
            await self._reap_one(state)

    @staticmethod
    async def _cancel(state) -> None:
        for task in state.tasks:
            task.cancel()
        await asyncio.gather(*state.tasks, return_exceptions=True)
        state.tasks.clear()

    async def _run_independent_commands(
        self, run_id, trial_id, cursor, controller, state
    ) -> None:
        origin_ns = self.clock.monotonic_ns()
        duration_s = getattr(controller, "duration_s", None)
        trial_boundary_ns = (
            None if duration_s is None else origin_ns + int(duration_s * 1e9)
        )
        admission = controller.admission
        pending = None
        while True:
            await self._reap_ready(state)
            command = controller.decide(
                SchedulerSnapshot(
                    self.clock.monotonic_ns() - origin_ns,
                    len(state.tasks),
                    cursor.exhausted(),
                    pending,
                )
            )
            if command is ControlCommand.STOP:
                return
            if command is ControlCommand.WAIT:
                await self._reap_one(state)
                continue
            if command is ControlCommand.LOAD_NEXT:
                pending = await self._fetch_one(cursor)
                if pending is None:
                    return
                continue
            if isinstance(command, DispatchAvailable):
                pending = await self._apply_dispatch_available(
                    run_id,
                    trial_id,
                    cursor,
                    state,
                    pending,
                    command,
                    origin_ns,
                    admission,
                    trial_boundary_ns,
                )
                continue
            if not isinstance(command, SchedulePending):
                raise TypeError(f"unsupported scheduler command: {type(command)!r}")
            if command.expire_if_full:
                await self.publisher.publish(
                    run_id, trial_id, PermitCreated(command.due_offset_ns)
                )
            if not command.expire_if_full:
                while len(state.tasks) >= command.max_in_flight:
                    await self._reap_one(state)
            due_ns = origin_ns + command.due_offset_ns
            await self._wait_until_or_completion(state, due_ns)
            await self._reap_ready(state)
            if len(state.tasks) < command.max_in_flight:
                await self._dispatch(
                    run_id,
                    trial_id,
                    pending,
                    state,
                    admission,
                    trial_boundary_ns,
                )
                await self._sample_lag(
                    run_id, trial_id, state, command.due_offset_ns, due_ns
                )
                pending = None
            else:
                controller.unmet_permits += 1
                await self.publisher.publish(
                    run_id,
                    trial_id,
                    PermitUnmet(command.due_offset_ns, "max_in_flight"),
                )

    async def _apply_dispatch_available(
        self,
        run_id,
        trial_id,
        cursor,
        state,
        pending,
        command,
        origin_ns,
        admission,
        trial_boundary_ns,
    ):
        units = [] if pending is None else [pending]
        remaining = command.limit - len(units)
        if remaining:
            units.extend(await self._fetch_units(cursor, remaining))
        deadline_ns = (
            None
            if command.deadline_offset_ns is None
            else origin_ns + command.deadline_offset_ns
        )
        for unit in units:
            if deadline_ns is not None and self.clock.monotonic_ns() >= deadline_ns:
                break
            await self._dispatch(
                run_id, trial_id, unit, state, admission, trial_boundary_ns
            )
        return None

    async def _dispatch(
        self, run_id, trial_id, unit, state, admission, trial_boundary_ns
    ) -> None:
        if not isinstance(unit, IndependentRequest):
            raise TypeError("current controllers require independent requests")
        request_id = self.id_factory()
        lifecycle = RequestLifecycle(request_id, self.lifecycle_observer)
        lifecycle.transition(RequestLifecycleState.READY)
        while True:
            lifecycle.transition(RequestLifecycleState.ADMISSION_PENDING)
            snapshot = RequestAdmissionSnapshot(
                self.clock.monotonic_ns(),
                request_id,
                unit.request.source_request_id,
                len(state.tasks),
            )
            command = admission.decide(snapshot)
            if not isinstance(command, (AdmitRequest, DeferRequest, RejectRequest)):
                raise TypeError(
                    f"unsupported request admission command: {type(command)!r}"
                )
            if command.request_id != request_id:
                raise ValueError("admission command does not match the pending request")
            if isinstance(command, AdmitRequest):
                lifecycle.transition(RequestLifecycleState.ADMITTED)
                state.admitted += 1
                spec = self._make_spec(
                    run_id,
                    trial_id,
                    unit.request,
                    unit.request.input,
                    request_id=request_id,
                )
                await self._start_request(
                    run_id, trial_id, spec, state, lifecycle=lifecycle
                )
                return
            if isinstance(command, RejectRequest):
                lifecycle.transition(RequestLifecycleState.REJECTED)
                state.total += 1
                state.rejected += 1
                await self.publisher.publish(
                    run_id,
                    trial_id,
                    RequestAdmissionTerminated(
                        request_id,
                        unit.request.source_request_id,
                        AdmissionTerminalOutcome.REJECTED,
                        command.reason,
                    ),
                )
                return
            if not isinstance(command, DeferRequest):
                raise AssertionError("typed admission command was not handled")
            if command.due_ns <= snapshot.now_ns:
                raise ValueError("defer due_ns must be in the future")
            lifecycle.transition(RequestLifecycleState.DEFERRED)
            wake_ns = (
                command.due_ns
                if trial_boundary_ns is None
                else min(command.due_ns, trial_boundary_ns)
            )
            await self._wait_until_or_completion(state, wake_ns)
            if (
                trial_boundary_ns is not None
                and self.clock.monotonic_ns() >= trial_boundary_ns
            ):
                lifecycle.transition(RequestLifecycleState.EXPIRED)
                state.total += 1
                state.expired += 1
                await self.publisher.publish(
                    run_id,
                    trial_id,
                    RequestAdmissionTerminated(
                        request_id,
                        unit.request.source_request_id,
                        AdmissionTerminalOutcome.EXPIRED,
                        "trial_boundary",
                    ),
                )
                return
            lifecycle.transition(RequestLifecycleState.READY)

    async def _start_request(
        self, run_id, trial_id, spec, state, lifecycle=None, *, publish_result=True
    ):
        if lifecycle is None:
            lifecycle = RequestLifecycle(spec.request_id, self.lifecycle_observer)
            for phase in (
                RequestLifecycleState.READY,
                RequestLifecycleState.ADMISSION_PENDING,
                RequestLifecycleState.ADMITTED,
            ):
                lifecycle.transition(phase)
        lifecycle.transition(RequestLifecycleState.SCHEDULED)
        await self.publisher.publish(
            run_id, trial_id, RequestScheduled(spec.request_id, spec.source_request_id)
        )
        task = asyncio.create_task(
            self._execute(
                run_id, trial_id, spec, lifecycle, publish_result=publish_result
            )
        )
        task.add_done_callback(
            lambda item: (
                lifecycle.transition(
                    RequestLifecycleState.CANCELLED
                    if item.cancelled()
                    else RequestLifecycleState.FAILED
                )
                if lifecycle.state
                not in {
                    RequestLifecycleState.REJECTED,
                    RequestLifecycleState.SUCCEEDED,
                    RequestLifecycleState.FAILED,
                    RequestLifecycleState.TIMED_OUT,
                    RequestLifecycleState.CANCELLED,
                }
                else None
            )
        )
        state.tasks.add(task)
        state.max_in_flight = max(state.max_in_flight, len(state.tasks))
        return task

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
    def _record_result(
        state: _RunState, result: RequestResult, *, terminal: bool = True
    ) -> None:
        if not terminal:
            return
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
        request_id=None,
    ) -> RequestSpec:
        return RequestSpec(
            run_id,
            trial_id,
            request_id or self.id_factory(),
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
            runtime.current_request_id,
        )
        runtime.current_request_id = spec.request_id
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
            runtime.current_turn = runtime.current_input = runtime.current_request_id = None
        if (
            succeeded or action in {SessionErrorAction.SKIP_TURN, SessionErrorAction.RETRY_TURN}
        ) and (runtime.next_ordinal < runtime.end_ordinal):
            return current_turn, True, None, False
        if succeeded or action is SessionErrorAction.SKIP_TURN:
            state.sessions_completed += 1
            payload = SessionCompleted(runtime.session_id, runtime.turns_completed)
        else:
            state.sessions_failed += 1
            payload = SessionFailed(runtime.session_id, runtime.turns_completed, result.error_code)
        return current_turn, False, payload, action is SessionErrorAction.ABORT_TRIAL

    async def _complete_session_task(
        self,
        run_id,
        trial_id,
        cursor,
        controller,
        state,
        task,
        task_sessions,
        active,
        ready,
        thinking,
        timer_sequence,
    ):
        state.tasks.remove(task)
        session_id = task_sessions.pop(task)
        runtime = active[session_id]
        result = task.result()
        current_turn, continues, session_terminal, abort_trial = await self._advance_session(
            run_id, trial_id, controller, state, runtime, result
        )
        retrying = (
            continues
            and result.outcome is not RequestOutcome.SUCCESS
            and runtime.current_request_id == result.spec.request_id
        )
        self._record_result(state, result, terminal=not retrying)
        await self._publish_result(
            run_id, trial_id, result, logical_terminal=not retrying
        )
        if retrying:
            await self.publisher.publish(
                run_id,
                trial_id,
                RequestRetried(result.spec.request_id, result.spec.attempt_id),
            )
        if session_terminal is not None:
            await self.publisher.publish(run_id, trial_id, session_terminal)
        if abort_trial:
            raise RuntimeError(f"error policy aborted trial after {result.error_code}")
        if not continues:
            ready.remove(session_id)
            del active[session_id]
            return timer_sequence
        next_turn = await self._fetch_turn(cursor, runtime.ref.unit_id, runtime.next_ordinal)
        delay_ns = controller.think_time.delay_ns(current_turn, next_turn, result)
        if delay_ns == 0:
            ready.add(session_id)
            await self.publisher.publish(
                run_id, trial_id, SessionReady(session_id, next_turn.turn_id)
            )
        else:
            timer_sequence += 1
            due = self.clock.monotonic_ns() + delay_ns
            heapq.heappush(thinking, (due, timer_sequence, session_id))
            await self.publisher.publish(run_id, trial_id, SessionThinking(session_id, due))
        return timer_sequence

    async def _execute(
        self,
        run_id,
        trial_id,
        spec: RequestSpec,
        lifecycle: RequestLifecycle,
        *,
        publish_result: bool = True,
    ) -> RequestResult:
        lifecycle.transition(RequestLifecycleState.IN_FLIGHT)
        started = self.publisher.monotonic_ns() - self.publisher.origin_ns
        await self.publisher.publish(run_id, trial_id, RequestStarted(spec.request_id))
        observer = build_response_observer(
            self.publisher,
            run_id,
            trial_id,
            spec.request_id,
            on_streaming=lambda: (
                lifecycle.transition(RequestLifecycleState.STREAMING)
                if lifecycle.state is RequestLifecycleState.IN_FLIGHT
                else None
            ),
            plugins=self.response_observers,
        )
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
        terminal = {
            RequestOutcome.SUCCESS: RequestLifecycleState.SUCCEEDED,
            RequestOutcome.TIMEOUT: RequestLifecycleState.TIMED_OUT,
            RequestOutcome.CANCELLED: RequestLifecycleState.CANCELLED,
        }.get(result.outcome, RequestLifecycleState.FAILED)
        lifecycle.transition(terminal)
        if publish_result:
            await self._publish_result(run_id, trial_id, result)
        return result

    async def _publish_result(
        self, run_id, trial_id, result: RequestResult, *, logical_terminal: bool = True
    ) -> None:
        payload = (
            RequestCompleted(result.spec.request_id, result, logical_terminal)
            if result.outcome is RequestOutcome.SUCCESS
            else RequestFailed(result.spec.request_id, result, logical_terminal)
        )
        await self.publisher.publish(run_id, trial_id, payload)
