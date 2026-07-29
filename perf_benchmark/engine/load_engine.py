from __future__ import annotations
import asyncio
import heapq
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Callable
from perf_benchmark.core.events import (
    AdmissionTerminalOutcome,
    AdmissionTerminationReason,
    ClientLagSampled,
    PermitCreated,
    PermitUnmet,
    QueueSampled,
    RequestCancelled,
    RequestCompleted,
    RequestFailed,
    RequestRetried,
    RequestAdmissionTerminated,
    RequestScheduled,
    RequestStarted,
    SchedulerInvariantCode,
    SchedulerInvariantFailed,
    SessionCompleted,
    SessionFailed,
    SessionReady,
    SessionStarted,
    SessionThinking,
    TrialDrainTimedOut,
    TrialDraining,
    RunPhase,
)
from perf_benchmark.core.memory import BYTES_PER_MB, format_mb
from perf_benchmark.core.models import (
    ConversationTraceRef,
    IndependentRequest,
    RequestTemplate,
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
from perf_benchmark.engine.events import EventPublisher
from perf_benchmark.engine.observers import build_response_observer
from perf_benchmark.engine.runtime_state import (
    RunState,
    observe_runtime_references,
    runtime_reference_counts,
)
from perf_benchmark.engine.session import ContextState, SessionRuntime
from perf_benchmark.engine.trial import (
    AbortTrial,
    ActivateSession,
    AdmitRequest as TrialAdmitRequest,
    AdvanceSession,
    ArrivalMode,
    AttemptCompletionRef,
    CandidateKind,
    CandidateRef,
    CompleteRequest,
    DeferRequest as TrialDeferRequest,
    DispatchTurn,
    EndSession,
    RejectRequest as TrialRejectRequest,
    RetryTurn,
    SchedulingReason,
    SchedulingSnapshot,
    SnapshotCause,
    TrialInput,
)


_TRIAL_CANDIDATE_COMMANDS = (
    ActivateSession,
    TrialAdmitRequest,
    TrialDeferRequest,
    TrialRejectRequest,
    DispatchTurn,
)
_TRIAL_COMPLETION_COMMANDS = (
    CompleteRequest,
    RetryTurn,
    AdvanceSession,
    EndSession,
    AbortTrial,
)
_TRIAL_COMMANDS = _TRIAL_CANDIDATE_COMMANDS + _TRIAL_COMPLETION_COMMANDS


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
    unmet_permits: int = 0
    max_dispatch_lag_ns: int = 0
    sessions_started: int = 0
    sessions_completed: int = 0
    sessions_failed: int = 0
    max_active_sessions: int = 0
    max_buffered_units: int = 0
    max_context_mb: float = 0.0
    max_buffered_mb: float = 0.0
    max_attempt_tasks: int = field(default=0, compare=False)
    max_timer_references: int = field(default=0, compare=False)
    max_session_references: int = field(default=0, compare=False)
    remaining_attempt_tasks: int = field(default=0, compare=False)
    remaining_timer_references: int = field(default=0, compare=False)
    remaining_session_references: int = field(default=0, compare=False)
    scheduler_wait_ns: int = field(default=0, compare=False)
    max_event_loop_lag_ns: int = field(default=0, compare=False)


class SchedulerInvariantError(RuntimeError):
    def __init__(self, code: SchedulerInvariantCode) -> None:
        self.code = code
        super().__init__(code.value)


class _AdmissionDisposition(str, Enum):
    ADMITTED = "admitted"
    REJECTED = "rejected"
    DEFERRED = "deferred"


class _PermitUnmetReason(str, Enum):
    MAX_IN_FLIGHT = "max_in_flight"
    CANDIDATE_BOUND = "candidate_bound"
    CANDIDATE_UNAVAILABLE = "candidate_unavailable"
    SOURCE_EXHAUSTED = "source_exhausted"
    ADMISSION_DEFERRED = "admission_deferred"
    ALL_SESSIONS_THINKING = "all_sessions_thinking"
    MAX_ACTIVE_SESSIONS = "max_active_sessions"
    SESSION_ARRIVAL_NOT_DUE = "session_arrival_not_due"
    TRIAL_BOUNDARY = "trial_boundary"


class _SessionTerminalCode(str, Enum):
    DURATION_EXHAUSTED = "duration_exhausted"
    DRAIN_TIMEOUT = "drain_timeout"
    SCHEDULER_INVARIANT = "scheduler_invariant"
    TRIAL_CANCELLED = "trial_cancelled"
    TRIAL_FAILED = "trial_failed"


@dataclass(slots=True)
class _BufferedIndependentRequest:
    candidate: CandidateRef
    unit: IndependentRequest
    request_id: str | None = None
    lifecycle: RequestLifecycle | None = None


@dataclass(frozen=True, slots=True)
class _BufferedSession:
    candidate: CandidateRef
    unit: ConversationTraceRef


@dataclass(frozen=True, slots=True)
class _TrialAttempt:
    dispatch_sequence: int
    candidate: CandidateRef


@dataclass(frozen=True, slots=True)
class _ScheduledCandidateArrival:
    due_offset_ns: int
    candidate_generation: int


@dataclass(slots=True)
class _IndependentTrialRuntime:
    state: RunState
    boundary_ns: int | None
    origin_ns: int
    buffered: deque[_BufferedIndependentRequest] = field(default_factory=deque)
    deferred: list[tuple[int, int, _BufferedIndependentRequest]] = field(
        default_factory=list
    )
    attempts: dict[asyncio.Task[RequestResult], _TrialAttempt] = field(
        default_factory=dict
    )
    dispatch_sequence: int = 0
    candidate_sequence: int = 0
    timer_sequence: int = 0
    pending_bytes: int = 0
    next_permit_offset_ns: int | None = None
    scheduled_candidate_arrival: _ScheduledCandidateArrival | None = None
    pending_lag_offset_ns: int | None = None
    drain_deadline_ns: int | None = None
    source_drain_deadline_ns: int | None = None


@dataclass(slots=True)
class _SessionTrialRuntime:
    state: RunState
    boundary_ns: int | None
    origin_ns: int
    buffered: deque[_BufferedSession] = field(default_factory=deque)
    active: dict[str, SessionRuntime] = field(default_factory=dict)
    ready: deque[CandidateRef] = field(default_factory=deque)
    thinking: list[tuple[int, int, CandidateRef]] = field(default_factory=list)
    attempts: dict[asyncio.Task[RequestResult], _TrialAttempt] = field(
        default_factory=dict
    )
    dispatch_sequence: int = 0
    candidate_sequence: int = 0
    timer_sequence: int = 0
    drain_deadline_ns: int | None = None
    pending_bytes: int = 0
    next_permit_offset_ns: int | None = None
    active_permit_offset_ns: int | None = None
    permit_turn_candidate: CandidateRef | None = None
    pending_lag_offset_ns: int | None = None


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
        event_loop_probe_interval_s: float = 0.1,
        clock=None,
        lifecycle_observer=None,
        response_observers=(),
    ) -> None:
        self.client = client
        self.publisher = publisher
        self.id_factory = id_factory or (lambda: uuid.uuid4().hex)
        if event_loop_probe_interval_s <= 0:
            raise ValueError("event loop probe interval must be positive")
        self.event_loop_probe_interval_s = event_loop_probe_interval_s
        self.clock = clock or SystemClock()
        self.lifecycle_observer = lifecycle_observer
        self.response_observers = response_observers

    async def run_trial(self, trial: TrialInput) -> TrialSummary:
        arrival_mode = trial.policy.arrival_mode
        session_trial = trial.limits.max_active_sessions > 0
        if session_trial and arrival_mode not in {
            ArrivalMode.CAPACITY,
            ArrivalMode.PERMIT,
        }:
            raise NotImplementedError(
                "run_trial does not support candidate-driven Session workloads"
            )
        origin_ns = self.clock.monotonic_ns()
        runtime = (
            _SessionTrialRuntime(
                RunState(),
                None if trial.duration_ns is None else origin_ns + trial.duration_ns,
                origin_ns,
            )
            if session_trial
            else _IndependentTrialRuntime(
                RunState(),
                None if trial.duration_ns is None else origin_ns + trial.duration_ns,
                origin_ns,
            )
        )
        if arrival_mode is ArrivalMode.PERMIT:
            self._schedule_next_trial_permit(trial, runtime)
        lag_probe = _EventLoopLagProbe(self.event_loop_probe_interval_s)
        lag_task = asyncio.create_task(lag_probe.run())
        try:
            await asyncio.sleep(0)
            while True:
                now_ns = self.clock.monotonic_ns()
                if (
                    session_trial
                    or arrival_mode is not ArrivalMode.CAPACITY
                    or runtime.deferred
                ):
                    observe_runtime_references(runtime)
                if runtime.pending_lag_offset_ns is not None:
                    await self._sample_trial_lag(
                        trial, runtime, runtime.pending_lag_offset_ns, now_ns
                    )
                    runtime.pending_lag_offset_ns = None
                completed = self._ordered_trial_completions(runtime.attempts)

                if not completed and self._trial_boundary_reached(runtime, now_ns):
                    if arrival_mode is ArrivalMode.PERMIT:
                        await self._terminalize_overdue_trial_permits(trial, runtime)
                    if session_trial:
                        if await self._drain_session_trial_boundary(trial, runtime, now_ns):
                            break
                        continue
                    if await self._drain_trial_boundary(trial, runtime, now_ns):
                        break
                    continue

                if not completed:
                    if session_trial:
                        await self._activate_session_trial_timers(trial, runtime, now_ns)
                        await self._fill_session_trial_buffer(trial, runtime)
                    else:
                        self._activate_trial_timers(
                            runtime,
                            now_ns,
                            candidate_due=arrival_mode is ArrivalMode.CANDIDATE_DUE,
                        )
                        await self._fill_trial_buffer(trial, runtime)
                    if not session_trial and arrival_mode is ArrivalMode.CANDIDATE_DUE:
                        self._schedule_next_candidate_arrival(trial, runtime)
                    completed = self._ordered_trial_completions(runtime.attempts)

                if completed:
                    if session_trial:
                        await self._complete_session_trial_attempt(
                            trial, runtime, now_ns, *completed[0]
                        )
                    else:
                        await self._complete_trial_attempt(
                            trial, runtime, now_ns, *completed[0]
                        )
                    continue

                if session_trial and self._session_trial_finished(trial, runtime):
                    break

                if (
                    session_trial
                    and arrival_mode is ArrivalMode.CAPACITY
                    and self._session_trial_has_decision(trial, runtime)
                ):
                    await self._apply_session_trial_decision(trial, runtime, now_ns)
                    continue

                if (
                    arrival_mode is ArrivalMode.PERMIT
                    and self._trial_permit_due(runtime, now_ns)
                ):
                    if session_trial:
                        await self._apply_session_trial_permit(
                            trial, runtime, now_ns
                        )
                    else:
                        await self._apply_trial_permit(trial, runtime, now_ns)
                    continue

                if (
                    not session_trial
                    and arrival_mode is ArrivalMode.CANDIDATE_DUE
                    and self._candidate_arrival_due(trial, runtime, now_ns)
                ):
                    disposition = await self._apply_trial_admission(
                        trial, runtime, now_ns
                    )
                    if disposition is not _AdmissionDisposition.DEFERRED:
                        scheduled = runtime.scheduled_candidate_arrival
                        runtime.scheduled_candidate_arrival = None
                        self._schedule_trial_lag_sample(
                            runtime, scheduled.due_offset_ns
                        )
                    continue

                if (
                    not session_trial
                    and arrival_mode is ArrivalMode.CAPACITY
                    and runtime.buffered
                    and len(runtime.attempts) < trial.limits.max_in_flight
                ):
                    await self._apply_trial_admission(trial, runtime, now_ns)
                    continue

                if (
                    not session_trial
                    and trial.cursor.exhausted()
                    and not runtime.buffered
                    and not runtime.deferred
                ):
                    if not runtime.attempts:
                        if runtime.next_permit_offset_ns is None:
                            break
                    else:
                        await self._wait_for_source_drain(trial, runtime, now_ns)
                        continue

                progress = (
                    await self._wait_for_session_trial_progress(trial, runtime)
                    if session_trial
                    else await self._wait_for_trial_progress(trial, runtime)
                )
                if not progress:
                    break
            if runtime.drain_deadline_ns is None:
                await self._begin_trial_drain(trial, runtime)
        except BaseException as error:
            if session_trial:
                await self._settle_session_trial_cleanup_attempts(
                    trial, runtime, error
                )
                await self._fail_remaining_trial_sessions(
                    trial,
                    runtime,
                    self._session_cleanup_error_code(error),
                    primary_error=error,
                )
            else:
                for task in runtime.attempts:
                    task.cancel()
                await asyncio.gather(*runtime.attempts, return_exceptions=True)
                runtime.state.tasks.clear()
                runtime.attempts.clear()
                await self._expire_identified_trial_requests(
                    trial, runtime, self._trial_cleanup_reason(error)
                )
            raise
        finally:
            await self._finish_trial_lag_probe(runtime, lag_probe, lag_task)
            for reference_name in (
                "scheduled_candidate_arrival",
                "next_permit_offset_ns",
                "active_permit_offset_ns",
                "permit_turn_candidate",
                "pending_lag_offset_ns",
            ):
                if hasattr(runtime, reference_name):
                    setattr(runtime, reference_name, None)

        remaining_attempt_tasks, remaining_timer_references, remaining_session_references = (
            runtime_reference_counts(runtime)
        )
        return TrialSummary(
            total=runtime.state.total,
            succeeded=runtime.state.succeeded,
            failed=runtime.state.failed,
            attempts=runtime.dispatch_sequence,
            admitted=runtime.state.admitted,
            rejected=runtime.state.rejected,
            expired=runtime.state.expired,
            max_in_flight=runtime.state.max_in_flight,
            unmet_permits=runtime.state.unmet_permits,
            max_dispatch_lag_ns=runtime.state.max_dispatch_lag_ns,
            sessions_started=runtime.state.sessions_started,
            sessions_completed=runtime.state.sessions_completed,
            sessions_failed=runtime.state.sessions_failed,
            max_active_sessions=runtime.state.max_active_sessions,
            max_buffered_units=runtime.state.max_buffered_units,
            max_context_mb=runtime.state.max_context_bytes / BYTES_PER_MB,
            max_buffered_mb=runtime.state.max_buffered_bytes / BYTES_PER_MB,
            max_attempt_tasks=runtime.state.max_in_flight,
            max_timer_references=runtime.state.max_timer_references,
            max_session_references=runtime.state.max_session_references,
            remaining_attempt_tasks=remaining_attempt_tasks,
            remaining_timer_references=remaining_timer_references,
            remaining_session_references=remaining_session_references,
            scheduler_wait_ns=runtime.state.scheduler_wait_ns,
            max_event_loop_lag_ns=runtime.state.max_event_loop_lag_ns,
        )

    @staticmethod
    def _trial_permit_due(runtime, now_ns: int) -> bool:
        if getattr(runtime, "active_permit_offset_ns", None) is not None:
            return True
        return runtime.next_permit_offset_ns is not None and now_ns >= (
            runtime.origin_ns + runtime.next_permit_offset_ns
        )

    @staticmethod
    def _candidate_arrival_due(trial, runtime, now_ns: int) -> bool:
        scheduled = runtime.scheduled_candidate_arrival
        if (
            scheduled is None
            or not runtime.buffered
            or len(runtime.attempts) >= trial.limits.max_in_flight
        ):
            return False
        pending = runtime.buffered[0]
        return (
            pending.candidate.generation == scheduled.candidate_generation
            and now_ns >= runtime.origin_ns + scheduled.due_offset_ns
        )

    @staticmethod
    def _schedule_next_candidate_arrival(trial, runtime) -> None:
        if runtime.scheduled_candidate_arrival is not None or not runtime.buffered:
            return
        candidate = runtime.buffered[0].candidate
        due_offset_ns = trial.policy.next_arrival_ns(candidate)
        if due_offset_ns < 0:
            raise ValueError("candidate arrival due offset must not be negative")
        runtime.scheduled_candidate_arrival = _ScheduledCandidateArrival(
            due_offset_ns, candidate.generation
        )

    @staticmethod
    def _schedule_next_trial_permit(trial, runtime) -> None:
        due_offset_ns = trial.policy.next_arrival_ns()
        if due_offset_ns < 0:
            raise ValueError("arrival due offset must not be negative")
        runtime.next_permit_offset_ns = (
            due_offset_ns
            if trial.duration_ns is None or due_offset_ns < trial.duration_ns
            else None
        )

    async def _terminalize_overdue_trial_permits(self, trial, runtime) -> None:
        if getattr(runtime, "active_permit_offset_ns", None) is not None:
            due_offset_ns = runtime.active_permit_offset_ns
            runtime.active_permit_offset_ns = None
            runtime.permit_turn_candidate = None
            await self._publish_unmet_trial_permit(
                trial,
                runtime,
                due_offset_ns,
                _PermitUnmetReason.TRIAL_BOUNDARY,
            )
        while runtime.next_permit_offset_ns is not None:
            due_offset_ns = runtime.next_permit_offset_ns
            runtime.next_permit_offset_ns = None
            await self.publisher.publish(
                trial.run_id, trial.trial_id, PermitCreated(due_offset_ns)
            )
            await self._publish_unmet_trial_permit(
                trial,
                runtime,
                due_offset_ns,
                _PermitUnmetReason.TRIAL_BOUNDARY,
            )
            self._schedule_next_trial_permit(trial, runtime)

    async def _apply_trial_permit(self, trial, runtime, now_ns: int) -> None:
        due_offset_ns = runtime.next_permit_offset_ns
        runtime.next_permit_offset_ns = None
        stop_permits = False
        await self.publisher.publish(
            trial.run_id, trial.trial_id, PermitCreated(due_offset_ns)
        )
        if len(runtime.attempts) >= trial.limits.max_in_flight:
            await self._publish_unmet_trial_permit(
                trial, runtime, due_offset_ns, _PermitUnmetReason.MAX_IN_FLIGHT
            )
        elif not runtime.buffered:
            reason = self._unavailable_trial_candidate_reason(trial, runtime)
            await self._publish_unmet_trial_permit(
                trial,
                runtime,
                due_offset_ns,
                reason,
            )
            stop_permits = (
                reason is _PermitUnmetReason.SOURCE_EXHAUSTED
                and trial.duration_ns is None
            )
        else:
            disposition = await self._apply_trial_admission(trial, runtime, now_ns)
            if disposition is _AdmissionDisposition.DEFERRED:
                await self._publish_unmet_trial_permit(
                    trial,
                    runtime,
                    due_offset_ns,
                    _PermitUnmetReason.ADMISSION_DEFERRED,
                )
            elif disposition is _AdmissionDisposition.ADMITTED:
                self._schedule_trial_lag_sample(runtime, due_offset_ns)
        if not stop_permits:
            self._schedule_next_trial_permit(trial, runtime)

    async def _apply_session_trial_permit(self, trial, runtime, now_ns: int) -> None:
        due_offset_ns = runtime.active_permit_offset_ns
        if due_offset_ns is None:
            due_offset_ns = runtime.next_permit_offset_ns
            runtime.next_permit_offset_ns = None
            runtime.active_permit_offset_ns = due_offset_ns
            await self.publisher.publish(
                trial.run_id, trial.trial_id, PermitCreated(due_offset_ns)
            )
        stop_permits = False
        if len(runtime.attempts) >= trial.limits.max_in_flight:
            await self._publish_unmet_trial_permit(
                trial, runtime, due_offset_ns, _PermitUnmetReason.MAX_IN_FLIGHT
            )
            runtime.active_permit_offset_ns = None
            runtime.permit_turn_candidate = None
        else:
            candidate = self._eligible_session_trial_candidate(
                trial,
                runtime,
                now_ns,
                allow_activation=runtime.permit_turn_candidate is None,
            )
            can_activate = candidate is not None
            ready = (
                (runtime.permit_turn_candidate,)
                if runtime.permit_turn_candidate is not None
                else tuple(runtime.ready)
            )
            if can_activate or ready:
                ready_count = len(runtime.ready)
                command = await self._apply_session_trial_decision(
                    trial,
                    runtime,
                    now_ns,
                    cause=SnapshotCause.SESSION_PERMIT,
                    candidate=candidate,
                    ready=ready,
                )
                if isinstance(command, DispatchTurn):
                    self._schedule_trial_lag_sample(runtime, due_offset_ns)
                    runtime.active_permit_offset_ns = None
                    runtime.permit_turn_candidate = None
                elif isinstance(command, ActivateSession):
                    runtime.permit_turn_candidate = (
                        runtime.ready[-1]
                        if len(runtime.ready) > ready_count
                        else None
                    )
                    if runtime.permit_turn_candidate is None:
                        await self._publish_unmet_trial_permit(
                            trial,
                            runtime,
                            due_offset_ns,
                            _PermitUnmetReason.CANDIDATE_UNAVAILABLE,
                        )
                        runtime.active_permit_offset_ns = None
            else:
                reason = self._unavailable_session_trial_reason(
                    trial, runtime
                )
                if (
                    reason is _PermitUnmetReason.CANDIDATE_UNAVAILABLE
                    and runtime.buffered
                    and len(runtime.active) < trial.limits.max_active_sessions
                ):
                    reason = _PermitUnmetReason.SESSION_ARRIVAL_NOT_DUE
                await self._publish_unmet_trial_permit(
                    trial, runtime, due_offset_ns, reason
                )
                stop_permits = (
                    reason is _PermitUnmetReason.SOURCE_EXHAUSTED
                    and trial.duration_ns is None
                )
                runtime.active_permit_offset_ns = None
                runtime.permit_turn_candidate = None
        if runtime.active_permit_offset_ns is None and not stop_permits:
            self._schedule_next_trial_permit(trial, runtime)

    async def _publish_unmet_trial_permit(
        self,
        trial,
        runtime,
        due_offset_ns: int,
        reason: _PermitUnmetReason,
    ) -> None:
        runtime.state.unmet_permits += 1
        await self.publisher.publish(
            trial.run_id,
            trial.trial_id,
            PermitUnmet(due_offset_ns, reason.value),
        )

    @staticmethod
    def _unavailable_trial_candidate_reason(trial, runtime) -> _PermitUnmetReason:
        pending_count = len(runtime.buffered) + len(runtime.deferred)
        if (
            pending_count >= trial.limits.max_buffered_units
            or runtime.pending_bytes >= trial.limits.max_buffered_bytes
            or runtime.deferred
        ):
            return _PermitUnmetReason.CANDIDATE_BOUND
        if trial.cursor.exhausted():
            return _PermitUnmetReason.SOURCE_EXHAUSTED
        return _PermitUnmetReason.CANDIDATE_UNAVAILABLE

    @staticmethod
    def _unavailable_session_trial_reason(trial, runtime) -> _PermitUnmetReason:
        if runtime.thinking and not runtime.ready:
            return _PermitUnmetReason.ALL_SESSIONS_THINKING
        if (
            runtime.buffered
            and len(runtime.active) >= trial.limits.max_active_sessions
        ):
            return _PermitUnmetReason.MAX_ACTIVE_SESSIONS
        if not runtime.active and not runtime.buffered and trial.cursor.exhausted():
            return _PermitUnmetReason.SOURCE_EXHAUSTED
        return _PermitUnmetReason.CANDIDATE_UNAVAILABLE

    @staticmethod
    def _trial_boundary_reached(runtime, now_ns: int) -> bool:
        return runtime.boundary_ns is not None and now_ns >= runtime.boundary_ns

    async def _drain_trial_boundary(self, trial, runtime, now_ns: int) -> bool:
        if runtime.drain_deadline_ns is None:
            runtime.drain_deadline_ns = now_ns + trial.drain_timeout_ns
            await self._begin_trial_drain(trial, runtime)
            expiring = [item[2] for item in runtime.deferred]
            expiring.extend(
                pending
                for pending in runtime.buffered
                if pending.lifecycle is not None
            )
            for pending in expiring:
                await self._expire_trial_request(trial, runtime.state, pending)
            runtime.deferred.clear()
            runtime.buffered.clear()
            runtime.pending_bytes = 0
        if not runtime.attempts:
            return True
        if now_ns >= runtime.drain_deadline_ns:
            pending_count = len(runtime.attempts)
            timeout_s = trial.drain_timeout_ns / 1e9
            await self.publisher.publish(
                trial.run_id,
                trial.trial_id,
                TrialDrainTimedOut(pending_count, timeout_s),
            )
            await self._cancel(runtime.state)
            runtime.attempts.clear()
            raise DrainTimeoutError(pending_count, timeout_s)
        await self._record_trial_wait(
            runtime,
            self._wait_for_trial_work(runtime.attempts, runtime.drain_deadline_ns),
        )
        return False

    @staticmethod
    def _activate_trial_timers(
        runtime, now_ns: int, *, candidate_due: bool = False
    ) -> None:
        while runtime.deferred and runtime.deferred[0][0] <= now_ns:
            _due_ns, _sequence, pending = heapq.heappop(runtime.deferred)
            pending.lifecycle.transition(RequestLifecycleState.READY)
            scheduled = runtime.scheduled_candidate_arrival
            if (
                candidate_due
                and scheduled is not None
                and pending.candidate.generation
                == scheduled.candidate_generation
            ):
                runtime.buffered.appendleft(pending)
            else:
                runtime.buffered.append(pending)

    async def _activate_session_trial_timers(self, trial, runtime, now_ns: int) -> None:
        while runtime.thinking and runtime.thinking[0][0] <= now_ns:
            _due_ns, _sequence, candidate = heapq.heappop(runtime.thinking)
            session = runtime.active.get(candidate.session_id)
            if session is None or session.current_turn is None:
                continue
            if session.current_turn.turn_id != candidate.candidate_id:
                continue
            runtime.ready.append(candidate)
            await self.publisher.publish(
                trial.run_id,
                trial.trial_id,
                SessionReady(session.session_id, candidate.candidate_id),
            )

    async def _fill_session_trial_buffer(self, trial, runtime) -> None:
        if (
            len(runtime.buffered) >= trial.limits.max_buffered_units
            or trial.cursor.exhausted()
        ):
            return
        fetch_units = trial.limits.max_buffered_units - len(runtime.buffered)
        remaining_bytes = trial.limits.max_buffered_bytes - runtime.pending_bytes
        if remaining_bytes <= 0:
            return
        fetched = await trial.cursor.fetch_units_async(
            fetch_units, remaining_bytes
        )
        if len(fetched) > fetch_units:
            await self._raise_trial_invariant(
                trial, SchedulerInvariantCode.LIMIT_EXCEEDED, None
            )
        for unit in fetched:
            if not isinstance(unit, ConversationTraceRef):
                raise TypeError("fixed-active-Session Trial requires conversation traces")
            if unit.serialized_bytes is None:
                await self._raise_trial_invariant(
                    trial, SchedulerInvariantCode.LIMIT_EXCEEDED, None
                )
            if unit.serialized_bytes > trial.limits.max_buffered_bytes:
                raise MemoryError(
                    "prepared Session unit exceeds the input bound: "
                    f"unit_id={unit.unit_id!r}, "
                    f"observed_mb={format_mb(unit.serialized_bytes)}, "
                    "configured_mb="
                    f"{format_mb(trial.limits.max_buffered_bytes)}"
                )
            runtime.pending_bytes += unit.serialized_bytes
            if runtime.pending_bytes > trial.limits.max_buffered_bytes:
                await self._raise_trial_invariant(
                    trial, SchedulerInvariantCode.LIMIT_EXCEEDED, None
                )
            runtime.buffered.append(
                _BufferedSession(
                    CandidateRef(
                        unit.unit_id,
                        generation=runtime.candidate_sequence,
                        kind=CandidateKind.SESSION,
                        historical_ns=self._historical_session_started_ns(unit),
                    ),
                    unit,
                )
            )
            runtime.candidate_sequence += 1
        runtime.state.max_buffered_units = max(
            runtime.state.max_buffered_units, len(runtime.buffered)
        )
        runtime.state.max_buffered_bytes = max(
            runtime.state.max_buffered_bytes, runtime.pending_bytes
        )

    @staticmethod
    def _session_trial_has_decision(trial, runtime) -> bool:
        can_activate = bool(runtime.buffered) and (
            len(runtime.active) < trial.limits.max_active_sessions
        )
        can_dispatch = bool(runtime.ready) and (
            len(runtime.attempts) < trial.limits.max_in_flight
        )
        return can_activate or can_dispatch

    @staticmethod
    def _session_trial_candidate(trial, runtime):
        if (
            not runtime.buffered
            or len(runtime.active) >= trial.limits.max_active_sessions
        ):
            return None
        return runtime.buffered[0].candidate

    @classmethod
    def _eligible_session_trial_candidate(
        cls, trial, runtime, now_ns: int, *, allow_activation: bool = True
    ):
        if not allow_activation:
            return None
        candidate = cls._session_trial_candidate(trial, runtime)
        if candidate is None:
            return None
        due_offset_ns = trial.policy.session_candidate_due_ns(candidate)
        return candidate if now_ns >= runtime.origin_ns + due_offset_ns else None

    @staticmethod
    def _session_trial_finished(trial, runtime) -> bool:
        return (
            not runtime.active
            and not runtime.buffered
            and not runtime.ready
            and not runtime.thinking
            and not runtime.attempts
            and trial.cursor.exhausted()
        )

    async def _apply_session_trial_decision(
        self,
        trial,
        runtime,
        now_ns: int,
        *,
        cause: SnapshotCause = SnapshotCause.SESSION_SELECTION,
        candidate=None,
        ready=None,
    ):
        if candidate is None and cause is SnapshotCause.SESSION_SELECTION:
            candidate = self._session_trial_candidate(trial, runtime)
        command = trial.policy.decide(
            SchedulingSnapshot(
                cause,
                now_ns - runtime.origin_ns,
                len(runtime.attempts),
                len(runtime.active),
                candidate=candidate,
                ready=tuple(runtime.ready) if ready is None else tuple(ready),
            )
        )
        if isinstance(command, ActivateSession):
            if candidate is None or command.candidate != candidate:
                await self._raise_trial_invariant(
                    trial,
                    self._trial_candidate_invariant(command, candidate or command.candidate),
                    candidate,
                )
            await self._activate_trial_session(trial, runtime)
        elif isinstance(command, DispatchTurn):
            if command.candidate not in runtime.ready:
                expected = runtime.ready[0] if runtime.ready else command.candidate
                await self._raise_trial_invariant(
                    trial,
                    self._trial_candidate_invariant(command, expected),
                    expected,
                )
            await self._dispatch_trial_turn(trial, runtime, command.candidate)
        else:
            expected = candidate or (runtime.ready[0] if runtime.ready else None)
            await self._raise_trial_invariant(
                trial,
                (
                    SchedulerInvariantCode.UNKNOWN_COMMAND
                    if not isinstance(command, _TRIAL_COMMANDS)
                    else SchedulerInvariantCode.INCOMPATIBLE_CAUSE
                ),
                expected,
            )
        await self._publish_session_trial_queue(trial, runtime)
        return command

    async def _activate_trial_session(self, trial, runtime) -> CandidateRef | None:
        pending = runtime.buffered.popleft()
        runtime.pending_bytes -= pending.unit.serialized_bytes
        options = trial.policy.session_options
        session_id = self.id_factory()
        start_ordinal = min(
            pending.unit.turn_count,
            int(options.skip_first_turn or options.has_warmed_first_turn),
        )
        end_ordinal = pending.unit.turn_count
        if options.max_request_turns is not None:
            end_ordinal = min(end_ordinal, start_ordinal + options.max_request_turns)
        session = SessionRuntime(
            pending.unit,
            session_id,
            end_ordinal=end_ordinal,
            scheduling_order=pending.candidate.generation,
            next_ordinal=start_ordinal,
            context_state=ContextState(
                session_id=session_id, unit_id=pending.unit.unit_id
            ),
        )
        runtime.state.sessions_started += 1
        await self.publisher.publish(
            trial.run_id,
            trial.trial_id,
            SessionStarted(session_id, pending.unit.unit_id),
        )
        runtime.active[session_id] = session
        if options.has_warmed_first_turn and start_ordinal < end_ordinal:
            first_turn = await trial.cursor.fetch_turn_async(pending.unit.unit_id, 0)
            trial.policy.seed_session_context(
                session.context_state, first_turn, pending.unit.unit_id
            )
            self._record_session_context_high_water(trial, runtime, session)
        if start_ordinal >= end_ordinal:
            runtime.state.sessions_completed += 1
            await self.publisher.publish(
                trial.run_id, trial.trial_id, SessionCompleted(session_id, 0)
            )
            del runtime.active[session_id]
            return None
        session.current_turn = await trial.cursor.fetch_turn_async(
            pending.unit.unit_id, start_ordinal
        )
        runtime.state.max_active_sessions = max(
            runtime.state.max_active_sessions, len(runtime.active)
        )
        turn_candidate = self._new_turn_candidate(runtime, session)
        runtime.ready.append(turn_candidate)
        await self.publisher.publish(
            trial.run_id,
            trial.trial_id,
            SessionReady(session_id, turn_candidate.candidate_id),
        )
        return turn_candidate

    @staticmethod
    def _new_turn_candidate(runtime, session: SessionRuntime) -> CandidateRef:
        candidate = CandidateRef(
            session.current_turn.turn_id,
            generation=runtime.candidate_sequence,
            kind=CandidateKind.TURN,
            session_id=session.session_id,
            session_order=session.scheduling_order,
        )
        runtime.candidate_sequence += 1
        return candidate

    async def _dispatch_trial_turn(self, trial, runtime, candidate: CandidateRef) -> None:
        runtime.ready.remove(candidate)
        session = runtime.active.get(candidate.session_id)
        if session is None or session.current_turn is None:
            await self._raise_trial_invariant(
                trial, SchedulerInvariantCode.INELIGIBLE_CANDIDATE, candidate
            )
        if any(
            attempt.candidate.session_id == session.session_id
            for attempt in runtime.attempts.values()
        ):
            await self._raise_trial_invariant(
                trial, SchedulerInvariantCode.LIMIT_EXCEEDED, candidate
            )
        is_new_request = session.current_request_id is None
        request_input = session.current_input
        if request_input is None:
            request_input = trial.policy.build_session_input(
                session.context_state, session.current_turn
            )
            session.current_input = request_input
            self._record_session_context_high_water(trial, runtime, session)
        spec = self._make_spec(
            trial.run_id,
            trial.trial_id,
            session.current_turn.request,
            request_input,
            session.session_id,
            session.current_turn.turn_id,
            session.current_request_id,
        )
        session.current_request_id = spec.request_id
        task = await self._start_request(
            trial.run_id,
            trial.trial_id,
            spec,
            runtime.state,
            publish_result=False,
        )
        runtime.attempts[task] = _TrialAttempt(runtime.dispatch_sequence, candidate)
        runtime.dispatch_sequence += 1
        if is_new_request:
            runtime.state.admitted += 1

    @staticmethod
    def _record_session_context_high_water(trial, runtime, session) -> None:
        context_bytes = session.context_state.bytes_used
        if context_bytes > trial.limits.max_context_bytes:
            raise MemoryError(
                "Session context exceeds its frozen bound: "
                f"session_id={session.session_id!r}, unit_id={session.ref.unit_id!r}, "
                f"observed_mb={format_mb(context_bytes)}, "
                f"configured_mb={format_mb(trial.limits.max_context_bytes)}"
            )
        runtime.state.max_context_bytes = max(
            runtime.state.max_context_bytes, context_bytes
        )

    async def _publish_session_trial_queue(self, trial, runtime) -> None:
        await self.publisher.publish(
            trial.run_id,
            trial.trial_id,
            QueueSampled(
                len(runtime.buffered),
                len(runtime.ready),
                len(runtime.active),
                len(runtime.attempts),
            ),
        )

    async def _fill_trial_buffer(self, trial, runtime) -> None:
        buffered_count = len(runtime.buffered) + len(runtime.deferred)
        remaining_bytes = trial.limits.max_buffered_bytes - runtime.pending_bytes
        if (
            buffered_count >= trial.limits.max_buffered_units
            or remaining_bytes <= 0
            or trial.cursor.exhausted()
        ):
            return
        fetch_units = trial.limits.max_buffered_units - buffered_count
        fetched = await trial.cursor.fetch_units_async(
            fetch_units, remaining_bytes
        )
        if len(fetched) > fetch_units:
            await self._raise_trial_invariant(
                trial, SchedulerInvariantCode.LIMIT_EXCEEDED, None
            )
        fetched_bytes = 0
        candidate_due = trial.policy.arrival_mode is ArrivalMode.CANDIDATE_DUE
        for unit in fetched:
            if not isinstance(unit, IndependentRequest):
                raise TypeError("fixed-concurrency Trial requires independent requests")
            if unit.serialized_bytes is None:
                await self._raise_trial_invariant(
                    trial, SchedulerInvariantCode.LIMIT_EXCEEDED, None
                )
            fetched_bytes += unit.serialized_bytes
            if fetched_bytes > remaining_bytes:
                await self._raise_trial_invariant(
                    trial, SchedulerInvariantCode.LIMIT_EXCEEDED, None
                )
            runtime.buffered.append(
                _BufferedIndependentRequest(
                    CandidateRef(
                        unit.unit_id,
                        generation=runtime.candidate_sequence,
                        kind=CandidateKind.INDEPENDENT,
                        historical_ns=(
                            self._historical_created_ns(unit)
                            if candidate_due
                            else None
                        ),
                    ),
                    unit,
                )
            )
            runtime.candidate_sequence += 1
        runtime.pending_bytes += fetched_bytes

    @staticmethod
    def _historical_created_ns(unit: IndependentRequest) -> int | None:
        created_at = unit.request.historical_created_at
        if created_at is None:
            return None
        if not isinstance(created_at, datetime):
            raise ValueError(
                f"historical replay request has invalid created time: {unit.unit_id}"
            )
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        try:
            utc_created = created_at.astimezone(timezone.utc)
            delta = utc_created - datetime(1970, 1, 1, tzinfo=timezone.utc)
        except (OverflowError, OSError, ValueError) as error:
            raise ValueError(
                f"historical replay request has invalid created time: {unit.unit_id}"
            ) from error
        seconds = delta.days * 86_400 + delta.seconds
        return seconds * 1_000_000_000 + delta.microseconds * 1_000

    @staticmethod
    def _historical_session_started_ns(unit: ConversationTraceRef) -> int | None:
        started_at = unit.historical_started_at
        if started_at is None:
            return None
        if not isinstance(started_at, datetime):
            raise ValueError(
                f"historical Session has invalid start time: {unit.unit_id}"
            )
        if started_at.tzinfo is None:
            started_at = started_at.replace(tzinfo=timezone.utc)
        try:
            utc_started = started_at.astimezone(timezone.utc)
            delta = utc_started - datetime(1970, 1, 1, tzinfo=timezone.utc)
        except (OverflowError, OSError, ValueError) as error:
            raise ValueError(
                f"historical Session has invalid start time: {unit.unit_id}"
            ) from error
        seconds = delta.days * 86_400 + delta.seconds
        return seconds * 1_000_000_000 + delta.microseconds * 1_000

    async def _sample_trial_lag(
        self, trial, runtime, due_offset_ns: int, observed_ns: int
    ) -> None:
        lag_ns = max(0, observed_ns - (runtime.origin_ns + due_offset_ns))
        runtime.state.max_dispatch_lag_ns = max(
            runtime.state.max_dispatch_lag_ns, lag_ns
        )
        await self.publisher.publish(
            trial.run_id,
            trial.trial_id,
            ClientLagSampled(due_offset_ns, lag_ns),
        )

    @staticmethod
    def _schedule_trial_lag_sample(runtime, due_offset_ns: int) -> None:
        if runtime.pending_lag_offset_ns is not None:
            raise RuntimeError("Trial lag sample was not published before the next dispatch")
        runtime.pending_lag_offset_ns = due_offset_ns

    async def _complete_trial_attempt(self, trial, runtime, now_ns, task, attempt) -> None:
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
                len(runtime.attempts),
                0,
                completion=completion,
            )
        )
        del runtime.attempts[task]
        runtime.state.tasks.remove(task)
        await self._record_and_publish_trial_result(trial, runtime, result)
        if command != CompleteRequest(completion):
            await self._raise_trial_invariant(
                trial,
                self._trial_completion_invariant(command, completion),
                attempt.candidate,
            )

    async def _complete_session_trial_attempt(
        self, trial, runtime, now_ns, task, attempt
    ) -> None:
        result = task.result()
        session = runtime.active.get(attempt.candidate.session_id)
        if session is None or session.current_turn is None:
            await self._raise_trial_invariant(
                trial, SchedulerInvariantCode.INELIGIBLE_CANDIDATE, attempt.candidate
            )
        completion = AttemptCompletionRef(
            result.spec.attempt_id,
            generation=attempt.candidate.generation,
            candidate=attempt.candidate,
            succeeded=result.outcome is RequestOutcome.SUCCESS,
            turn_failures=session.turn_failures,
            has_next_turn=session.next_ordinal + 1 < session.end_ordinal,
        )
        command = trial.policy.decide(
            SchedulingSnapshot(
                SnapshotCause.ATTEMPT_COMPLETION,
                now_ns,
                len(runtime.attempts),
                len(runtime.active),
                completion=completion,
            )
        )
        valid_types = (AdvanceSession, EndSession, RetryTurn, AbortTrial)
        if (
            not isinstance(command, valid_types)
            or not isinstance(command.completion, AttemptCompletionRef)
            or command.completion != completion
        ):
            await self._raise_trial_invariant(
                trial,
                self._session_completion_invariant(command, completion),
                attempt.candidate,
            )
        del runtime.attempts[task]
        runtime.state.tasks.remove(task)
        boundary_closed = self._trial_boundary_reached(runtime, now_ns)
        if boundary_closed and isinstance(command, (RetryTurn, AdvanceSession)):
            await self._record_and_publish_trial_result(trial, runtime, result)
            if result.outcome is RequestOutcome.SUCCESS:
                session.turns_completed += 1
                session.turn_failures = 0
                trial.policy.absorb_session_result(
                    session.context_state, session.current_turn, result
                )
                self._record_session_context_high_water(trial, runtime, session)
            runtime.state.sessions_failed += 1
            await self.publisher.publish(
                trial.run_id,
                trial.trial_id,
                SessionFailed(
                    session.session_id,
                    session.turns_completed,
                    _SessionTerminalCode.DURATION_EXHAUSTED.value,
                ),
            )
            del runtime.active[session.session_id]
        elif isinstance(command, RetryTurn):
            session.turn_failures += 1
            await self._publish_result(
                trial.run_id, trial.trial_id, result, logical_terminal=False
            )
            await self.publisher.publish(
                trial.run_id,
                trial.trial_id,
                RequestRetried(result.spec.request_id, result.spec.attempt_id),
            )
            await self._schedule_trial_turn_readiness(
                trial,
                runtime,
                session,
                session.current_turn,
                session.current_turn,
                result,
                now_ns,
            )
        else:
            await self._record_and_publish_trial_result(trial, runtime, result)
            if result.outcome is RequestOutcome.SUCCESS:
                session.turns_completed += 1
                session.turn_failures = 0
                trial.policy.absorb_session_result(
                    session.context_state, session.current_turn, result
                )
                self._record_session_context_high_water(trial, runtime, session)
            if isinstance(command, AdvanceSession):
                await self._advance_trial_session(
                    trial, runtime, session, result, now_ns
                )
            else:
                await self._terminate_trial_session(
                    trial, runtime, session, result, command
                )
        await self._publish_session_trial_queue(trial, runtime)

    @classmethod
    def _session_completion_invariant(cls, command, expected) -> SchedulerInvariantCode:
        if not isinstance(command, _TRIAL_COMMANDS):
            return SchedulerInvariantCode.UNKNOWN_COMMAND
        completion = getattr(command, "completion", None)
        if not isinstance(completion, AttemptCompletionRef):
            return SchedulerInvariantCode.INCOMPATIBLE_CAUSE
        candidate_code = cls._trial_candidate_invariant(
            TrialAdmitRequest(completion.candidate), expected.candidate
        )
        if candidate_code is not SchedulerInvariantCode.INCOMPATIBLE_CAUSE:
            return candidate_code
        if completion.attempt_id != expected.attempt_id:
            return SchedulerInvariantCode.INELIGIBLE_CANDIDATE
        if completion.generation != expected.generation:
            return SchedulerInvariantCode.STALE_GENERATION
        return SchedulerInvariantCode.INCOMPATIBLE_CAUSE

    async def _advance_trial_session(
        self, trial, runtime, session, result, now_ns: int
    ) -> None:
        current_turn = session.current_turn
        session.next_ordinal += 1
        session.current_turn = await trial.cursor.fetch_turn_async(
            session.ref.unit_id, session.next_ordinal
        )
        session.current_input = None
        session.current_request_id = None
        await self._schedule_trial_turn_readiness(
            trial,
            runtime,
            session,
            current_turn,
            session.current_turn,
            result,
            now_ns,
        )

    async def _schedule_trial_turn_readiness(
        self,
        trial,
        runtime,
        session,
        current_turn,
        next_turn,
        result,
        now_ns: int,
    ) -> None:
        candidate = self._new_turn_candidate(runtime, session)
        delay_ns = trial.policy.session_think_time_ns(
            current_turn, next_turn, result
        )
        if delay_ns < 0:
            await self._raise_trial_invariant(
                trial, SchedulerInvariantCode.INCOMPATIBLE_CAUSE, candidate
            )
        if delay_ns == 0:
            runtime.ready.append(candidate)
            await self.publisher.publish(
                trial.run_id,
                trial.trial_id,
                SessionReady(session.session_id, candidate.candidate_id),
            )
            return
        due_ns = now_ns + delay_ns
        heapq.heappush(
            runtime.thinking,
            (due_ns, runtime.timer_sequence, candidate),
        )
        runtime.timer_sequence += 1
        await self.publisher.publish(
            trial.run_id,
            trial.trial_id,
            SessionThinking(session.session_id, due_ns),
        )

    async def _terminate_trial_session(
        self, trial, runtime, session, result, command
    ) -> None:
        if isinstance(command, AbortTrial):
            runtime.state.sessions_failed += 1
            await self.publisher.publish(
                trial.run_id,
                trial.trial_id,
                SessionFailed(
                    session.session_id, session.turns_completed, result.error_code
                ),
            )
            del runtime.active[session.session_id]
            raise RuntimeError(
                f"Session error policy aborted Trial after {result.error_code}"
            )
        if result.outcome is RequestOutcome.SUCCESS or (
            isinstance(command, EndSession)
            and command.reason is SchedulingReason.COMPLETED_AFTER_SKIPPED_TURN
        ):
            runtime.state.sessions_completed += 1
            payload = SessionCompleted(session.session_id, session.turns_completed)
        else:
            runtime.state.sessions_failed += 1
            payload = SessionFailed(
                session.session_id, session.turns_completed, result.error_code
            )
        await self.publisher.publish(trial.run_id, trial.trial_id, payload)
        del runtime.active[session.session_id]

    async def _apply_trial_admission(
        self, trial, runtime, now_ns: int
    ) -> _AdmissionDisposition:
        pending = runtime.buffered[0]
        command = trial.policy.decide(
            SchedulingSnapshot(
                SnapshotCause.INDEPENDENT_ADMISSION,
                now_ns,
                len(runtime.attempts),
                0,
                candidate=pending.candidate,
            )
        )
        valid_command = (
            isinstance(command, (TrialAdmitRequest, TrialDeferRequest, TrialRejectRequest))
            and command.candidate == pending.candidate
        )
        if not valid_command:
            await self._raise_trial_invariant(
                trial,
                self._trial_candidate_invariant(command, pending.candidate),
                pending.candidate,
            )
        if pending.lifecycle is None:
            pending.request_id = self.id_factory()
            pending.lifecycle = RequestLifecycle(
                pending.request_id, self.lifecycle_observer
            )
            pending.lifecycle.transition(RequestLifecycleState.READY)
        pending.lifecycle.transition(RequestLifecycleState.ADMISSION_PENDING)
        if isinstance(command, TrialRejectRequest):
            pending.lifecycle.transition(RequestLifecycleState.REJECTED)
            runtime.buffered.popleft()
            runtime.pending_bytes -= pending.unit.serialized_bytes
            runtime.state.total += 1
            runtime.state.rejected += 1
            await self.publisher.publish(
                trial.run_id,
                trial.trial_id,
                RequestAdmissionTerminated(
                    pending.request_id,
                    pending.unit.request.source_request_id,
                    AdmissionTerminalOutcome.REJECTED,
                    command.reason.value,
                ),
            )
            return _AdmissionDisposition.REJECTED
        if isinstance(command, TrialDeferRequest):
            if command.due_ns <= now_ns:
                await self._raise_trial_invariant(
                    trial,
                    SchedulerInvariantCode.INCOMPATIBLE_CAUSE,
                    pending.candidate,
                )
            pending.lifecycle.transition(RequestLifecycleState.DEFERRED)
            runtime.buffered.popleft()
            heapq.heappush(
                runtime.deferred,
                (command.due_ns, runtime.timer_sequence, pending),
            )
            runtime.timer_sequence += 1
            return _AdmissionDisposition.DEFERRED
        runtime.buffered.popleft()
        runtime.pending_bytes -= pending.unit.serialized_bytes
        pending.lifecycle.transition(RequestLifecycleState.ADMITTED)
        spec = self._make_spec(
            trial.run_id,
            trial.trial_id,
            pending.unit.request,
            pending.unit.request.input,
            request_id=pending.request_id,
        )
        try:
            task = await self._start_request(
                trial.run_id,
                trial.trial_id,
                spec,
                runtime.state,
                lifecycle=pending.lifecycle,
                publish_result=False,
            )
        except BaseException:
            await self._publish_cancelled_request(
                trial.run_id, trial.trial_id, spec, pending.lifecycle
            )
            raise
        runtime.attempts[task] = _TrialAttempt(
            runtime.dispatch_sequence, pending.candidate
        )
        runtime.dispatch_sequence += 1
        runtime.state.admitted += 1
        return _AdmissionDisposition.ADMITTED

    @staticmethod
    def _trial_candidate_invariant(command, expected: CandidateRef):
        if not isinstance(command, _TRIAL_COMMANDS):
            return SchedulerInvariantCode.UNKNOWN_COMMAND
        candidate = getattr(command, "candidate", None)
        if not isinstance(candidate, CandidateRef):
            return (
                SchedulerInvariantCode.INCOMPATIBLE_CAUSE
                if isinstance(command, _TRIAL_COMPLETION_COMMANDS)
                else SchedulerInvariantCode.UNKNOWN_COMMAND
            )
        if (
            candidate.candidate_id != expected.candidate_id
            or candidate.kind is not expected.kind
            or candidate.session_id != expected.session_id
        ):
            return SchedulerInvariantCode.INELIGIBLE_CANDIDATE
        if candidate.generation != expected.generation:
            return SchedulerInvariantCode.STALE_GENERATION
        return SchedulerInvariantCode.INCOMPATIBLE_CAUSE

    @classmethod
    def _trial_completion_invariant(cls, command, expected: AttemptCompletionRef):
        if not isinstance(command, _TRIAL_COMMANDS):
            return SchedulerInvariantCode.UNKNOWN_COMMAND
        if isinstance(command, CompleteRequest):
            completion = command.completion
            if not isinstance(completion, AttemptCompletionRef):
                return SchedulerInvariantCode.UNKNOWN_COMMAND
            candidate_code = cls._trial_candidate_invariant(
                TrialAdmitRequest(completion.candidate), expected.candidate
            )
            if candidate_code is not SchedulerInvariantCode.INCOMPATIBLE_CAUSE:
                return candidate_code
            if completion.attempt_id != expected.attempt_id:
                return SchedulerInvariantCode.INELIGIBLE_CANDIDATE
            if completion.generation != expected.generation:
                return SchedulerInvariantCode.STALE_GENERATION
            return SchedulerInvariantCode.INCOMPATIBLE_CAUSE
        if isinstance(command, _TRIAL_COMPLETION_COMMANDS):
            return SchedulerInvariantCode.INCOMPATIBLE_CAUSE
        return cls._trial_candidate_invariant(command, expected.candidate)

    async def _wait_for_trial_progress(self, trial, runtime) -> bool:
        due_ns = runtime.boundary_ns
        if runtime.next_permit_offset_ns is not None:
            permit_due_ns = runtime.origin_ns + runtime.next_permit_offset_ns
            due_ns = permit_due_ns if due_ns is None else min(permit_due_ns, due_ns)
        scheduled = runtime.scheduled_candidate_arrival
        if (
            scheduled is not None
            and runtime.buffered
            and len(runtime.attempts) < trial.limits.max_in_flight
            and runtime.buffered[0].candidate.generation
            == scheduled.candidate_generation
        ):
            candidate_due_ns = runtime.origin_ns + scheduled.due_offset_ns
            due_ns = (
                candidate_due_ns
                if due_ns is None
                else min(candidate_due_ns, due_ns)
            )
        if runtime.deferred:
            due_ns = (
                runtime.deferred[0][0]
                if due_ns is None
                else min(runtime.deferred[0][0], due_ns)
            )
        if runtime.attempts:
            if due_ns is None:
                await self._record_trial_wait(
                    runtime,
                    asyncio.wait(
                        runtime.attempts, return_when=asyncio.FIRST_COMPLETED
                    ),
                )
            else:
                await self._record_trial_wait(
                    runtime, self._wait_for_trial_work(runtime.attempts, due_ns)
                )
            return True
        if runtime.buffered:
            if due_ns is not None:
                await self._record_trial_wait(runtime, self.clock.sleep_until(due_ns))
                return True
            raise RuntimeError("fixed-concurrency Trial made no scheduling progress")
        if runtime.deferred:
            await self._record_trial_wait(runtime, self.clock.sleep_until(due_ns))
            return True
        if trial.cursor.exhausted():
            if runtime.next_permit_offset_ns is not None:
                await self._record_trial_wait(runtime, self.clock.sleep_until(due_ns))
                return True
            return False
        raise RuntimeError("bounded cursor returned no units before exhaustion")

    async def _wait_for_session_trial_progress(self, trial, runtime) -> bool:
        due_ns = runtime.boundary_ns
        if runtime.next_permit_offset_ns is not None:
            permit_due_ns = runtime.origin_ns + runtime.next_permit_offset_ns
            due_ns = permit_due_ns if due_ns is None else min(permit_due_ns, due_ns)
        if runtime.thinking:
            timer_due_ns = runtime.thinking[0][0]
            due_ns = timer_due_ns if due_ns is None else min(timer_due_ns, due_ns)
        if runtime.attempts:
            if due_ns is None:
                await self._record_trial_wait(
                    runtime,
                    asyncio.wait(
                        runtime.attempts, return_when=asyncio.FIRST_COMPLETED
                    ),
                )
            else:
                await self._record_trial_wait(
                    runtime, self._wait_for_trial_work(runtime.attempts, due_ns)
                )
            return True
        if runtime.thinking:
            await self._record_trial_wait(runtime, self.clock.sleep_until(due_ns))
            return True
        if runtime.active or runtime.buffered or runtime.ready:
            if due_ns is not None:
                await self._record_trial_wait(runtime, self.clock.sleep_until(due_ns))
                return True
            raise RuntimeError("Session Trial made no scheduling progress")
        if trial.cursor.exhausted():
            return False
        raise RuntimeError("bounded cursor returned no Sessions before exhaustion")

    async def _drain_session_trial_boundary(self, trial, runtime, now_ns: int) -> bool:
        if runtime.drain_deadline_ns is None:
            runtime.drain_deadline_ns = now_ns + trial.drain_timeout_ns
            await self._begin_trial_drain(trial, runtime)
            await self._expire_non_in_flight_trial_sessions(trial, runtime)
            runtime.buffered.clear()
            runtime.pending_bytes = 0
            runtime.ready.clear()
            runtime.thinking.clear()
        if not runtime.attempts:
            return True
        if now_ns >= runtime.drain_deadline_ns:
            pending_count = len(runtime.attempts)
            timeout_s = trial.drain_timeout_ns / 1e9
            await self.publisher.publish(
                trial.run_id,
                trial.trial_id,
                TrialDrainTimedOut(pending_count, timeout_s),
            )
            await self._cancel(runtime.state)
            runtime.attempts.clear()
            await self._fail_remaining_trial_sessions(
                trial, runtime, _SessionTerminalCode.DRAIN_TIMEOUT
            )
            raise DrainTimeoutError(pending_count, timeout_s)
        await self._record_trial_wait(
            runtime,
            self._wait_for_trial_work(runtime.attempts, runtime.drain_deadline_ns),
        )
        return False

    async def _begin_trial_drain(self, trial, runtime) -> None:
        if self.publisher.default_phase is not RunPhase.WARMUP:
            await self.publisher.change_phase(trial.run_id, trial.trial_id, RunPhase.DRAIN)
            await self.publisher.publish(
                trial.run_id, trial.trial_id, TrialDraining(len(runtime.attempts))
            )

    async def _wait_for_source_drain(self, trial, runtime, now_ns: int) -> None:
        if runtime.source_drain_deadline_ns is None:
            runtime.source_drain_deadline_ns = now_ns + trial.drain_timeout_ns
        await asyncio.sleep(0)
        if self._ordered_trial_completions(runtime.attempts):
            return
        due_ns = runtime.source_drain_deadline_ns
        if runtime.next_permit_offset_ns is not None:
            due_ns = min(due_ns, runtime.origin_ns + runtime.next_permit_offset_ns)
        timer = asyncio.create_task(self.clock.sleep_until(due_ns))
        waiters = (*runtime.attempts, timer)
        done = None
        try:
            done, _pending = await self._record_trial_wait(
                runtime,
                asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED),
            )
        finally:
            if done is None or timer not in done:
                timer.cancel()
                await asyncio.gather(timer, return_exceptions=True)
        if self._ordered_trial_completions(runtime.attempts):
            return
        if timer in done and due_ns == runtime.source_drain_deadline_ns:
            pending_count = len(runtime.attempts)
            timeout_s = trial.drain_timeout_ns / 1e9
            await self._begin_trial_drain(trial, runtime)
            await self.publisher.publish(
                trial.run_id,
                trial.trial_id,
                TrialDrainTimedOut(pending_count, timeout_s),
            )
            await self._cancel(runtime.state)
            runtime.attempts.clear()
            raise DrainTimeoutError(pending_count, timeout_s)

    @staticmethod
    async def _record_trial_wait(runtime, awaitable):
        wait_started = time.perf_counter_ns()
        try:
            return await awaitable
        finally:
            runtime.state.scheduler_wait_ns += time.perf_counter_ns() - wait_started

    @staticmethod
    async def _finish_trial_lag_probe(runtime, probe, task) -> None:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        runtime.state.max_event_loop_lag_ns = probe.maximum_ns

    async def _expire_non_in_flight_trial_sessions(self, trial, runtime) -> None:
        in_flight_sessions = {
            attempt.candidate.session_id for attempt in runtime.attempts.values()
        }
        for session_id, session in tuple(runtime.active.items()):
            if session_id in in_flight_sessions:
                continue
            runtime.state.sessions_failed += 1
            await self.publisher.publish(
                trial.run_id,
                trial.trial_id,
                SessionFailed(
                    session_id,
                    session.turns_completed,
                    _SessionTerminalCode.DURATION_EXHAUSTED.value,
                ),
            )
            del runtime.active[session_id]

    async def _fail_remaining_trial_sessions(
        self,
        trial,
        runtime,
        error_code: _SessionTerminalCode,
        *,
        primary_error: BaseException | None = None,
    ) -> None:
        for session_id, session in tuple(runtime.active.items()):
            published = False
            try:
                await self.publisher.publish(
                    trial.run_id,
                    trial.trial_id,
                    SessionFailed(
                        session_id, session.turns_completed, error_code.value
                    ),
                )
                published = True
            except BaseException as cleanup_error:
                if primary_error is None:
                    raise
                self._annotate_session_cleanup_error(
                    primary_error,
                    cleanup_error,
                    stage="session-terminal",
                )
            finally:
                if primary_error is not None or published:
                    runtime.state.sessions_failed += 1
                    del runtime.active[session_id]
        runtime.buffered.clear()
        runtime.pending_bytes = 0
        runtime.ready.clear()
        runtime.thinking.clear()

    async def _settle_session_trial_cleanup_attempts(
        self, trial, runtime, primary_error: BaseException
    ) -> None:
        ordered = sorted(
            runtime.attempts.items(), key=lambda item: item[1].dispatch_sequence
        )
        for task, _attempt in ordered:
            if not task.done():
                task.cancel()
        await asyncio.gather(
            *(task for task, _attempt in ordered), return_exceptions=True
        )
        for task, attempt in ordered:
            if task.cancelled():
                runtime.state.tasks.discard(task)
                continue
            try:
                result = task.result()
            except BaseException as cleanup_error:
                self._annotate_session_cleanup_error(
                    primary_error,
                    cleanup_error,
                    stage=f"attempt-{attempt.dispatch_sequence}",
                )
            else:
                try:
                    await self._record_and_publish_trial_result(trial, runtime, result)
                except BaseException as cleanup_error:
                    self._annotate_session_cleanup_error(
                        primary_error,
                        cleanup_error,
                        stage=f"attempt-fact-{attempt.dispatch_sequence}",
                    )
            runtime.state.tasks.discard(task)
        runtime.attempts.clear()

    async def _record_and_publish_trial_result(self, trial, runtime, result) -> None:
        self._record_result(runtime.state, result)
        await self._publish_result(trial.run_id, trial.trial_id, result)

    @staticmethod
    def _annotate_session_cleanup_error(
        primary_error: BaseException, cleanup_error: BaseException, *, stage: str
    ) -> None:
        note = f"Session cleanup {stage} failed: {type(cleanup_error).__name__}"
        add_note = getattr(primary_error, "add_note", None)
        if add_note is not None:
            add_note(note)
            return
        diagnostic = RuntimeError(note)
        diagnostic.__context__ = primary_error.__context__
        primary_error.__context__ = diagnostic

    @staticmethod
    def _session_cleanup_error_code(error: BaseException) -> _SessionTerminalCode:
        if isinstance(error, asyncio.CancelledError):
            return _SessionTerminalCode.TRIAL_CANCELLED
        if isinstance(error, SchedulerInvariantError):
            return _SessionTerminalCode.SCHEDULER_INVARIANT
        if isinstance(error, DrainTimeoutError):
            return _SessionTerminalCode.DRAIN_TIMEOUT
        return _SessionTerminalCode.TRIAL_FAILED

    @staticmethod
    def _ordered_trial_completions(
        attempts: dict[asyncio.Task[RequestResult], _TrialAttempt],
    ) -> list[tuple[asyncio.Task[RequestResult], _TrialAttempt]]:
        return sorted(
            (item for item in attempts.items() if item[0].done()),
            key=lambda item: item[1].dispatch_sequence,
        )

    async def _wait_for_trial_work(self, attempts, due_ns: int) -> None:
        timer = asyncio.create_task(self.clock.sleep_until(due_ns))
        done = None
        try:
            done, _pending = await asyncio.wait(
                (*attempts, timer), return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            if done is None or timer not in done:
                timer.cancel()
                await asyncio.gather(timer, return_exceptions=True)
        if timer in done:
            await timer

    async def _expire_trial_request(
        self,
        trial,
        state,
        pending,
        reason: AdmissionTerminationReason = AdmissionTerminationReason.TRIAL_BOUNDARY,
    ) -> None:
        pending.lifecycle.transition(RequestLifecycleState.EXPIRED)
        state.total += 1
        state.expired += 1
        await self.publisher.publish(
            trial.run_id,
            trial.trial_id,
            RequestAdmissionTerminated(
                pending.request_id,
                pending.unit.request.source_request_id,
                AdmissionTerminalOutcome.EXPIRED,
                reason.value,
            ),
        )

    async def _expire_identified_trial_requests(
        self, trial, runtime, reason: AdmissionTerminationReason
    ) -> None:
        pending_requests = [item[2] for item in runtime.deferred]
        pending_requests.extend(runtime.buffered)
        for pending in pending_requests:
            if pending.lifecycle is not None and pending.lifecycle.state in {
                RequestLifecycleState.READY,
                RequestLifecycleState.ADMISSION_PENDING,
                RequestLifecycleState.DEFERRED,
            }:
                await self._expire_trial_request(
                    trial, runtime.state, pending, reason
                )
        runtime.deferred.clear()
        runtime.buffered.clear()
        runtime.pending_bytes = 0

    @staticmethod
    def _trial_cleanup_reason(error: BaseException) -> AdmissionTerminationReason:
        if isinstance(error, asyncio.CancelledError):
            return AdmissionTerminationReason.TRIAL_CANCELLED
        if isinstance(error, SchedulerInvariantError):
            return AdmissionTerminationReason.SCHEDULER_INVARIANT
        return AdmissionTerminationReason.TRIAL_FAILED

    async def _raise_trial_invariant(self, trial, code, candidate) -> None:
        await self.publisher.publish(
            trial.run_id,
            trial.trial_id,
            SchedulerInvariantFailed(
                code,
                candidate_id=None if candidate is None else candidate.candidate_id,
                generation=None if candidate is None else candidate.generation,
            ),
        )
        raise SchedulerInvariantError(code)

    async def _publish_cancelled_request(
        self, run_id, trial_id, spec, lifecycle
    ) -> None:
        lifecycle.transition(RequestLifecycleState.CANCELLED)
        completed_ns = self.publisher.monotonic_ns() - self.publisher.origin_ns
        result = RequestResult(
            spec,
            RequestOutcome.CANCELLED,
            spec.scheduled_offset_ns,
            spec.scheduled_offset_ns,
            None,
            completed_ns,
        )
        await self.publisher.publish(
            run_id,
            trial_id,
            RequestCancelled(spec.request_id, result),
        )

    @staticmethod
    async def _cancel(state) -> None:
        for task in state.tasks:
            task.cancel()
        await asyncio.gather(*state.tasks, return_exceptions=True)
        state.tasks.clear()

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

    @staticmethod
    def _record_result(
        state: RunState, result: RequestResult, *, terminal: bool = True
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
        try:
            await self.publisher.publish(run_id, trial_id, RequestStarted(spec.request_id))
        except BaseException:
            await self._publish_cancelled_request(
                run_id, trial_id, spec, lifecycle
            )
            raise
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
        except BaseException:
            await observer.cancel()
            await self._publish_cancelled_request(
                run_id, trial_id, spec, lifecycle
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
