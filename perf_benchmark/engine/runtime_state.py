import heapq
from collections import deque
from dataclasses import field, make_dataclass
from operator import attrgetter
from typing import Callable, Iterable, NamedTuple

from perf_benchmark.core.models import ExecutionSequence, WorkloadView
from perf_benchmark.core.runtime import RequestLifecycle, RequestLifecycleState
from perf_benchmark.retry import IndependentRetry
from perf_benchmark.engine.runtime_types import (
    RuntimeBoundsError,
    RuntimeCleanup,
    RuntimeProgress,
    IndependentTerminal,
    TrialRuntimeState,
    TrialSummary as TrialSummary,
    final_summary,
    require,
)
from perf_benchmark.engine.session_runtime_state import (
    SessionTrialState as SessionTrialState,
)
from perf_benchmark.engine.trial import CandidateKind, CandidateRef, TrialLimits


_BufferedIndependentRequest = make_dataclass(
    "_BufferedIndependentRequest",
    (
        ("candidate", CandidateRef),
        ("unit", ExecutionSequence),
        ("request_id", str | None, field(default=None)),
        ("lifecycle", RequestLifecycle | None, field(default=None)),
    ),
    slots=True,
)
IndependentAdmission = make_dataclass(
    "IndependentAdmission",
    (
        ("candidate", CandidateRef),
        ("request_id", str),
        ("unit", ExecutionSequence),
        ("lifecycle", RequestLifecycle, field(repr=False, compare=False)),
    ),
    frozen=True,
    slots=True,
)
_ScheduledCandidateArrival = NamedTuple(
    "_ScheduledCandidateArrival", (("due_offset_ns", int), ("candidate_generation", int))
)


class IndependentTrialState(TrialRuntimeState):
    # Private Independent-request state behind the LoadEngine Trial seam.

    __slots__ = (
        "_buffered",
        "_deferred",
        "_scheduled_candidate_arrival",
        "_source_drain_deadline_ns",
        "_retries",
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
        self._retries: list[tuple[int, int, IndependentRetry]] = []

    has_attempts = property(lambda self: bool(self._attempts))
    has_buffered = property(lambda self: bool(self._buffered))
    has_deferred = property(lambda self: bool(self._deferred))
    has_retries = property(lambda self: bool(self._retries))
    pending_bytes = property(attrgetter("_pending_bytes"))
    head_candidate = property(
        lambda self: None if not self._buffered else self._buffered[0].candidate
    )
    source_drain_deadline_ns = property(attrgetter("_source_drain_deadline_ns"))

    buffer_capacity = property(
        lambda self: (
            self._limits.max_buffered_units - self.pending_count,
            self._limits.max_buffered_bytes - self._pending_bytes,
        )
    )

    def buffer(
        self,
        units: Iterable[ExecutionSequence],
        *,
        historical_ns: Callable[[ExecutionSequence], int | None] | None = None,
    ) -> None:
        for unit in units:
            require(
                isinstance(unit, ExecutionSequence) and unit.workload_view is WorkloadView.REQUEST,
                TypeError("fixed-concurrency Trial requires Request View Sequences"),
            )
            require(
                unit.serialized_bytes is not None,
                RuntimeBoundsError("Independent request serialized size is required"),
            )
            require(
                self.pending_count < self._limits.max_buffered_units,
                RuntimeBoundsError("Independent request count exceeds the runtime bound"),
            )
            require(
                self._pending_bytes + unit.serialized_bytes <= self._limits.max_buffered_bytes,
                RuntimeBoundsError("Independent request bytes exceed the runtime bound"),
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
            self._state.max_buffered_units = max(self._state.max_buffered_units, self.pending_count)
            self._state.max_buffered_bytes = max(
                self._state.max_buffered_bytes, self._pending_bytes
            )

    def transition_head_admission(
        self,
        *,
        request_id: str | None = None,
        request_id_factory: Callable[[], str] | None = None,
        lifecycle_observer=None,
        admit: bool = False,
    ) -> IndependentAdmission:
        pending = self._buffered[0]
        if pending.lifecycle is None:
            if request_id is None:
                require(
                    request_id_factory is not None,
                    ValueError("Independent admission requires a request identity"),
                )
                request_id = request_id_factory()
            pending.request_id = request_id
            pending.lifecycle = RequestLifecycle(request_id, lifecycle_observer)
            pending.lifecycle.transition(RequestLifecycleState.READY)
        pending.lifecycle.transition(RequestLifecycleState.ADMISSION_PENDING)
        if admit:
            pending.lifecycle.transition(RequestLifecycleState.ADMITTED)
            self._release_head(pending)
            self._state.admitted += 1
        return IndependentAdmission(
            pending.candidate,
            pending.request_id,
            pending.unit,
            pending.lifecycle,
        )

    def defer(self, admission: IndependentAdmission, *, due_ns: int, now_ns: int) -> None:
        require(
            due_ns > now_ns,
            ValueError("deferred request must become ready in the future"),
        )
        pending = self._require_head(admission)
        pending.lifecycle.transition(RequestLifecycleState.DEFERRED)
        self._buffered.popleft()
        heapq.heappush(self._deferred, (due_ns, self._timer_sequence, pending))
        self._timer_sequence += 1
        self.observe_references()

    def reject(self, admission: IndependentAdmission) -> IndependentTerminal:
        self._require_head(admission).lifecycle.transition(RequestLifecycleState.REJECTED)
        return IndependentTerminal(admission.request_id, admission.unit.request.source_request_id)

    def release_rejected(self, admission: IndependentAdmission) -> None:
        self._release_head(self._require_head(admission))
        self._state.total += 1
        self._state.rejected += 1

    def admit(self, admission: IndependentAdmission) -> IndependentAdmission:
        pending = self._require_head(admission)
        pending.lifecycle.transition(RequestLifecycleState.ADMITTED)
        self._release_head(pending)
        self._state.admitted += 1
        return admission

    async def cleanup(self) -> RuntimeCleanup:
        attempts = await self.settle_attempts()
        expired = self.take_expired()
        self.clear_transient_references()
        self._retries.clear()
        return RuntimeCleanup(
            expired,
            (),
            attempts,
            self.final_snapshot(),
        )

    def take_expired(self) -> tuple[IndependentTerminal, ...]:
        pending_requests = [item[2] for item in self._deferred]
        pending_requests.extend(self._buffered)
        expired = []
        for pending in pending_requests:
            if pending.lifecycle is not None and pending.lifecycle.state in {
                RequestLifecycleState.READY,
                RequestLifecycleState.ADMISSION_PENDING,
                RequestLifecycleState.DEFERRED,
            }:
                pending.lifecycle.transition(RequestLifecycleState.EXPIRED)
                self._state.total += 1
                self._state.expired += 1
                expired.append(
                    IndependentTerminal(
                        pending.request_id,
                        pending.unit.request.source_request_id,
                    )
                )
        terminals = tuple(expired)
        self._deferred.clear()
        self._buffered.clear()
        self._pending_bytes = 0
        return terminals

    def activate_due(self, now_ns: int) -> tuple[IndependentRetry, ...]:
        while self._deferred and self._deferred[0][0] <= now_ns:
            _due_ns, _sequence, pending = heapq.heappop(self._deferred)
            pending.lifecycle.transition(RequestLifecycleState.READY)
            scheduled = self._scheduled_candidate_arrival
            if (
                scheduled is not None
                and pending.candidate.generation == scheduled.candidate_generation
            ):
                self._buffered.appendleft(pending)
            else:
                self._buffered.append(pending)
        ready = []
        capacity = self._limits.max_in_flight - len(self._attempts)
        while self._retries and self._retries[0][0] <= now_ns and len(ready) < capacity:
            _due_ns, _sequence, retry = heapq.heappop(self._retries)
            ready.append(retry)
        return tuple(ready)

    def schedule_retry(self, retry: IndependentRetry, *, due_ns: int) -> None:
        heapq.heappush(self._retries, (due_ns, self._timer_sequence, retry))
        self._timer_sequence += 1
        self.observe_references()

    pending_count = property(lambda self: len(self._buffered) + len(self._deferred))

    def _require_head(self, admission: IndependentAdmission) -> _BufferedIndependentRequest:
        require(
            bool(self._buffered) and self._buffered[0].candidate == admission.candidate,
            ValueError("Independent admission does not reference the ready candidate"),
        )
        pending = self._buffered[0]
        require(
            pending.lifecycle is admission.lifecycle,
            ValueError("Independent admission lifecycle is stale"),
        )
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
            and self._buffered[0].candidate.generation == scheduled.candidate_generation
            and now_ns >= self.origin_ns + scheduled.due_offset_ns
        )

    def schedule_candidate_arrival(self, due_offset_ns: int) -> None:
        if self._scheduled_candidate_arrival is None and self._buffered:
            self._scheduled_candidate_arrival = _ScheduledCandidateArrival(
                due_offset_ns,
                self._buffered[0].candidate.generation,
            )
            self.observe_references()

    def schedule_permit(self, due_offset_ns: int | None) -> None:
        super().schedule_permit(due_offset_ns)
        if due_offset_ns is not None:
            self.observe_references()

    has_scheduled_candidate_arrival = property(
        lambda self: self._scheduled_candidate_arrival is not None
    )

    def consume_candidate_arrival(self) -> int:
        scheduled = self._scheduled_candidate_arrival
        require(
            scheduled is not None,
            RuntimeError("Independent candidate arrival is not scheduled"),
        )
        self._scheduled_candidate_arrival = None
        return scheduled.due_offset_ns

    at_candidate_bound = property(
        lambda self: (
            self.pending_count >= self._limits.max_buffered_units
            or self._pending_bytes >= self._limits.max_buffered_bytes
            or bool(self._deferred)
        )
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
            and self._buffered[0].candidate.generation == scheduled.candidate_generation
        ):
            candidate_due_ns = self.origin_ns + scheduled.due_offset_ns
            due_ns = candidate_due_ns if due_ns is None else min(candidate_due_ns, due_ns)
        if self._deferred:
            timer_due_ns = self._deferred[0][0]
            due_ns = timer_due_ns if due_ns is None else min(timer_due_ns, due_ns)
        if self._retries:
            retry_due_ns = self._retries[0][0]
            due_ns = retry_due_ns if due_ns is None else min(retry_due_ns, due_ns)
        return due_ns

    progress = property(
        lambda self: RuntimeProgress(
            self.has_attempts,
            self.has_deferred or bool(self._retries),
            self.has_buffered or bool(self._retries),
            "fixed-concurrency Trial made no scheduling progress",
        )
    )

    def clear_transient_references(self) -> None:
        super().clear_transient_references()
        self._scheduled_candidate_arrival = None

    def observe_references(self) -> None:
        references = (
            len(self._deferred)
            + len(self._retries)
            + (self._scheduled_candidate_arrival is not None)
            + (self._next_permit_offset_ns is not None)
        )
        self._state.max_timer_references = max(self._state.max_timer_references, references)

    def final_snapshot(self):
        return final_summary(
            self._state,
            attempts=self._dispatch_sequence,
            max_timer_references=max(self._state.max_timer_references, len(self._deferred)),
            remaining_attempt_tasks=len(self._attempts),
            remaining_timer_references=(
                len(self._deferred)
                + len(self._retries)
                + (self._scheduled_candidate_arrival is not None)
                + (self._next_permit_offset_ns is not None)
            ),
        )
