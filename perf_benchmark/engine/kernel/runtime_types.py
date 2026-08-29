import asyncio
from dataclasses import field, make_dataclass
from operator import attrgetter
from typing import NamedTuple

from perf_benchmark.core.memory import BYTES_PER_MB
from perf_benchmark.core.runtime import RequestOutcome, RequestResult
from perf_benchmark.engine.kernel.trial import CandidateRef, TrialLimits


class RuntimeBoundsError(OverflowError):
    pass


def require(condition: bool, error: BaseException) -> None:
    if not condition:
        raise error


RuntimeAttempt = make_dataclass(
    "RuntimeAttempt",
    (
        ("task", asyncio.Task[RequestResult], field(repr=False, compare=False)),
        ("dispatch_sequence", int),
        ("candidate", CandidateRef),
    ),
    frozen=True,
    slots=True,
)
SettledAttempt = NamedTuple(
    "SettledAttempt",
    (
        ("dispatch_sequence", int),
        ("candidate", CandidateRef),
        ("result", RequestResult | None),
        ("error", BaseException | None),
        ("cancelled", bool),
    ),
)
CompletedAttempt = NamedTuple(
    "CompletedAttempt", (("dispatch_sequence", int), ("candidate", CandidateRef), ("result", RequestResult))
)
RuntimeProgress = NamedTuple(
    "RuntimeProgress",
    (("attempts", bool), ("sleeping", bool), ("blocked", bool), ("stall", str)),
)
IndependentTerminal = NamedTuple(
    "IndependentTerminal", (("request_id", str), ("source_request_id", str))
)
SessionTerminal = NamedTuple(
    "SessionTerminal", (("session_id", str), ("turns_completed", int))
)


RunState = make_dataclass(
    "RunState",
    ((name, int, field(default=0)) for name in (
        "total succeeded failed max_in_flight max_dispatch_lag_ns sessions_started "
        "sessions_completed sessions_failed max_active_sessions scheduler_wait_ns unmet_permits "
        "admitted rejected expired max_event_loop_lag_ns max_context_bytes max_buffered_units "
        "max_buffered_bytes max_timer_references max_session_references cancelled"
    ).split()),
    slots=True,
)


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
        self._attempts: dict[int, RuntimeAttempt] = {}
        self._candidate_sequence = 0
        self._dispatch_sequence = 0
        self._drain_deadline_ns: int | None = None
        self._next_permit_offset_ns: int | None = None
        self._pending_lag_offset_ns: int | None = None
        self._pending_bytes = 0
        self._timer_sequence = 0

    in_flight = property(lambda self: len(self._attempts))
    drain_deadline_ns = property(attrgetter("_drain_deadline_ns"))
    next_permit_offset_ns = property(attrgetter("_next_permit_offset_ns"))

    active_session_ids: tuple[str, ...] = ()

    def record_result(self, result: RequestResult) -> None:
        self._state.total += 1
        if result.outcome is RequestOutcome.SUCCESS:
            self._state.succeeded += 1
        else:
            self._state.failed += 1
            self._state.cancelled += result.outcome is RequestOutcome.CANCELLED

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
        require(
            self._pending_lag_offset_ns is None,
            RuntimeError("Trial lag sample was not published before the next dispatch"),
        )
        self._pending_lag_offset_ns = due_offset_ns

    def take_lag_sample(self) -> int | None:
        due_offset_ns = self._pending_lag_offset_ns
        self._pending_lag_offset_ns = None
        return due_offset_ns

    def clear_transient_references(self) -> None:
        self._next_permit_offset_ns = None
        self._pending_lag_offset_ns = None

    @property
    def next_completion(self) -> CompletedAttempt | None:
        for attempt in self._attempts.values():
            if attempt.task.done():
                return CompletedAttempt(
                    attempt.dispatch_sequence, attempt.candidate, attempt.task.result()
                )
        return None

    async def wait_for_attempt(self, timer=None):
        waiters = (*(attempt.task for attempt in self._attempts.values()), *((timer,) if timer is not None else ()))
        return await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)

    def register_attempt(
        self,
        task: asyncio.Task[RequestResult],
        candidate: CandidateRef,
        *,
        new_request: bool = False,
    ) -> RuntimeAttempt:
        require(
            len(self._attempts) < self._limits.max_in_flight,
            RuntimeBoundsError("Attempt count exceeds the runtime bound"),
        )
        attempt = RuntimeAttempt(task, self._dispatch_sequence, candidate)
        self._attempts[attempt.dispatch_sequence] = attempt
        self._dispatch_sequence += 1
        self._state.admitted += new_request
        self._state.max_in_flight = max(self._state.max_in_flight, len(self._attempts))
        return attempt

    def release_attempt(
        self, attempt: RuntimeAttempt | CompletedAttempt | SettledAttempt
    ) -> RuntimeAttempt:
        registered = self._attempts.pop(attempt.dispatch_sequence)
        require(registered.candidate == attempt.candidate, ValueError("Attempt reference is stale"))
        return registered

    async def settle_attempts(self) -> tuple[SettledAttempt, ...]:
        attempts = tuple(self._attempts.values())
        for attempt in attempts:
            if not attempt.task.done():
                attempt.task.cancel()
        await asyncio.gather(*(attempt.task for attempt in attempts), return_exceptions=True)
        settled = tuple(self._settled(attempt) for attempt in attempts)
        self._attempts.clear()
        return settled

    async def cancel_attempts(self) -> None:
        attempts = tuple(self._attempts.values())
        for attempt in attempts:
            if not attempt.task.done():
                attempt.task.cancel()
        await asyncio.gather(*(attempt.task for attempt in attempts), return_exceptions=True)

    @staticmethod
    def _settled(attempt: RuntimeAttempt) -> SettledAttempt:
        if attempt.task.cancelled():
            return SettledAttempt(attempt.dispatch_sequence, attempt.candidate, None, None, True)
        error = attempt.task.exception()
        return SettledAttempt(
            attempt.dispatch_sequence,
            attempt.candidate,
            None if error is not None else attempt.task.result(),
            error,
            False,
        )


TrialExecutionSummary = make_dataclass(
    "TrialExecutionSummary",
    (
        *((name, int) for name in "total succeeded failed attempts admitted rejected expired max_in_flight".split()),
        *((name, int, field(default=0)) for name in "unmet_permits max_dispatch_lag_ns sessions_started sessions_completed sessions_failed max_active_sessions max_buffered_units".split()),
        (("cancelled", int, field(default=0))),
        (("session_supply_exhausted", bool, field(default=False))),
        (("session_capacity_shortfall", bool, field(default=False))),
        ("max_context_mb", float, field(default=0.0)),
        ("max_buffered_mb", float, field(default=0.0)),
        *((name, int, field(default=0, compare=False)) for name in "max_attempt_tasks max_timer_references max_session_references remaining_attempt_tasks remaining_timer_references remaining_session_references scheduler_wait_ns max_event_loop_lag_ns".split()),
    ),
    frozen=True,
    slots=True,
)
RuntimeCleanup = NamedTuple(
    "RuntimeCleanup",
    (("expired", tuple[IndependentTerminal, ...]), ("sessions", tuple[SessionTerminal, ...]), ("attempts", tuple[SettledAttempt, ...]), ("snapshot", TrialExecutionSummary)),
)


def final_summary(
    state: RunState,
    *,
    attempts: int,
    remaining_attempt_tasks: int,
    remaining_timer_references: int,
    remaining_session_references: int = 0,
    max_timer_references: int | None = None,
    session_supply_exhausted: bool = False,
    session_capacity_shortfall: bool = False,
) -> TrialExecutionSummary:
    return TrialExecutionSummary(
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
        cancelled=state.cancelled,
        max_context_mb=state.max_context_bytes / BYTES_PER_MB,
        max_buffered_mb=state.max_buffered_bytes / BYTES_PER_MB,
        session_supply_exhausted=session_supply_exhausted,
        session_capacity_shortfall=session_capacity_shortfall,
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
