import asyncio
import heapq
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Iterable

from perf_benchmark.core.models import IndependentRequest
from perf_benchmark.core.runtime import RequestResult
from perf_benchmark.engine.runtime_types import (
    RequestLifecycleDriver,
    RuntimeAttempt,
    RuntimeBoundsError,
    TrialRuntimeState,
    TrialSummary,
    final_summary,
)
from perf_benchmark.engine.session_runtime_state import (
    SessionTrialState as SessionTrialState,
)
from perf_benchmark.engine.trial import CandidateKind, CandidateRef, TrialLimits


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
class _ScheduledCandidateArrival:
    due_offset_ns: int
    candidate_generation: int


IndependentBoundsError = RuntimeBoundsError


class IndependentTrialState(TrialRuntimeState):
    """Private Independent-request state behind the LoadEngine Trial seam."""

    __slots__ = (
        "_buffered",
        "_deferred",
        "_scheduled_candidate_arrival",
        "_source_drain_deadline_ns",
    )

    def __init__(
        self,
        *,
        limits: TrialLimits,
        origin_ns: int,
        boundary_ns: int | None,
    ) -> None:
        super().__init__(limits=limits, origin_ns=origin_ns, boundary_ns=boundary_ns)
        self._buffered: deque[_BufferedIndependentRequest] = deque()
        self._deferred: list[tuple[int, int, _BufferedIndependentRequest]] = []
        self._scheduled_candidate_arrival: _ScheduledCandidateArrival | None = None
        self._source_drain_deadline_ns: int | None = None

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
    ) -> RuntimeAttempt:
        if len(self._attempts) >= self._limits.max_in_flight:
            raise IndependentBoundsError("Independent Attempt count exceeds the runtime bound")
        attempt = RuntimeAttempt(task, self._dispatch_sequence, candidate)
        self._attempts[task] = attempt
        self._dispatch_sequence += 1
        self._state.max_in_flight = max(self._state.max_in_flight, len(self._attempts))
        return attempt

    def release_attempt(self, task: asyncio.Task[RequestResult]) -> RuntimeAttempt:
        return self._attempts.pop(task)

    def complete_attempt(
        self, attempt: RuntimeAttempt, result: RequestResult
    ) -> None:
        self.record_result(result)
        self.release_attempt(attempt.task)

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

    def ensure_source_drain_deadline(self, now_ns: int, timeout_ns: int) -> int:
        if self._source_drain_deadline_ns is None:
            self._source_drain_deadline_ns = now_ns + timeout_ns
        return self._source_drain_deadline_ns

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
        super().clear_transient_references()
        self._scheduled_candidate_arrival = None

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
        return final_summary(
            self._state,
            attempts=self._dispatch_sequence,
            max_timer_references=max(
                self._state.max_timer_references, len(self._deferred)
            ),
            remaining_attempt_tasks=len(self._attempts),
            remaining_timer_references=(
                len(self._deferred)
                + (self._scheduled_candidate_arrival is not None)
                + (self._next_permit_offset_ns is not None)
            ),
        )
