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


class SchedulerInvariantError(RuntimeError):
    def __init__(self, code: SchedulerInvariantCode) -> None:
        self.code = code
        super().__init__(code.value)


class _AdmissionDisposition(str, Enum):
    ADMITTED = "admitted"
    REJECTED = "rejected"
    DEFERRED = "deferred"


@dataclass(frozen=True, slots=True)
class _AdmissionResult:
    disposition: _AdmissionDisposition
    observed_ns: int | None = None

    def __post_init__(self) -> None:
        if (self.disposition is _AdmissionDisposition.DEFERRED) != (
            self.observed_ns is None
        ):
            raise ValueError("only deferred admission can omit its observation time")


class _PermitUnmetReason(str, Enum):
    MAX_IN_FLIGHT = "max_in_flight"
    CANDIDATE_BOUND = "candidate_bound"
    CANDIDATE_UNAVAILABLE = "candidate_unavailable"
    SOURCE_EXHAUSTED = "source_exhausted"
    ADMISSION_DEFERRED = "admission_deferred"
    TRIAL_BOUNDARY = "trial_boundary"


@dataclass(slots=True)
class _BufferedIndependentRequest:
    candidate: CandidateRef
    unit: IndependentRequest
    request_id: str | None = None
    lifecycle: RequestLifecycle | None = None


@dataclass(frozen=True, slots=True)
class _TrialAttempt:
    dispatch_sequence: int
    candidate: CandidateRef


@dataclass(frozen=True, slots=True)
class _ScheduledCandidateArrival:
    due_offset_ns: int
    candidate_generation: int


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


@dataclass(slots=True)
class _IndependentTrialRuntime:
    state: _RunState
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
    drain_deadline_ns: int | None = None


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
        arrival_mode = trial.policy.arrival_mode
        if trial.limits.max_active_sessions:
            raise NotImplementedError(
                "run_trial currently supports independent request workloads"
            )

        origin_ns = self.clock.monotonic_ns()
        runtime = _IndependentTrialRuntime(
            _RunState(),
            None if trial.duration_ns is None else origin_ns + trial.duration_ns,
            origin_ns,
        )
        if arrival_mode is ArrivalMode.PERMIT:
            self._schedule_next_trial_permit(trial, runtime)
        try:
            while True:
                now_ns = self.clock.monotonic_ns()
                completed = self._ordered_trial_completions(runtime.attempts)

                if not completed and self._trial_boundary_reached(runtime, now_ns):
                    if arrival_mode is ArrivalMode.PERMIT:
                        await self._terminalize_overdue_trial_permits(trial, runtime)
                    if await self._drain_trial_boundary(trial, runtime, now_ns):
                        break
                    continue

                if not completed:
                    self._activate_trial_timers(
                        runtime,
                        now_ns,
                        candidate_due=arrival_mode is ArrivalMode.CANDIDATE_DUE,
                    )
                    await self._fill_trial_buffer(trial, runtime)
                    if arrival_mode is ArrivalMode.CANDIDATE_DUE:
                        self._schedule_next_candidate_arrival(trial, runtime)
                    completed = self._ordered_trial_completions(runtime.attempts)

                if completed:
                    await self._complete_trial_attempt(
                        trial, runtime, now_ns, *completed[0]
                    )
                    continue

                if arrival_mode is ArrivalMode.PERMIT and self._trial_permit_due(
                    runtime, now_ns
                ):
                    await self._apply_trial_permit(trial, runtime, now_ns)
                    continue

                if arrival_mode is ArrivalMode.CANDIDATE_DUE and self._candidate_arrival_due(
                    trial, runtime, now_ns
                ):
                    admission = await self._apply_trial_admission(
                        trial, runtime, now_ns
                    )
                    if admission.disposition is not _AdmissionDisposition.DEFERRED:
                        scheduled = runtime.scheduled_candidate_arrival
                        runtime.scheduled_candidate_arrival = None
                        if admission.observed_ns is not None:
                            await self._sample_trial_lag(
                                trial,
                                runtime,
                                scheduled.due_offset_ns,
                                admission.observed_ns,
                            )
                    continue

                if arrival_mode is ArrivalMode.CAPACITY and runtime.buffered and (
                    len(runtime.attempts) < trial.limits.max_in_flight
                ):
                    await self._apply_trial_admission(trial, runtime, now_ns)
                    continue

                if not await self._wait_for_trial_progress(trial, runtime):
                    break
        except BaseException as error:
            for task in runtime.attempts:
                task.cancel()
            await asyncio.gather(*runtime.attempts, return_exceptions=True)
            runtime.state.tasks.clear()
            runtime.attempts.clear()
            await self._expire_identified_trial_requests(
                trial, runtime, self._trial_cleanup_reason(error)
            )
            raise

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
        )

    @staticmethod
    def _trial_permit_due(runtime, now_ns: int) -> bool:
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
            admission = await self._apply_trial_admission(trial, runtime, now_ns)
            if admission.disposition is _AdmissionDisposition.DEFERRED:
                await self._publish_unmet_trial_permit(
                    trial,
                    runtime,
                    due_offset_ns,
                    _PermitUnmetReason.ADMISSION_DEFERRED,
                )
            elif admission.disposition is _AdmissionDisposition.ADMITTED:
                await self._sample_trial_lag(
                    trial, runtime, due_offset_ns, admission.observed_ns
                )
        if not stop_permits:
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
    def _trial_boundary_reached(runtime, now_ns: int) -> bool:
        return runtime.boundary_ns is not None and now_ns >= runtime.boundary_ns

    async def _drain_trial_boundary(self, trial, runtime, now_ns: int) -> bool:
        if runtime.drain_deadline_ns is None:
            runtime.drain_deadline_ns = now_ns + trial.drain_timeout_ns
            await self.publisher.publish(
                trial.run_id, trial.trial_id, TrialDraining(len(runtime.attempts))
            )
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
        await self._wait_for_trial_work(
            runtime.attempts, runtime.drain_deadline_ns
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
        self._record_result(runtime.state, result)
        await self._publish_result(trial.run_id, trial.trial_id, result)
        if command != CompleteRequest(completion):
            await self._raise_trial_invariant(
                trial,
                self._trial_completion_invariant(command, completion),
                attempt.candidate,
            )

    async def _apply_trial_admission(
        self, trial, runtime, now_ns: int
    ) -> _AdmissionResult:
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
            return _AdmissionResult(
                _AdmissionDisposition.REJECTED,
                self.publisher.monotonic_ns(),
            )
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
            return _AdmissionResult(_AdmissionDisposition.DEFERRED)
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
        return _AdmissionResult(
            _AdmissionDisposition.ADMITTED, self.publisher.monotonic_ns()
        )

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
                await asyncio.wait(
                    runtime.attempts, return_when=asyncio.FIRST_COMPLETED
                )
            else:
                await self._wait_for_trial_work(runtime.attempts, due_ns)
            return True
        if runtime.buffered:
            if due_ns is not None:
                await self.clock.sleep_until(due_ns)
                return True
            raise RuntimeError("fixed-concurrency Trial made no scheduling progress")
        if runtime.deferred:
            await self.clock.sleep_until(due_ns)
            return True
        if trial.cursor.exhausted():
            if runtime.next_permit_offset_ns is not None:
                await self.clock.sleep_until(due_ns)
                return True
            return False
        raise RuntimeError("bounded cursor returned no units before exhaustion")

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
