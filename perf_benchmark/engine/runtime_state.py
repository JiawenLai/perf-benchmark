import asyncio
import heapq
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Iterable

from perf_benchmark.core.models import IndependentRequest
from perf_benchmark.core.memory import BYTES_PER_MB
from perf_benchmark.core.runtime import RequestLifecycle, RequestLifecycleState, RequestOutcome, RequestResult
from perf_benchmark.engine.trial import CandidateKind, CandidateRef, TrialLimits


@dataclass(slots=True)
class RunState:
    tasks: set[asyncio.Task] = field(default_factory=set)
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
    max_context_bytes: int = 0
    max_buffered_units: int = 0
    max_buffered_bytes: int = 0
    max_timer_references: int = 0
    max_session_references: int = 0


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


class RequestLifecycleDriver:
    __slots__ = ("_lifecycle",)

    def __init__(self, request_id: str, observer=None) -> None:
        self._lifecycle = RequestLifecycle(request_id, observer)

    def prepare(self) -> None:
        self.ready()
        self.admission_pending()
        self.admitted()

    def ready(self) -> None:
        self._lifecycle.transition(RequestLifecycleState.READY)

    def admission_pending(self) -> None:
        self._lifecycle.transition(RequestLifecycleState.ADMISSION_PENDING)

    def deferred(self) -> None:
        self._lifecycle.transition(RequestLifecycleState.DEFERRED)

    def rejected(self) -> None:
        self._lifecycle.transition(RequestLifecycleState.REJECTED)

    def admitted(self) -> None:
        self._lifecycle.transition(RequestLifecycleState.ADMITTED)

    def scheduled(self) -> None:
        self._lifecycle.transition(RequestLifecycleState.SCHEDULED)

    def in_flight(self) -> None:
        self._lifecycle.transition(RequestLifecycleState.IN_FLIGHT)

    def streaming(self) -> None:
        if self._lifecycle.state is RequestLifecycleState.IN_FLIGHT:
            self._lifecycle.transition(RequestLifecycleState.STREAMING)

    def expired(self) -> None:
        self._lifecycle.transition(RequestLifecycleState.EXPIRED)

    def can_expire(self) -> bool:
        return self._lifecycle.state in {
            RequestLifecycleState.READY,
            RequestLifecycleState.ADMISSION_PENDING,
            RequestLifecycleState.DEFERRED,
        }

    def cancelled(self) -> None:
        self._lifecycle.transition(RequestLifecycleState.CANCELLED)

    def terminal(self, outcome: RequestOutcome) -> None:
        terminal_state = {
            RequestOutcome.SUCCESS: RequestLifecycleState.SUCCEEDED,
            RequestOutcome.TIMEOUT: RequestLifecycleState.TIMED_OUT,
            RequestOutcome.CANCELLED: RequestLifecycleState.CANCELLED,
        }.get(outcome, RequestLifecycleState.FAILED)
        if self._lifecycle.state is not terminal_state:
            self._lifecycle.transition(terminal_state)

    def close_unexpected(self, *, cancelled: bool) -> None:
        if self._lifecycle.state not in {
            RequestLifecycleState.REJECTED,
            RequestLifecycleState.SUCCEEDED,
            RequestLifecycleState.FAILED,
            RequestLifecycleState.TIMED_OUT,
            RequestLifecycleState.CANCELLED,
        }:
            self._lifecycle.transition(
                RequestLifecycleState.CANCELLED
                if cancelled
                else RequestLifecycleState.FAILED
            )


@dataclass(slots=True)
class _BufferedIndependentRequest:
    candidate: CandidateRef
    unit: IndependentRequest
    request_id: str | None = None
    lifecycle: RequestLifecycleDriver | None = None


@dataclass(frozen=True, slots=True)
class IndependentAdmission:
    candidate: CandidateRef
    request_id: str
    unit: IndependentRequest
    lifecycle: RequestLifecycleDriver = field(repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class IndependentTerminal:
    request_id: str
    source_request_id: str


@dataclass(frozen=True, slots=True)
class IndependentAttempt:
    task: asyncio.Task[RequestResult] = field(repr=False, compare=False)
    dispatch_sequence: int
    candidate: CandidateRef


@dataclass(frozen=True, slots=True)
class _ScheduledCandidateArrival:
    due_offset_ns: int
    candidate_generation: int


class IndependentBoundsError(OverflowError):
    pass


class IndependentTrialState:
    """Private Independent-request state behind the LoadEngine Trial seam."""

    __slots__ = (
        "boundary_ns",
        "origin_ns",
        "_attempts",
        "_buffered",
        "_candidate_sequence",
        "_deferred",
        "_drain_deadline_ns",
        "_dispatch_sequence",
        "_limits",
        "_next_permit_offset_ns",
        "_pending_lag_offset_ns",
        "_pending_bytes",
        "_scheduled_candidate_arrival",
        "_source_drain_deadline_ns",
        "_state",
        "_timer_sequence",
    )

    def __init__(
        self,
        *,
        limits: TrialLimits,
        origin_ns: int,
        boundary_ns: int | None,
    ) -> None:
        self._limits = limits
        self.origin_ns = origin_ns
        self.boundary_ns = boundary_ns
        self._state = RunState()
        self._attempts: dict[asyncio.Task[RequestResult], IndependentAttempt] = {}
        self._buffered: deque[_BufferedIndependentRequest] = deque()
        self._deferred: list[tuple[int, int, _BufferedIndependentRequest]] = []
        self._candidate_sequence = 0
        self._dispatch_sequence = 0
        self._timer_sequence = 0
        self._pending_bytes = 0
        self._next_permit_offset_ns: int | None = None
        self._scheduled_candidate_arrival: _ScheduledCandidateArrival | None = None
        self._pending_lag_offset_ns: int | None = None
        self._drain_deadline_ns: int | None = None
        self._source_drain_deadline_ns: int | None = None

    @property
    def in_flight(self) -> int:
        return len(self._attempts)

    @property
    def has_attempts(self) -> bool:
        return bool(self._attempts)

    @property
    def has_buffered(self) -> bool:
        return bool(self._buffered)

    @property
    def has_deferred(self) -> bool:
        return bool(self._deferred)

    @property
    def pending_bytes(self) -> int:
        return self._pending_bytes

    @property
    def head_candidate(self) -> CandidateRef | None:
        return None if not self._buffered else self._buffered[0].candidate

    @property
    def next_permit_offset_ns(self) -> int | None:
        return self._next_permit_offset_ns

    @property
    def drain_deadline_ns(self) -> int | None:
        return self._drain_deadline_ns

    @property
    def source_drain_deadline_ns(self) -> int | None:
        return self._source_drain_deadline_ns

    def buffer_capacity(self) -> tuple[int, int]:
        return (
            self._limits.max_buffered_units - self.pending_count,
            self._limits.max_buffered_bytes - self._pending_bytes,
        )

    def buffer(
        self,
        units: Iterable[IndependentRequest],
        *,
        historical_ns: Callable[[IndependentRequest], int | None] | None = None,
    ) -> None:
        for unit in units:
            if not isinstance(unit, IndependentRequest):
                raise TypeError("fixed-concurrency Trial requires independent requests")
            if unit.serialized_bytes is None:
                raise IndependentBoundsError("Independent request serialized size is required")
            if self.pending_count >= self._limits.max_buffered_units:
                raise IndependentBoundsError(
                    "Independent request count exceeds the runtime bound"
                )
            if self._pending_bytes + unit.serialized_bytes > self._limits.max_buffered_bytes:
                raise IndependentBoundsError(
                    "Independent request bytes exceed the runtime bound"
                )
            self._buffered.append(
                _BufferedIndependentRequest(
                    CandidateRef(
                        unit.unit_id,
                        generation=self._candidate_sequence,
                        kind=CandidateKind.INDEPENDENT,
                        historical_ns=None if historical_ns is None else historical_ns(unit),
                    ),
                    unit,
                )
            )
            self._candidate_sequence += 1
            self._pending_bytes += unit.serialized_bytes
            self._state.max_buffered_units = max(
                self._state.max_buffered_units, self.pending_count
            )
            self._state.max_buffered_bytes = max(
                self._state.max_buffered_bytes, self._pending_bytes
            )

    def begin_admission(
        self,
        *,
        request_id: str | None = None,
        request_id_factory: Callable[[], str] | None = None,
        lifecycle_observer=None,
    ) -> IndependentAdmission:
        pending = self._buffered[0]
        if pending.lifecycle is None:
            if request_id is None:
                if request_id_factory is None:
                    raise ValueError("Independent admission requires a request identity")
                request_id = request_id_factory()
            pending.request_id = request_id
            pending.lifecycle = RequestLifecycleDriver(request_id, lifecycle_observer)
            pending.lifecycle.ready()
        pending.lifecycle.admission_pending()
        return IndependentAdmission(
            pending.candidate,
            pending.request_id,
            pending.unit,
            pending.lifecycle,
        )

    def defer(self, admission: IndependentAdmission, *, due_ns: int, now_ns: int) -> None:
        if due_ns <= now_ns:
            raise ValueError("deferred request must become ready in the future")
        pending = self._require_head(admission)
        pending.lifecycle.deferred()
        self._buffered.popleft()
        heapq.heappush(self._deferred, (due_ns, self._timer_sequence, pending))
        self._timer_sequence += 1
        self._state.max_timer_references = max(
            self._state.max_timer_references, len(self._deferred)
        )

    def reject(self, admission: IndependentAdmission) -> IndependentTerminal:
        self._require_head(admission).lifecycle.rejected()
        return IndependentTerminal(admission.request_id, admission.unit.request.source_request_id)

    def release_rejected(self, admission: IndependentAdmission) -> None:
        self._release_head(self._require_head(admission))
        self._state.total += 1
        self._state.rejected += 1

    def admit(self, admission: IndependentAdmission) -> IndependentAdmission:
        pending = self._require_head(admission)
        pending.lifecycle.admitted()
        self._release_head(pending)
        self._state.admitted += 1
        return admission

    def register_attempt(
        self, task: asyncio.Task[RequestResult], candidate: CandidateRef
    ) -> IndependentAttempt:
        if len(self._attempts) >= self._limits.max_in_flight:
            raise IndependentBoundsError("Independent Attempt count exceeds the runtime bound")
        attempt = IndependentAttempt(task, self._dispatch_sequence, candidate)
        self._attempts[task] = attempt
        self._dispatch_sequence += 1
        self._state.max_in_flight = max(self._state.max_in_flight, len(self._attempts))
        return attempt

    def ordered_completions(self) -> tuple[IndependentAttempt, ...]:
        return tuple(
            sorted(
                (attempt for task, attempt in self._attempts.items() if task.done()),
                key=lambda item: item.dispatch_sequence,
            )
        )

    def release_attempt(self, task: asyncio.Task[RequestResult]) -> IndependentAttempt:
        return self._attempts.pop(task)

    def complete_attempt(
        self, attempt: IndependentAttempt, result: RequestResult
    ) -> None:
        self.record_result(result)
        self.release_attempt(attempt.task)

    def attempt_tasks(self) -> tuple[asyncio.Task[RequestResult], ...]:
        return tuple(self._attempts)

    async def cancel_attempts(self) -> None:
        tasks = tuple(self._attempts)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._attempts.clear()

    def expire_pending(self) -> tuple[IndependentTerminal, ...]:
        pending_requests = [item[2] for item in self._deferred]
        pending_requests.extend(self._buffered)
        expired = []
        for pending in pending_requests:
            if pending.lifecycle is not None and pending.lifecycle.can_expire():
                pending.lifecycle.expired()
                self._state.total += 1
                self._state.expired += 1
                expired.append(
                    IndependentTerminal(
                        pending.request_id,
                        pending.unit.request.source_request_id,
                    )
                )
        return tuple(expired)

    def release_expired(self) -> None:
        self._deferred.clear()
        self._buffered.clear()
        self._pending_bytes = 0

    def activate_due(self, now_ns: int) -> None:
        while self._deferred and self._deferred[0][0] <= now_ns:
            _due_ns, _sequence, pending = heapq.heappop(self._deferred)
            pending.lifecycle.ready()
            scheduled = self._scheduled_candidate_arrival
            if (
                scheduled is not None
                and pending.candidate.generation == scheduled.candidate_generation
            ):
                self._buffered.appendleft(pending)
            else:
                self._buffered.append(pending)

    @property
    def pending_count(self) -> int:
        return len(self._buffered) + len(self._deferred)

    def _require_head(self, admission: IndependentAdmission) -> _BufferedIndependentRequest:
        if not self._buffered or self._buffered[0].candidate != admission.candidate:
            raise ValueError("Independent admission does not reference the ready candidate")
        pending = self._buffered[0]
        if pending.lifecycle is not admission.lifecycle:
            raise ValueError("Independent admission lifecycle is stale")
        return pending

    def _release_head(self, pending: _BufferedIndependentRequest) -> None:
        self._buffered.popleft()
        self._pending_bytes -= pending.unit.serialized_bytes

    def record_result(self, result: RequestResult) -> None:
        self._state.total += 1
        if result.outcome is RequestOutcome.SUCCESS:
            self._state.succeeded += 1
        else:
            self._state.failed += 1

    def record_unmet_permit(self) -> None:
        self._state.unmet_permits += 1

    def record_dispatch_lag(self, lag_ns: int) -> None:
        self._state.max_dispatch_lag_ns = max(self._state.max_dispatch_lag_ns, lag_ns)

    def record_scheduler_wait(self, elapsed_ns: int) -> None:
        self._state.scheduler_wait_ns += elapsed_ns

    def record_event_loop_lag(self, lag_ns: int) -> None:
        self._state.max_event_loop_lag_ns = lag_ns

    def boundary_reached(self, now_ns: int) -> bool:
        return self.boundary_ns is not None and now_ns >= self.boundary_ns

    def begin_drain(self, now_ns: int, timeout_ns: int) -> bool:
        if self._drain_deadline_ns is not None:
            return False
        self._drain_deadline_ns = now_ns + timeout_ns
        return True

    def ensure_source_drain_deadline(self, now_ns: int, timeout_ns: int) -> int:
        if self._source_drain_deadline_ns is None:
            self._source_drain_deadline_ns = now_ns + timeout_ns
        return self._source_drain_deadline_ns

    def permit_due(self, now_ns: int) -> bool:
        return self._next_permit_offset_ns is not None and now_ns >= (
            self.origin_ns + self._next_permit_offset_ns
        )

    def schedule_permit(self, due_offset_ns: int | None) -> None:
        self._next_permit_offset_ns = due_offset_ns

    def take_permit(self) -> int | None:
        due_offset_ns = self._next_permit_offset_ns
        self._next_permit_offset_ns = None
        return due_offset_ns

    def candidate_arrival_due(self, now_ns: int) -> bool:
        scheduled = self._scheduled_candidate_arrival
        return (
            scheduled is not None
            and bool(self._buffered)
            and len(self._attempts) < self._limits.max_in_flight
            and self._buffered[0].candidate.generation
            == scheduled.candidate_generation
            and now_ns >= self.origin_ns + scheduled.due_offset_ns
        )

    def schedule_candidate_arrival(self, due_offset_ns: int) -> None:
        if self._scheduled_candidate_arrival is None and self._buffered:
            self._scheduled_candidate_arrival = _ScheduledCandidateArrival(
                due_offset_ns,
                self._buffered[0].candidate.generation,
            )

    def has_scheduled_candidate_arrival(self) -> bool:
        return self._scheduled_candidate_arrival is not None

    def consume_candidate_arrival(self) -> int:
        scheduled = self._scheduled_candidate_arrival
        if scheduled is None:
            raise RuntimeError("Independent candidate arrival is not scheduled")
        self._scheduled_candidate_arrival = None
        return scheduled.due_offset_ns

    def schedule_lag_sample(self, due_offset_ns: int) -> None:
        if self._pending_lag_offset_ns is not None:
            raise RuntimeError("Trial lag sample was not published before the next dispatch")
        self._pending_lag_offset_ns = due_offset_ns

    def take_lag_sample(self) -> int | None:
        due_offset_ns = self._pending_lag_offset_ns
        self._pending_lag_offset_ns = None
        return due_offset_ns

    def at_candidate_bound(self) -> bool:
        return (
            self.pending_count >= self._limits.max_buffered_units
            or self._pending_bytes >= self._limits.max_buffered_bytes
            or bool(self._deferred)
        )

    def next_progress_due_ns(self) -> int | None:
        due_ns = self.boundary_ns
        if self._next_permit_offset_ns is not None:
            permit_due_ns = self.origin_ns + self._next_permit_offset_ns
            due_ns = permit_due_ns if due_ns is None else min(permit_due_ns, due_ns)
        scheduled = self._scheduled_candidate_arrival
        if (
            scheduled is not None
            and self._buffered
            and len(self._attempts) < self._limits.max_in_flight
            and self._buffered[0].candidate.generation
            == scheduled.candidate_generation
        ):
            candidate_due_ns = self.origin_ns + scheduled.due_offset_ns
            due_ns = candidate_due_ns if due_ns is None else min(candidate_due_ns, due_ns)
        if self._deferred:
            timer_due_ns = self._deferred[0][0]
            due_ns = timer_due_ns if due_ns is None else min(timer_due_ns, due_ns)
        return due_ns

    def clear_transient_references(self) -> None:
        self._scheduled_candidate_arrival = None
        self._next_permit_offset_ns = None
        self._pending_lag_offset_ns = None

    def observe_references(self) -> None:
        references = (
            len(self._deferred)
            + (self._scheduled_candidate_arrival is not None)
            + (self._next_permit_offset_ns is not None)
        )
        self._state.max_timer_references = max(
            self._state.max_timer_references, references
        )

    def final_snapshot(self) -> TrialSummary:
        return TrialSummary(
            total=self._state.total,
            succeeded=self._state.succeeded,
            failed=self._state.failed,
            attempts=self._dispatch_sequence,
            admitted=self._state.admitted,
            rejected=self._state.rejected,
            expired=self._state.expired,
            max_in_flight=self._state.max_in_flight,
            unmet_permits=self._state.unmet_permits,
            max_dispatch_lag_ns=self._state.max_dispatch_lag_ns,
            max_buffered_units=self._state.max_buffered_units,
            max_buffered_mb=self._state.max_buffered_bytes / BYTES_PER_MB,
            max_attempt_tasks=self._state.max_in_flight,
            max_timer_references=max(
                self._state.max_timer_references, len(self._deferred)
            ),
            remaining_attempt_tasks=len(self._attempts),
            remaining_timer_references=(
                len(self._deferred)
                + (self._scheduled_candidate_arrival is not None)
                + (self._next_permit_offset_ns is not None)
            ),
            scheduler_wait_ns=self._state.scheduler_wait_ns,
            max_event_loop_lag_ns=self._state.max_event_loop_lag_ns,
        )


def runtime_reference_counts(runtime) -> tuple[int, int, int]:
    attempt_tasks = len(runtime.state.tasks | set(runtime.attempts))
    if hasattr(runtime, "active"):
        return (
            attempt_tasks,
            len(runtime.thinking)
            + (runtime.next_permit_offset_ns is not None)
            + (runtime.active_permit_offset_ns is not None),
            sum(
                map(
                    len,
                    (
                        runtime.active,
                        runtime.buffered,
                        runtime.ready,
                        runtime.thinking,
                        runtime.attempts,
                    ),
                )
            )
            + (runtime.permit_turn_candidate is not None),
        )
    return (
        attempt_tasks,
        len(runtime.deferred)
        + (runtime.scheduled_candidate_arrival is not None)
        + (runtime.next_permit_offset_ns is not None),
        0,
    )


def observe_runtime_references(runtime) -> None:
    _attempt_tasks, timer_references, session_references = runtime_reference_counts(runtime)
    runtime.state.max_timer_references = max(
        runtime.state.max_timer_references, timer_references
    )
    runtime.state.max_session_references = max(
        runtime.state.max_session_references, session_references
    )
