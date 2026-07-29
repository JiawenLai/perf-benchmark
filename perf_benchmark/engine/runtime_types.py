import asyncio
from dataclasses import dataclass, field
from functools import partialmethod

from perf_benchmark.core.memory import BYTES_PER_MB
from perf_benchmark.core.runtime import (
    RequestLifecycle,
    RequestLifecycleState,
    RequestOutcome,
    RequestResult,
)
from perf_benchmark.engine.trial import CandidateRef, TrialLimits


class RuntimeBoundsError(OverflowError):
    pass


@dataclass(frozen=True, slots=True)
class RuntimeAttempt:
    task: asyncio.Task[RequestResult] = field(repr=False, compare=False)
    dispatch_sequence: int
    candidate: CandidateRef


@dataclass(slots=True)
class RunState:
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


class TrialRuntimeState:
    __slots__ = (
        "_attempts",
        "_candidate_sequence",
        "_dispatch_sequence",
        "boundary_ns",
        "origin_ns",
        "_drain_deadline_ns",
        "_limits",
        "_next_permit_offset_ns",
        "_pending_lag_offset_ns",
        "_pending_bytes",
        "_state",
        "_timer_sequence",
    )

    def __init__(
        self, *, limits: TrialLimits, origin_ns: int, boundary_ns: int | None
    ) -> None:
        self._limits = limits
        self.origin_ns = origin_ns
        self.boundary_ns = boundary_ns
        self._state = RunState()
        self._attempts: dict[asyncio.Task[RequestResult], RuntimeAttempt] = {}
        self._candidate_sequence = 0
        self._dispatch_sequence = 0
        self._drain_deadline_ns: int | None = None
        self._next_permit_offset_ns: int | None = None
        self._pending_lag_offset_ns: int | None = None
        self._pending_bytes = 0
        self._timer_sequence = 0

    @property
    def in_flight(self) -> int:
        return len(self._attempts)

    @property
    def drain_deadline_ns(self) -> int | None:
        return self._drain_deadline_ns

    @property
    def next_permit_offset_ns(self) -> int | None:
        return self._next_permit_offset_ns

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

    def schedule_lag_sample(self, due_offset_ns: int) -> None:
        if self._pending_lag_offset_ns is not None:
            raise RuntimeError("Trial lag sample was not published before the next dispatch")
        self._pending_lag_offset_ns = due_offset_ns

    def take_lag_sample(self) -> int | None:
        due_offset_ns = self._pending_lag_offset_ns
        self._pending_lag_offset_ns = None
        return due_offset_ns

    def clear_transient_references(self) -> None:
        self._next_permit_offset_ns = None
        self._pending_lag_offset_ns = None

    def ordered_completions(self) -> tuple[RuntimeAttempt, ...]:
        return tuple(
            sorted(
                (attempt for task, attempt in self._attempts.items() if task.done()),
                key=lambda item: item.dispatch_sequence,
            )
        )

    def attempt_tasks(self) -> tuple[asyncio.Task[RequestResult], ...]:
        return tuple(self._attempts)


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


def final_summary(
    state: RunState,
    *,
    attempts: int,
    remaining_attempt_tasks: int,
    remaining_timer_references: int,
    remaining_session_references: int = 0,
    max_timer_references: int | None = None,
) -> TrialSummary:
    return TrialSummary(
        total=state.total,
        succeeded=state.succeeded,
        failed=state.failed,
        attempts=attempts,
        admitted=state.admitted,
        rejected=state.rejected,
        expired=state.expired,
        max_in_flight=state.max_in_flight,
        unmet_permits=state.unmet_permits,
        max_dispatch_lag_ns=state.max_dispatch_lag_ns,
        sessions_started=state.sessions_started,
        sessions_completed=state.sessions_completed,
        sessions_failed=state.sessions_failed,
        max_active_sessions=state.max_active_sessions,
        max_buffered_units=state.max_buffered_units,
        max_context_mb=state.max_context_bytes / BYTES_PER_MB,
        max_buffered_mb=state.max_buffered_bytes / BYTES_PER_MB,
        max_attempt_tasks=state.max_in_flight,
        max_timer_references=(
            state.max_timer_references
            if max_timer_references is None
            else max_timer_references
        ),
        max_session_references=state.max_session_references,
        remaining_attempt_tasks=remaining_attempt_tasks,
        remaining_timer_references=remaining_timer_references,
        remaining_session_references=remaining_session_references,
        scheduler_wait_ns=state.scheduler_wait_ns,
        max_event_loop_lag_ns=state.max_event_loop_lag_ns,
    )


class RequestLifecycleDriver:
    __slots__ = ("_lifecycle",)

    def __init__(self, request_id: str, observer=None) -> None:
        self._lifecycle = RequestLifecycle(request_id, observer)

    def prepare(self) -> None:
        self.ready()
        self.admission_pending()
        self.admitted()

    def _transition(self, state: RequestLifecycleState) -> None:
        self._lifecycle.transition(state)

    def ready(self) -> None:
        self._lifecycle.transition(RequestLifecycleState.READY)

    def admission_pending(self) -> None:
        self._lifecycle.transition(RequestLifecycleState.ADMISSION_PENDING)

    deferred = partialmethod(_transition, RequestLifecycleState.DEFERRED)
    rejected = partialmethod(_transition, RequestLifecycleState.REJECTED)

    def admitted(self) -> None:
        self._lifecycle.transition(RequestLifecycleState.ADMITTED)

    def scheduled(self) -> None:
        self._lifecycle.transition(RequestLifecycleState.SCHEDULED)

    def in_flight(self) -> None:
        self._lifecycle.transition(RequestLifecycleState.IN_FLIGHT)

    def streaming(self) -> None:
        if self._lifecycle.state is RequestLifecycleState.IN_FLIGHT:
            self._lifecycle.transition(RequestLifecycleState.STREAMING)

    expired = partialmethod(_transition, RequestLifecycleState.EXPIRED)

    def can_expire(self) -> bool:
        return self._lifecycle.state in {
            RequestLifecycleState.READY,
            RequestLifecycleState.ADMISSION_PENDING,
            RequestLifecycleState.DEFERRED,
        }

    cancelled = partialmethod(_transition, RequestLifecycleState.CANCELLED)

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
