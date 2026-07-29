import asyncio
import heapq
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Iterable, NamedTuple

from perf_benchmark.core.memory import format_mb
from perf_benchmark.core.models import ChatInput, ConversationTraceRef, Turn
from perf_benchmark.core.runtime import RequestResult
from perf_benchmark.engine.runtime_types import (
    RuntimeAttempt,
    RuntimeBoundsError,
    TrialRuntimeState,
    TrialSummary,
    final_summary,
)
from perf_benchmark.engine.session import ContextState
from perf_benchmark.engine.trial import CandidateKind, CandidateRef, TrialLimits


@dataclass(frozen=True, slots=True)
class SessionTurnState:
    session_id: str
    unit_id: str
    turn: Turn | None
    context_state: ContextState = field(repr=False, compare=False)
    request_input: ChatInput | None = field(default=None, repr=False, compare=False)
    request_id: str | None = None
    turns_completed: int = 0
    turn_failures: int = 0
    next_ordinal: int = 0
    end_ordinal: int = 0


class SessionStateView(NamedTuple):
    candidate: CandidateRef | None
    ready: tuple[CandidateRef, ...]
    in_flight: int
    active: int
    buffered: int
    thinking: int


_BufferedSession = NamedTuple(
    "_BufferedSession", [("candidate", CandidateRef), ("unit", ConversationTraceRef)]
)


@dataclass(slots=True)
class _ActiveSession:
    ref: ConversationTraceRef
    session_id: str
    end_ordinal: int
    scheduling_order: int
    next_ordinal: int
    context_state: ContextState
    turns_completed: int = 0
    turn_failures: int = 0
    current_turn: Turn | None = None
    current_input: ChatInput | None = None
    current_request_id: str | None = None


class SessionTrialState(TrialRuntimeState):
    """Private Session state variant behind the LoadEngine Trial seam."""

    __slots__ = (
        "_active",
        "_buffered",
        "_active_permit_offset_ns",
        "_permit_turn_candidate",
        "_ready",
        "_thinking",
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
        self._active_permit_offset_ns: int | None = None
        self._permit_turn_candidate: CandidateRef | None = None

    def buffer_capacity(self) -> tuple[int, int]:
        return (
            self._limits.max_buffered_units - len(self._buffered),
            self._limits.max_buffered_bytes - self._pending_bytes,
        )

    def buffer(
        self,
        units: Iterable[ConversationTraceRef],
        *,
        historical_ns: Callable[[ConversationTraceRef], int | None] | None = None,
    ) -> None:
        for unit in units:
            if not isinstance(unit, ConversationTraceRef):
                raise TypeError("fixed-active-Session Trial requires conversation traces")
            if unit.serialized_bytes is None:
                raise RuntimeBoundsError("Session serialized size is required")
            if unit.serialized_bytes > self._limits.max_buffered_bytes:
                raise MemoryError(
                    "prepared Session unit exceeds the input bound: "
                    f"unit_id={unit.unit_id!r}, observed_mb={format_mb(unit.serialized_bytes)}, "
                    f"configured_mb={format_mb(self._limits.max_buffered_bytes)}"
                )
            if len(self._buffered) >= self._limits.max_buffered_units:
                raise RuntimeBoundsError("Session count exceeds the runtime bound")
            if self._pending_bytes + unit.serialized_bytes > self._limits.max_buffered_bytes:
                raise RuntimeBoundsError("Session bytes exceed the runtime bound")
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

    def activate(
        self,
        session_id: str,
        *,
        skip_first_turn: bool,
        max_request_turns: int | None,
        has_warmed_first_turn: bool = False,
    ) -> SessionTurnState:
        if len(self._active) >= self._limits.max_active_sessions:
            raise RuntimeBoundsError("active Session count exceeds the runtime bound")
        pending = self._buffered.popleft()
        self._pending_bytes -= pending.unit.serialized_bytes
        start_ordinal = min(
            pending.unit.turn_count,
            int(skip_first_turn or has_warmed_first_turn),
        )
        end_ordinal = pending.unit.turn_count
        if max_request_turns is not None:
            end_ordinal = min(end_ordinal, start_ordinal + max_request_turns)
        context = ContextState(session_id=session_id, unit_id=pending.unit.unit_id)
        self._active[session_id] = _ActiveSession(
            pending.unit,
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
        if self._has_session_attempt(session_id):
            raise ValueError("Session already has an in-flight Turn")
        if (
            session.current_turn is not None
            or session.current_request_id is not None
            or turn.ordinal != session.next_ordinal
        ):
            raise ValueError("Session ordered Turn transition is invalid or already pending")
        session.current_turn = turn
        candidate = self._new_turn_candidate(session)
        self._ready.append(candidate)
        return candidate

    def begin_turn(self, candidate: CandidateRef) -> SessionTurnState:
        if candidate not in self._ready:
            raise ValueError("Session Turn is not ready")
        session = self._require_session(candidate.session_id)
        if self._has_session_attempt(session.session_id):
            raise ValueError("Session already has an in-flight Turn")
        if session.current_turn is None or session.current_turn.turn_id != candidate.candidate_id:
            raise ValueError("Session Turn candidate is stale")
        self._ready.remove(candidate)
        return self._view(session)

    def session_turn(self, session_id: str) -> SessionTurnState:
        return self._view(self._require_session(session_id))

    def prepare_request(
        self, session_id: str, request_input: ChatInput, *, request_id: str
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
        if len(self._attempts) >= self._limits.max_in_flight:
            raise RuntimeBoundsError("Session Attempt count exceeds the runtime bound")
        if self._has_session_attempt(session.session_id):
            raise ValueError("Session already has an in-flight Turn")
        attempt = RuntimeAttempt(task, self._dispatch_sequence, candidate)
        self._attempts[task] = attempt
        self._dispatch_sequence += 1
        if new_request:
            self._state.admitted += 1
        self._state.max_in_flight = max(self._state.max_in_flight, len(self._attempts))
        return attempt

    def release_attempt(self, attempt: RuntimeAttempt) -> SessionTurnState:
        registered = self._attempts.pop(attempt.task)
        if registered != attempt:
            raise ValueError("Session Attempt reference is stale")
        return self._view(self._require_session(attempt.candidate.session_id))

    def record_turn_success(self, session_id: str) -> SessionTurnState:
        session = self._require_session(session_id)
        session.turns_completed += 1
        session.turn_failures = 0
        return self._view(session)

    def record_turn_retry(
        self, session_id: str
    ) -> tuple[SessionTurnState, CandidateRef]:
        session = self._require_session(session_id)
        session.turn_failures += 1
        return self._view(session), self._new_turn_candidate(session)

    def observe_context(self, session_id: str) -> None:
        session = self._require_session(session_id)
        context_bytes = session.context_state.bytes_used
        if context_bytes > self._limits.max_context_bytes:
            raise MemoryError(
                "Session context exceeds its frozen bound: "
                f"session_id={session.session_id!r}, unit_id={session.ref.unit_id!r}, "
                f"observed_mb={format_mb(context_bytes)}, "
                f"configured_mb={format_mb(self._limits.max_context_bytes)}"
            )
        self._state.max_context_bytes = max(self._state.max_context_bytes, context_bytes)

    def advance_turn(self, session_id: str, turn: Turn) -> CandidateRef:
        session = self._require_session(session_id)
        if self._has_session_attempt(session_id):
            raise ValueError("Session already has an in-flight Turn")
        next_ordinal = session.next_ordinal + 1
        if session.current_request_id is None or turn.ordinal != next_ordinal:
            raise ValueError("Session requires a completed ordered Turn transition")
        session.next_ordinal = next_ordinal
        session.current_turn = turn
        session.current_input = None
        session.current_request_id = None
        return self._new_turn_candidate(session)

    def schedule_turn(self, candidate: CandidateRef, *, due_ns: int | None) -> None:
        self._require_session(candidate.session_id)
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

    def terminate_session(self, session_id: str, *, succeeded: bool) -> SessionTurnState:
        session = self._require_session(session_id)
        if self._has_session_attempt(session_id):
            raise ValueError("cannot terminate a Session with an in-flight Turn")
        terminal = self._view(session)
        if succeeded:
            self._state.sessions_completed += 1
        else:
            self._state.sessions_failed += 1
        del self._active[session_id]
        self._ready = deque(
            candidate for candidate in self._ready if candidate.session_id != session_id
        )
        self._thinking = [
            item for item in self._thinking if item[2].session_id != session_id
        ]
        heapq.heapify(self._thinking)
        if (
            self._permit_turn_candidate is not None
            and self._permit_turn_candidate.session_id == session_id
        ):
            self._permit_turn_candidate = None
        return terminal

    def idle_session_terminals(self) -> tuple[SessionTurnState, ...]:
        in_flight = {
            attempt.candidate.session_id for attempt in self._attempts.values()
        }
        return tuple(
            self._view(session)
            for session in self._active.values()
            if session.session_id not in in_flight
        )

    def session_terminals(self) -> tuple[SessionTurnState, ...]:
        return tuple(
            self._view(session)
            for session in self._active.values()
        )

    def clear_pending_sessions(self) -> None:
        self._buffered.clear()
        self._pending_bytes = 0
        self._ready.clear()
        self._thinking.clear()
        self._permit_turn_candidate = None

    async def settle_attempts(self) -> tuple[RuntimeAttempt, ...]:
        attempts = tuple(sorted(self._attempts.values(), key=lambda item: item.dispatch_sequence))
        for attempt in attempts:
            if not attempt.task.done():
                attempt.task.cancel()
        await asyncio.gather(*(attempt.task for attempt in attempts), return_exceptions=True)
        return attempts

    async def cancel_attempts(self) -> None:
        await self.settle_attempts()
        self._attempts.clear()

    def view(self) -> SessionStateView:
        candidate = None
        if self._buffered and len(self._active) < self._limits.max_active_sessions:
            candidate = self._buffered[0].candidate
        return SessionStateView(
            candidate,
            tuple(self._ready),
            len(self._attempts),
            len(self._active),
            len(self._buffered),
            len(self._thinking),
        )

    def is_idle(self) -> bool:
        return not any(
            (self._active, self._buffered, self._ready, self._thinking, self._attempts)
        )

    def has_capacity_decision(self) -> bool:
        return bool(
            (self._buffered and len(self._active) < self._limits.max_active_sessions)
            or (self._ready and len(self._attempts) < self._limits.max_in_flight)
        )

    def next_progress_due_ns(self) -> int | None:
        due_ns = self.boundary_ns
        if self._next_permit_offset_ns is not None:
            permit_ns = self.origin_ns + self._next_permit_offset_ns
            due_ns = permit_ns if due_ns is None else min(due_ns, permit_ns)
        if self._thinking:
            timer_ns = self._thinking[0][0]
            due_ns = timer_ns if due_ns is None else min(due_ns, timer_ns)
        return due_ns

    def permit_due(self, now_ns: int) -> bool:
        return self._active_permit_offset_ns is not None or (
            self._next_permit_offset_ns is not None
            and now_ns >= self.origin_ns + self._next_permit_offset_ns
        )

    def begin_permit(self) -> tuple[int, bool]:
        created = self._active_permit_offset_ns is None
        if created:
            self._active_permit_offset_ns = self.take_permit()
        if self._active_permit_offset_ns is None:
            raise RuntimeError("Session permit is not scheduled")
        return self._active_permit_offset_ns, created

    def finish_permit(self) -> int | None:
        due_offset_ns = self._active_permit_offset_ns
        self._active_permit_offset_ns = self._permit_turn_candidate = None
        return due_offset_ns

    def retain_permit_turn(self, candidate: CandidateRef | None) -> bool:
        self._permit_turn_candidate = candidate
        return candidate is not None

    def permit_candidates(
        self,
    ) -> tuple[CandidateRef | None, tuple[CandidateRef, ...]]:
        if self._permit_turn_candidate is not None:
            return None, (self._permit_turn_candidate,)
        return self.view().candidate, tuple(self._ready)

    def clear_transient_references(self) -> None:
        super().clear_transient_references()
        self.finish_permit()

    def observe_references(self) -> None:
        _attempt_tasks, timer_references, session_references = self._reference_counts()
        self._state.max_timer_references = max(
            self._state.max_timer_references, timer_references
        )
        self._state.max_session_references = max(
            self._state.max_session_references, session_references
        )

    def final_snapshot(self) -> TrialSummary:
        self.observe_references()
        attempt_tasks, timer_references, session_references = self._reference_counts()
        return final_summary(
            self._state,
            attempts=self._dispatch_sequence,
            remaining_attempt_tasks=attempt_tasks,
            remaining_timer_references=timer_references,
            remaining_session_references=session_references,
        )

    def _reference_counts(self) -> tuple[int, int, int]:
        return (
            len(self._attempts),
            len(self._thinking)
            + (self._next_permit_offset_ns is not None)
            + (self._active_permit_offset_ns is not None),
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
        if session.current_turn is None:
            raise ValueError("Session has no current Turn")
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
            attempt.candidate.session_id == session_id
            for attempt in self._attempts.values()
        )

    def _require_session(self, session_id: str | None) -> _ActiveSession:
        if session_id is None or session_id not in self._active:
            raise ValueError("Session is not active")
        return self._active[session_id]

    @staticmethod
    def _view(session: _ActiveSession) -> SessionTurnState:
        return SessionTurnState(
            session.session_id,
            session.ref.unit_id,
            session.current_turn,
            session.context_state,
            session.current_input,
            session.current_request_id,
            session.turns_completed,
            session.turn_failures,
            session.next_ordinal,
            session.end_ordinal,
        )
