import asyncio
import heapq
from collections import deque
from dataclasses import field, make_dataclass
from typing import Callable, Iterable, NamedTuple

from perf_benchmark.core.memory import format_mb
from perf_benchmark.core.models import ExecutionSequence, ModelInput, Turn, WorkloadView
from perf_benchmark.core.runtime import RequestResult
from perf_benchmark.engine.kernel.runtime_types import (
    RuntimeAttempt,
    RuntimeBoundsError,
    RuntimeCleanup,
    RuntimeProgress,
    SessionTerminal,
    TrialRuntimeState,
    TrialExecutionSummary,
    final_summary,
    require,
)
from perf_benchmark.engine.policies.session import ContextState
from perf_benchmark.engine.kernel.trial import CandidateKind, CandidateRef, TrialLimits


SessionTurnState = make_dataclass(
    "SessionTurnState",
    (
        ("session_id", str),
        ("unit_id", str),
        ("turn_offset", int),
        ("turn", Turn | None),
        ("context_state", ContextState, field(repr=False, compare=False)),
        ("request_input", ModelInput | None, field(default=None, repr=False, compare=False)),
        *(
            (name, annotation, field(default=default))
            for name, annotation, default in (
                ("request_id", str | None, None),
                ("turns_completed", int, 0),
                ("turn_failures", int, 0),
                ("attempt_ordinal", int, 0),
                ("logical_request_ordinal", int, 0),
                ("next_ordinal", int, 0),
                ("end_ordinal", int, 0),
            )
        ),
    ),
    frozen=True,
    slots=True,
)
SessionStateView = NamedTuple(
    "SessionStateView",
    (
        ("candidate", CandidateRef | None),
        ("ready", tuple[CandidateRef, ...]),
        ("in_flight", int),
        ("active", int),
        ("buffered", int),
        ("thinking", int),
    ),
)
_BufferedSession = NamedTuple(
    "_BufferedSession", [("candidate", CandidateRef), ("unit", ExecutionSequence)]
)
_ScheduledCandidateArrival = NamedTuple(
    "_ScheduledCandidateArrival", (("due_offset_ns", int), ("candidate_generation", int))
)


_ActiveSession = make_dataclass(
    "_ActiveSession",
    (
        ("unit_id", str),
        ("turn_offset", int),
        ("session_id", str),
        ("end_ordinal", int),
        ("scheduling_order", int),
        ("next_ordinal", int),
        ("context_state", ContextState),
        *(
            (name, annotation, field(default=default))
            for name, annotation, default in (
                ("turns_completed", int, 0),
                ("turn_failures", int, 0),
                ("attempt_ordinal", int, 0),
                ("current_turn", Turn | None, None),
                ("current_input", ModelInput | None, None),
                ("current_request_id", str | None, None),
                ("logical_request_ordinal", int, 0),
            )
        ),
    ),
    slots=True,
)


class SessionTrialState(TrialRuntimeState):
    # Private Session state variant behind the LoadEngine Trial seam.

    __slots__ = (
        "_active",
        "_buffered",
        "_active_permit_offset_ns",
        "_permit_turn_candidate",
        "_ready",
        "_thinking",
        "_reselection_ready",
        "_preferred_ready",
        "_replacement_sources",
        "_supply_exhausted",
        "_scheduled_candidate_arrival",
    )

    def __init__(
        self,
        *,
        limits: TrialLimits,
        origin_ns: int,
        boundary_ns: int | None,
    ) -> None:
        super().__init__(limits=limits, origin_ns=origin_ns, boundary_ns=boundary_ns)
        self._buffered: deque[_BufferedSession] = deque()
        self._active: dict[str, _ActiveSession] = {}
        self._ready: deque[CandidateRef] = deque()
        self._thinking: list[tuple[int, int, CandidateRef]] = []
        self._reselection_ready: set[str] = set()
        self._preferred_ready: set[str] = set()
        self._replacement_sources: deque[str] = deque()
        self._supply_exhausted = limits.session_supply_count == 0
        self._active_permit_offset_ns: int | None = None
        self._permit_turn_candidate: CandidateRef | None = None
        self._scheduled_candidate_arrival: _ScheduledCandidateArrival | None = None

    has_buffered = property(lambda self: bool(self._buffered))
    head_candidate = property(
        lambda self: None if not self._buffered else self._buffered[0].candidate
    )
    has_scheduled_candidate_arrival = property(
        lambda self: self._scheduled_candidate_arrival is not None
    )

    @property
    def buffer_capacity(self) -> tuple[int, int]:
        units = self._limits.max_buffered_units - len(self._buffered)
        if self.supply_remaining is not None:
            units = min(units, self.supply_remaining)
        return units, self._limits.max_buffered_bytes - self._pending_bytes

    @property
    def supply_remaining(self) -> int | None:
        if self._limits.session_supply_count is None or self._limits.session_supply_cycle:
            return None
        return max(
            self._limits.session_supply_count - self._state.sessions_started - len(self._buffered),
            0,
        )

    @property
    def supply_exhausted(self) -> bool:
        return self._supply_exhausted

    @property
    def capacity_shortfall(self) -> bool:
        count = self._limits.session_supply_count
        return (
            count is not None
            and not self._limits.session_supply_cycle
            and count < self._limits.max_active_sessions
        )

    def mark_supply_exhausted(self) -> None:
        self._supply_exhausted = True

    def buffer(
        self,
        units: Iterable[ExecutionSequence],
        *,
        historical_ns: Callable[[ExecutionSequence], int | None] | None = None,
    ) -> None:
        for unit in units:
            if (
                self._limits.session_supply_count is not None
                and not self._limits.session_supply_cycle
                and self._state.sessions_started + len(self._buffered)
                >= self._limits.session_supply_count
            ):
                self._supply_exhausted = True
                break
            require(
                isinstance(unit, ExecutionSequence) and unit.workload_view is WorkloadView.SESSION,
                TypeError("fixed-active-Session Trial requires Session View Sequences"),
            )
            require(
                unit.serialized_bytes is not None,
                RuntimeBoundsError("Session serialized size is required"),
            )
            require(
                unit.turn_offset is not None,
                ValueError("prepared Session Turn offset is required"),
            )
            require(
                unit.serialized_bytes <= self._limits.max_buffered_bytes,
                MemoryError(
                    "prepared Session unit exceeds the input bound: "
                    f"unit_id={unit.unit_id!r}, observed_mb={format_mb(unit.serialized_bytes)}, "
                    f"configured_mb={format_mb(self._limits.max_buffered_bytes)}"
                ),
            )
            require(
                len(self._buffered) < self._limits.max_buffered_units,
                RuntimeBoundsError("Session count exceeds the runtime bound"),
            )
            require(
                self._pending_bytes + unit.serialized_bytes <= self._limits.max_buffered_bytes,
                RuntimeBoundsError("Session bytes exceed the runtime bound"),
            )
            self._buffered.append(
                _BufferedSession(
                    CandidateRef(
                        unit.unit_id,
                        generation=self._candidate_sequence,
                        kind=CandidateKind.SESSION,
                        historical_ns=None if historical_ns is None else historical_ns(unit),
                    ),
                    unit,
                )
            )
            self._candidate_sequence += 1
            self._pending_bytes += unit.serialized_bytes
            self._state.max_buffered_units = max(
                self._state.max_buffered_units, len(self._buffered)
            )
            self._state.max_buffered_bytes = max(
                self._state.max_buffered_bytes, self._pending_bytes
            )
        if self.supply_remaining == 0:
            self._supply_exhausted = True

    def activate(
        self,
        session_id: str,
        *,
        skip_first_turn: bool,
        max_request_turns: int | None,
    ) -> SessionTurnState:
        require(
            len(self._active) < self._limits.max_active_sessions,
            RuntimeBoundsError("active Session count exceeds the runtime bound"),
        )
        pending = self._buffered.popleft()
        self._pending_bytes -= pending.unit.serialized_bytes
        start_ordinal = min(
            pending.unit.turn_count,
            int(skip_first_turn),
        )
        end_ordinal = pending.unit.turn_count
        if max_request_turns is not None:
            end_ordinal = min(end_ordinal, start_ordinal + max_request_turns)
        context = ContextState(session_id=session_id, unit_id=pending.unit.unit_id)
        self._active[session_id] = _ActiveSession(
            pending.unit.unit_id,
            pending.unit.turn_offset,
            session_id,
            end_ordinal,
            pending.candidate.generation,
            start_ordinal,
            context,
        )
        self._state.sessions_started += 1
        if start_ordinal < end_ordinal:
            self._state.max_active_sessions = max(
                self._state.max_active_sessions, len(self._active)
            )
        return self._view(self._active[session_id])

    def ready_turn(self, session_id: str, turn: Turn) -> CandidateRef:
        session = self._require_session(session_id)
        require(
            not self._has_session_attempt(session_id),
            ValueError("Session already has an in-flight Turn"),
        )
        require(
            session.current_turn is None
            and session.current_request_id is None
            and turn.ordinal == session.next_ordinal,
            ValueError("Session ordered Turn transition is invalid or already pending"),
        )
        session.current_turn = turn
        candidate = self._new_turn_candidate(session)
        session.logical_request_ordinal = (
            candidate.generation
            if session.current_request_id is None
            else session.logical_request_ordinal
        )
        self._ready.append(candidate)
        return candidate

    def begin_turn(self, candidate: CandidateRef) -> SessionTurnState:
        require(candidate in self._ready, ValueError("Session Turn is not ready"))
        session = self._require_session(candidate.session_id)
        require(
            not self._has_session_attempt(session.session_id),
            ValueError("Session already has an in-flight Turn"),
        )
        require(
            session.current_turn is not None
            and session.current_turn.turn_id == candidate.candidate_id,
            ValueError("Session Turn candidate is stale"),
        )
        self._ready.remove(candidate)
        return self._view(session)

    def session_turn(self, session_id: str) -> SessionTurnState:
        return self._view(self._require_session(session_id))

    active_session_ids = property(lambda self: tuple(self._active))

    def prepare_request(
        self, session_id: str, request_input: ModelInput, *, request_id: str
    ) -> None:
        session = self._require_session(session_id)
        session.current_input = request_input
        session.current_request_id = request_id

    def register_attempt(
        self,
        task: asyncio.Task[RequestResult],
        candidate: CandidateRef,
        *,
        new_request: bool = False,
    ) -> RuntimeAttempt:
        session = self._require_session(candidate.session_id)
        require(
            not self._has_session_attempt(session.session_id),
            ValueError("Session already has an in-flight Turn"),
        )
        return super().register_attempt(task, candidate, new_request=new_request)

    def record_turn_success(self, session_id: str) -> SessionTurnState:
        session = self._require_session(session_id)
        session.turns_completed += 1
        session.turn_failures = 0
        session.attempt_ordinal = 0
        return self._view(session)

    def record_request_retry(self, session_id: str) -> tuple[SessionTurnState, CandidateRef]:
        session = self._require_session(session_id)
        session.attempt_ordinal += 1
        return self._view(session), self._new_turn_candidate(session)

    def observe_context(self, session_id: str) -> None:
        session = self._require_session(session_id)
        context_bytes = session.context_state.bytes_used
        require(
            context_bytes <= self._limits.max_context_bytes,
            MemoryError(
                "Session context exceeds its frozen bound: "
                f"session_id={session.session_id!r}, unit_id={session.unit_id!r}, "
                f"observed_mb={format_mb(context_bytes)}, "
                f"configured_mb={format_mb(self._limits.max_context_bytes)}"
            ),
        )
        self._state.max_context_bytes = max(self._state.max_context_bytes, context_bytes)

    def advance_turn(self, session_id: str, turn: Turn) -> CandidateRef:
        session = self._require_session(session_id)
        require(
            not self._has_session_attempt(session_id),
            ValueError("Session already has an in-flight Turn"),
        )
        next_ordinal = session.next_ordinal + 1
        require(
            session.current_request_id is not None and turn.ordinal == next_ordinal,
            ValueError("Session requires a completed ordered Turn transition"),
        )
        session.next_ordinal = next_ordinal
        session.current_turn = turn
        session.current_input = None
        session.current_request_id = None
        return self._new_turn_candidate(session)

    def schedule_turn(
        self,
        candidate: CandidateRef,
        *,
        due_ns: int | None,
        continuity: bool = False,
        preferred: bool = False,
    ) -> None:
        self._require_session(candidate.session_id)
        require(
            not (continuity and preferred),
            ValueError("a ready Turn cannot be both continuity and retry preferred"),
        )
        if continuity:
            self._reselection_ready.add(candidate.candidate_id)
        if preferred:
            self._preferred_ready.add(candidate.candidate_id)
        if due_ns is None:
            self._ready.append(candidate)
            return
        heapq.heappush(self._thinking, (due_ns, self._timer_sequence, candidate))
        self._timer_sequence += 1
        self.observe_references()

    def activate_due(self, now_ns: int) -> tuple[CandidateRef, ...]:
        activated = []
        while self._thinking and self._thinking[0][0] <= now_ns:
            _due_ns, _sequence, candidate = heapq.heappop(self._thinking)
            session = self._active.get(candidate.session_id)
            if (
                session is not None
                and session.current_turn is not None
                and session.current_turn.turn_id == candidate.candidate_id
            ):
                self._ready.append(candidate)
                activated.append(candidate)
        return tuple(activated)

    def take_reselection(self, candidate: CandidateRef) -> bool:
        if candidate.candidate_id not in self._reselection_ready:
            return False
        self._reselection_ready.remove(candidate.candidate_id)
        return True

    def take_preference(self, candidate: CandidateRef) -> bool:
        if candidate.candidate_id not in self._preferred_ready:
            return False
        self._preferred_ready.remove(candidate.candidate_id)
        return True

    def terminate_session(self, session_id: str, *, succeeded: bool) -> SessionTurnState:
        session = self._require_session(session_id)
        require(
            not self._has_session_attempt(session_id),
            ValueError("cannot terminate a Session with an in-flight Turn"),
        )
        terminal = self._view(session)
        if succeeded:
            self._state.sessions_completed += 1
        else:
            self._state.sessions_failed += 1
        del self._active[session_id]
        self._replacement_sources.append(session_id)
        self._ready = deque(
            candidate for candidate in self._ready if candidate.session_id != session_id
        )
        self._thinking = [item for item in self._thinking if item[2].session_id != session_id]
        heapq.heapify(self._thinking)
        live_candidates = {item[2].candidate_id for item in self._thinking} | {
            candidate.candidate_id for candidate in self._ready
        }
        self._reselection_ready.intersection_update(live_candidates)
        self._preferred_ready.intersection_update(live_candidates)
        if (
            self._permit_turn_candidate is not None
            and self._permit_turn_candidate.session_id == session_id
        ):
            self._permit_turn_candidate = None
        return terminal

    def take_replacement_source(self) -> str | None:
        return self._replacement_sources.popleft() if self._replacement_sources else None

    idle_session_terminals = property(
        lambda self: tuple(
            SessionTerminal(session.session_id, session.turns_completed)
            for session in self._active.values()
            if not self._has_session_attempt(session.session_id)
        )
    )

    session_terminals = property(
        lambda self: tuple(
            SessionTerminal(session.session_id, session.turns_completed)
            for session in self._active.values()
        )
    )

    def clear_pending_sessions(self) -> None:
        self._buffered.clear()
        self._pending_bytes = 0
        self._ready.clear()
        self._thinking.clear()
        self._reselection_ready.clear()
        self._preferred_ready.clear()
        self._replacement_sources.clear()
        self._permit_turn_candidate = None

    async def cleanup(self) -> RuntimeCleanup:
        attempts = await self.settle_attempts()
        sessions = self.session_terminals
        self._active.clear()
        self.clear_pending_sessions()
        self.clear_transient_references()
        return RuntimeCleanup((), sessions, attempts, self.final_snapshot())

    view = property(
        lambda self: SessionStateView(
            self._buffered[0].candidate
            if self._buffered and len(self._active) < self._limits.max_active_sessions
            else None,
            tuple(self._ready),
            len(self._attempts),
            len(self._active),
            len(self._buffered),
            len(self._thinking),
        )
    )

    is_idle = property(
        lambda self: (
            not any((self._active, self._buffered, self._ready, self._thinking, self._attempts))
        )
    )

    has_capacity_decision = property(
        lambda self: bool(
            (self._buffered and len(self._active) < self._limits.max_active_sessions)
            or (self._ready and len(self._attempts) < self._limits.max_in_flight)
        )
    )

    def candidate_arrival_due(self, now_ns: int) -> bool:
        scheduled = self._scheduled_candidate_arrival
        return bool(scheduled and self._buffered) and (
            len(self._active) < self._limits.max_active_sessions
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

    def consume_candidate_arrival(self) -> int:
        scheduled = self._scheduled_candidate_arrival
        require(
            scheduled is not None,
            RuntimeError("Session candidate arrival is not scheduled"),
        )
        self._scheduled_candidate_arrival = None
        return scheduled.due_offset_ns

    def next_progress_due_ns(self) -> int | None:
        due_ns = self.boundary_ns
        if self._next_permit_offset_ns is not None:
            permit_ns = self.origin_ns + self._next_permit_offset_ns
            due_ns = permit_ns if due_ns is None else min(due_ns, permit_ns)
        if self._thinking:
            timer_ns = self._thinking[0][0]
            due_ns = timer_ns if due_ns is None else min(due_ns, timer_ns)
        scheduled = self._scheduled_candidate_arrival
        if (
            scheduled is not None
            and self._buffered
            and len(self._active) < self._limits.max_active_sessions
            and self._buffered[0].candidate.generation == scheduled.candidate_generation
        ):
            candidate_ns = self.origin_ns + scheduled.due_offset_ns
            due_ns = candidate_ns if due_ns is None else min(due_ns, candidate_ns)
        return due_ns

    progress = property(
        lambda self: RuntimeProgress(
            bool(self._attempts),
            bool(self._thinking),
            bool(self._active or self._buffered or self._ready),
            "Session Trial made no scheduling progress",
        )
    )

    def permit_due(self, now_ns: int) -> bool:
        return self._active_permit_offset_ns is not None or (
            self._next_permit_offset_ns is not None
            and now_ns >= self.origin_ns + self._next_permit_offset_ns
        )

    def begin_permit(self) -> tuple[int, bool]:
        created = self._active_permit_offset_ns is None
        if created:
            self._active_permit_offset_ns = self.take_permit()
        require(
            self._active_permit_offset_ns is not None,
            RuntimeError("Session permit is not scheduled"),
        )
        return self._active_permit_offset_ns, created

    def finish_permit(self) -> int | None:
        due_offset_ns = self._active_permit_offset_ns
        self._active_permit_offset_ns = self._permit_turn_candidate = None
        return due_offset_ns

    def retain_permit_turn(self, candidate: CandidateRef | None) -> bool:
        self._permit_turn_candidate = candidate
        return candidate is not None

    permit_candidates = property(
        lambda self: (
            (None, (self._permit_turn_candidate,))
            if self._permit_turn_candidate is not None
            else (self.view.candidate, tuple(self._ready))
        )
    )

    def clear_transient_references(self) -> None:
        super().clear_transient_references()
        self.finish_permit()
        self._scheduled_candidate_arrival = None

    def observe_references(self) -> None:
        _attempt_tasks, timer_references, session_references = self._reference_counts()
        self._state.max_timer_references = max(self._state.max_timer_references, timer_references)
        self._state.max_session_references = max(
            self._state.max_session_references, session_references
        )

    def final_snapshot(self) -> TrialExecutionSummary:
        self.observe_references()
        attempt_tasks, timer_references, session_references = self._reference_counts()
        return final_summary(
            self._state,
            attempts=self._dispatch_sequence,
            remaining_attempt_tasks=attempt_tasks,
            remaining_timer_references=timer_references,
            remaining_session_references=session_references,
            session_supply_exhausted=self._supply_exhausted,
            session_capacity_shortfall=self.capacity_shortfall,
        )

    def _reference_counts(self) -> tuple[int, int, int]:
        return (
            len(self._attempts),
            len(self._thinking)
            + (self._next_permit_offset_ns is not None)
            + (self._active_permit_offset_ns is not None)
            + (self._scheduled_candidate_arrival is not None),
            sum(
                map(
                    len,
                    (
                        self._active,
                        self._buffered,
                        self._ready,
                        self._thinking,
                        self._attempts,
                    ),
                )
            )
            + (self._permit_turn_candidate is not None),
        )

    def _new_turn_candidate(self, session: _ActiveSession) -> CandidateRef:
        require(session.current_turn is not None, ValueError("Session has no current Turn"))
        candidate = CandidateRef(
            session.current_turn.turn_id,
            generation=self._candidate_sequence,
            kind=CandidateKind.TURN,
            session_id=session.session_id,
            session_order=session.scheduling_order,
        )
        self._candidate_sequence += 1
        return candidate

    def _has_session_attempt(self, session_id: str) -> bool:
        return any(
            attempt.candidate.session_id == session_id for attempt in self._attempts.values()
        )

    def _require_session(self, session_id: str | None) -> _ActiveSession:
        require(
            session_id is not None and session_id in self._active,
            ValueError("Session is not active"),
        )
        return self._active[session_id]

    _view = staticmethod(
        lambda session: SessionTurnState(
            session.session_id,
            session.unit_id,
            session.turn_offset,
            session.current_turn,
            session.context_state,
            session.current_input,
            session.current_request_id,
            session.turns_completed,
            session.turn_failures,
            session.attempt_ordinal,
            session.logical_request_ordinal,
            session.next_ordinal,
            session.end_ordinal,
        )
    )
