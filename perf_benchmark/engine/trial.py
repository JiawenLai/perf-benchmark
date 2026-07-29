from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import random
from dataclasses import InitVar, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Protocol, TypeAlias

from perf_benchmark.core.models import ConversationTraceRef, ReadyDispatch, SessionErrorAction
from perf_benchmark.core.plugins import PluginBinding
from perf_benchmark.engine.admission import (
    AdmitRequestDecision,
    DeferRequestDecision,
    RejectRequestDecision,
    RequestAdmissionSnapshot,
)
from perf_benchmark.engine.session import (
    AdmitSessionDecision,
    DeferSessionDecision,
    DispatchReadySessionDecision,
    SessionSchedulerSnapshot,
)


SCHEDULING_CONTRACT_VERSION = "2"


class CandidateKind(str, Enum):
    INDEPENDENT = "independent"
    SESSION = "session"
    TURN = "turn"


class SnapshotCause(str, Enum):
    ATTEMPT_COMPLETION = "attempt-completion"
    INDEPENDENT_ADMISSION = "independent-admission"
    SESSION_SELECTION = "session-selection"
    SESSION_PERMIT = "session-permit"


class ArrivalMode(str, Enum):
    CAPACITY = "capacity"
    PERMIT = "permit"
    CANDIDATE_DUE = "candidate-due"


class SchedulingReason(str, Enum):
    ADMISSION_DEFERRED = "admission-deferred"
    ADMISSION_REJECTED = "admission-rejected"
    SESSION_ERROR_POLICY = "session-error-policy"
    COMPLETED = "completed"
    COMPLETED_AFTER_SKIPPED_TURN = "completed-after-skipped-turn"


class _ReasonedCommand:
    reason: SchedulingReason

    def __post_init__(self) -> None:
        if not isinstance(self.reason, SchedulingReason):
            raise TypeError("command reason must be a SchedulingReason")


def _require_sync_method(component: object, method_name: str, label: str) -> None:
    method = getattr(component, method_name, None)
    async_callable = callable(method) and inspect.iscoroutinefunction(
        getattr(method, "__call__", None)
    )
    if not callable(method) or inspect.iscoroutinefunction(method) or async_callable:
        raise TypeError(f"{label} must implement {method_name} synchronously")


@dataclass(frozen=True, slots=True)
class CandidateRef:
    candidate_id: str
    generation: int
    kind: CandidateKind = CandidateKind.INDEPENDENT
    session_id: str | None = None
    session_order: int | None = None
    historical_ns: int | None = None

    def __post_init__(self) -> None:
        if not self.candidate_id or self.generation < 0:
            raise ValueError("candidate identity must be non-empty with non-negative generation")
        if self.session_order is not None and self.session_order < 0:
            raise ValueError("Session order must not be negative")


@dataclass(frozen=True, slots=True)
class AttemptCompletionRef:
    attempt_id: str
    generation: int
    candidate: CandidateRef
    succeeded: bool
    turn_failures: int = 0
    has_next_turn: bool = False

    def __post_init__(self) -> None:
        if not self.attempt_id or min(self.generation, self.turn_failures) < 0:
            raise ValueError("completion identity and counters are invalid")


@dataclass(frozen=True, slots=True)
class SchedulingSnapshot:
    cause: SnapshotCause
    now_ns: int
    in_flight: int
    active_sessions: int
    candidate: CandidateRef | None = None
    ready: tuple[CandidateRef, ...] = ()
    completion: AttemptCompletionRef | None = None

    def __post_init__(self) -> None:
        if min(self.now_ns, self.in_flight, self.active_sessions) < 0:
            raise ValueError("snapshot counters must not be negative")
        object.__setattr__(self, "ready", tuple(self.ready))


@dataclass(frozen=True, slots=True)
class ActivateSession:
    candidate: CandidateRef


@dataclass(frozen=True, slots=True)
class AdmitRequest:
    candidate: CandidateRef


@dataclass(frozen=True, slots=True)
class DeferRequest(_ReasonedCommand):
    candidate: CandidateRef
    due_ns: int
    reason: SchedulingReason

    def __post_init__(self) -> None:
        _ReasonedCommand.__post_init__(self)
        if self.due_ns < 0:
            raise ValueError("defer due_ns must not be negative")


@dataclass(frozen=True, slots=True)
class RejectRequest(_ReasonedCommand):
    candidate: CandidateRef
    reason: SchedulingReason


@dataclass(frozen=True, slots=True)
class DispatchTurn:
    candidate: CandidateRef


@dataclass(frozen=True, slots=True)
class CompleteRequest:
    completion: AttemptCompletionRef


@dataclass(frozen=True, slots=True)
class RetryTurn:
    completion: AttemptCompletionRef


@dataclass(frozen=True, slots=True)
class AdvanceSession:
    completion: AttemptCompletionRef


@dataclass(frozen=True, slots=True)
class EndSession(_ReasonedCommand):
    completion: AttemptCompletionRef
    reason: SchedulingReason


@dataclass(frozen=True, slots=True)
class AbortTrial(_ReasonedCommand):
    completion: AttemptCompletionRef
    reason: SchedulingReason


SchedulingCommand: TypeAlias = (
    ActivateSession
    | AdmitRequest
    | DeferRequest
    | RejectRequest
    | DispatchTurn
    | CompleteRequest
    | RetryTurn
    | AdvanceSession
    | EndSession
    | AbortTrial
)


@dataclass(frozen=True, slots=True)
class TrialLimits:
    max_in_flight: int
    max_active_sessions: int
    max_buffered_units: int
    max_buffered_bytes: int
    max_context_bytes: int

    def __post_init__(self) -> None:
        if min(self.max_in_flight, self.max_buffered_units, self.max_buffered_bytes) <= 0:
            raise ValueError("in-flight and input limits must be positive")
        if min(self.max_active_sessions, self.max_context_bytes) < 0:
            raise ValueError("session limits must not be negative")


class WorkloadFeedContract(Protocol):
    async def fetch_units_async(self, max_units: int, max_bytes: int): ...

    def exhausted(self) -> bool: ...


@dataclass(frozen=True, slots=True)
class BoundedCursorAdapter:
    _cursor: object = field(repr=False, compare=False)
    max_units: int = 256
    max_bytes: int = 64 * 1024 * 1024

    def __post_init__(self) -> None:
        if min(self.max_units, self.max_bytes) <= 0:
            raise ValueError("cursor bounds must be positive")

    def _limits(
        self, requested_units: int | None, requested_bytes: int | None
    ) -> tuple[int, int]:
        units = self.max_units if requested_units is None else min(requested_units, self.max_units)
        size = self.max_bytes if requested_bytes is None else min(requested_bytes, self.max_bytes)
        if min(units, size) <= 0:
            raise ValueError("requested cursor limits must be positive")
        return units, size

    def fetch_units(
        self, requested_units: int | None = None, requested_bytes: int | None = None
    ):
        units, size = self._limits(requested_units, requested_bytes)
        return self._cursor.fetch_units(units, size)

    async def fetch_units_async(
        self, requested_units: int | None = None, requested_bytes: int | None = None
    ):
        units, size = self._limits(requested_units, requested_bytes)
        method = getattr(self._cursor, "fetch_units_async", None)
        if method is not None:
            return await method(units, size)
        return await asyncio.to_thread(self._cursor.fetch_units, units, size)

    def fetch_turn(self, unit_id: str, ordinal: int):
        return self._cursor.fetch_turn(unit_id, ordinal)

    async def fetch_turn_async(self, unit_id: str, ordinal: int):
        method = getattr(self._cursor, "fetch_turn_async", None)
        if method is not None:
            return await method(unit_id, ordinal)
        return await asyncio.to_thread(self._cursor.fetch_turn, unit_id, ordinal)

    def exhausted(self) -> bool:
        return self._cursor.exhausted()


@dataclass(frozen=True, slots=True)
class TrialInput:
    run_id: str
    trial_id: str
    cursor: BoundedCursorAdapter | WorkloadFeedContract
    policy: ResolvedSchedulingPolicy
    duration_ns: int | None
    drain_timeout_ns: int
    limits: TrialLimits

    def __post_init__(self) -> None:
        if not self.run_id or not self.trial_id:
            raise ValueError("Trial identities must not be empty")
        if self.duration_ns is not None and self.duration_ns <= 0:
            raise ValueError("duration_ns must be positive")
        if self.drain_timeout_ns <= 0:
            raise ValueError("drain_timeout_ns must be positive")


@dataclass(frozen=True, slots=True)
class NotApplicablePolicy:
    category: str


@dataclass(frozen=True, slots=True)
class CapacityArrival:
    limit: int
    duration_ns: int | None = None

    def __post_init__(self) -> None:
        if self.limit <= 0:
            raise ValueError("capacity arrival limit must be positive")
        if self.duration_ns is not None and self.duration_ns <= 0:
            raise ValueError("capacity arrival duration must be positive")


@dataclass(slots=True)
class HistoricalArrival:
    time_scale: float
    _first_historical_ns: int | None = field(default=None, init=False, repr=False)
    _previous_historical_ns: int | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.time_scale <= 0:
            raise ValueError("historical arrival time_scale must be positive")

    def next_due_ns(self, candidate: CandidateRef) -> int:
        historical_ns = candidate.historical_ns
        if historical_ns is None:
            raise ValueError(
                f"historical arrival candidate has no timestamp: {candidate.candidate_id!r}"
            )
        if self._first_historical_ns is None:
            self._first_historical_ns = historical_ns
        if (
            self._previous_historical_ns is not None
            and historical_ns < self._previous_historical_ns
        ):
            raise ValueError("historical arrival candidates are not time ordered")
        self._previous_historical_ns = historical_ns
        return int((historical_ns - self._first_historical_ns) / self.time_scale)


class ArrivalSequencePolicy(Protocol):
    def next_due_ns(self) -> int: ...


class IndependentAdmissionPolicy(Protocol):
    def decide(self, snapshot: RequestAdmissionSnapshot) -> object: ...


class SessionAdmissionPolicy(Protocol):
    def choose(self, snapshot: SessionSchedulerSnapshot) -> object: ...

    def next_session_due_ns(self, pending: ConversationTraceRef) -> int: ...


class ReadyCandidatePolicy(Protocol):
    def choose(self, ready: tuple[CandidateRef, ...]) -> CandidateRef: ...


class ThinkTimePolicy(Protocol):
    def delay_ns(self, current: object, next_turn: object, result: object) -> int: ...


class ErrorPolicy(Protocol):
    def on_error(self, turn_failures: int) -> SessionErrorAction: ...


class ContextPolicy(Protocol):
    def build(self, state: object, turn: object) -> object: ...

    def on_result(self, state: object, turn: object, result: object) -> None: ...


class FirstTurnState(Protocol):
    def load(self, unit_id: str) -> str: ...


ArrivalPolicy: TypeAlias = ArrivalSequencePolicy | CapacityArrival | HistoricalArrival
AdmissionPolicy: TypeAlias = (
    IndependentAdmissionPolicy | SessionAdmissionPolicy | NotApplicablePolicy
)
ReadyPolicy: TypeAlias = ReadyCandidatePolicy | NotApplicablePolicy
ResolvedThinkTimePolicy: TypeAlias = ThinkTimePolicy | NotApplicablePolicy
ResolvedErrorPolicy: TypeAlias = ErrorPolicy | NotApplicablePolicy
ResolvedContextPolicy: TypeAlias = ContextPolicy | NotApplicablePolicy


@dataclass(frozen=True, slots=True)
class SessionExecutionOptions:
    skip_first_turn: bool = False
    max_request_turns: int | None = None
    has_warmed_first_turn: bool = False

    def __post_init__(self) -> None:
        if self.max_request_turns is not None and self.max_request_turns <= 0:
            raise ValueError("max_request_turns must be positive")


@dataclass(frozen=True, slots=True)
class _ArrivalAdapter:
    _policy: ArrivalPolicy = field(repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self._policy, CapacityArrival):
            _require_sync_method(self._policy, "next_due_ns", "arrival policy")

    def next_due_ns(self, candidate: CandidateRef | None = None) -> int:
        if isinstance(self._policy, CapacityArrival):
            return 0
        if isinstance(self._policy, HistoricalArrival):
            if candidate is None:
                raise ValueError("historical arrival requires a candidate")
            return self._policy.next_due_ns(candidate)
        return self._policy.next_due_ns()

@dataclass(frozen=True, slots=True)
class _ContextAdapter:
    _policy: ResolvedContextPolicy = field(repr=False)
    _first_turn_state: FirstTurnState | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if isinstance(self._policy, NotApplicablePolicy):
            if self._first_turn_state is not None:
                raise TypeError("first-turn state requires a Session context policy")
            return
        for method in ("build", "on_result"):
            _require_sync_method(self._policy, method, "context policy")
        if self._first_turn_state is not None:
            _require_sync_method(self._policy, "seed", "first-turn context policy")
            _require_sync_method(self._first_turn_state, "load", "first-turn state")

    def build(self, state: object, turn: object):
        return self._policy.build(state, turn)

    def on_result(self, state: object, turn: object, result: object) -> None:
        self._policy.on_result(state, turn, result)

    def seed(self, state: object, turn: object, unit_id: str) -> None:
        self._policy.seed(state, turn, self.load_warmed_output(unit_id))

    def load_warmed_output(self, unit_id: str) -> str:
        if self._first_turn_state is None:
            raise RuntimeError("no first-turn state is bound")
        output = self._first_turn_state.load(unit_id)
        if not isinstance(output, str):
            raise TypeError("first-turn state output must be text")
        return output


@dataclass(slots=True)
class ReadySelectionPolicy:
    mode: ReadyDispatch
    seed: int = 0
    _rng: random.Random = field(init=False, repr=False)
    _round_robin_after: int | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        self.mode = ReadyDispatch(self.mode)
        self._rng = random.Random(self.seed)

    def choose(self, ready: tuple[CandidateRef, ...]) -> CandidateRef:
        if not ready:
            raise ValueError("ready selection requires candidates")
        if self.mode is ReadyDispatch.FIFO:
            return ready[0]
        if self.mode is ReadyDispatch.RANDOM:
            return self._rng.choice(ready)
        if any(candidate.session_order is None for candidate in ready):
            raise ValueError("round-robin selection requires stable Session order")
        ordered = sorted(ready, key=lambda candidate: candidate.session_order)
        selected = next(
            (
                candidate
                for candidate in ordered
                if self._round_robin_after is None
                or candidate.session_order > self._round_robin_after
            ),
            ordered[0],
        )
        self._round_robin_after = selected.session_order
        return selected


@dataclass(frozen=True, slots=True)
class ResolvedSchedulingPolicy:
    bindings: InitVar[tuple[PluginBinding, ...]]
    arrival: InitVar[ArrivalPolicy]
    admission: AdmissionPolicy
    ready_selection: ReadyPolicy
    think_time: ResolvedThinkTimePolicy
    context: InitVar[ResolvedContextPolicy]
    error: ResolvedErrorPolicy
    max_active_sessions: int = 0
    session_options: SessionExecutionOptions | None = None
    first_turn_state: InitVar[FirstTurnState | None] = None
    policy_hash: str = field(init=False)
    arrival_mode: ArrivalMode = field(init=False)
    _arrival_adapter: _ArrivalAdapter = field(init=False, repr=False)
    _context_adapter: _ContextAdapter = field(init=False, repr=False)
    _identity_json: str = field(init=False, repr=False)

    def __post_init__(
        self,
        bindings: tuple[PluginBinding, ...],
        arrival: ArrivalPolicy,
        context: ResolvedContextPolicy,
        first_turn_state: FirstTurnState | None,
    ) -> None:
        bindings = tuple(sorted(bindings, key=lambda item: item.order))
        if not bindings:
            raise ValueError("resolved scheduling policy requires bindings")
        if len({item.order for item in bindings}) != len(bindings):
            raise ValueError("resolved scheduling policy binding order must be unique")
        if self.max_active_sessions < 0:
            raise ValueError("max_active_sessions must not be negative")
        is_session = self.max_active_sessions > 0
        if is_session != (self.session_options is not None):
            raise ValueError("Session options must match the active Session limit")
        if self.session_options is not None and (
            self.session_options.has_warmed_first_turn != (first_turn_state is not None)
        ):
            raise ValueError("Session warm state must match the resolved options")
        self._validate_components(is_session)
        payload = [item.as_dict() for item in bindings]
        identity_json = json.dumps(
            payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        )
        digest = hashlib.sha256(identity_json.encode()).hexdigest()
        object.__setattr__(self, "_arrival_adapter", _ArrivalAdapter(arrival))
        object.__setattr__(self, "_context_adapter", _ContextAdapter(context, first_turn_state))
        object.__setattr__(self, "policy_hash", digest)
        object.__setattr__(self, "_identity_json", identity_json)
        arrival_mode = (
            ArrivalMode.CAPACITY
            if isinstance(arrival, CapacityArrival)
            else (
                ArrivalMode.CANDIDATE_DUE
                if isinstance(arrival, HistoricalArrival)
                else ArrivalMode.PERMIT
            )
        )
        object.__setattr__(self, "arrival_mode", arrival_mode)

    def manifest(self) -> dict[str, object]:
        return {
            "scheduling_contract_version": SCHEDULING_CONTRACT_VERSION,
            "scheduling_policy_hash": self.policy_hash,
            "bindings": json.loads(self._identity_json),
        }

    def _validate_components(self, is_session: bool) -> None:
        if is_session:
            if not isinstance(self.admission, NotApplicablePolicy):
                _require_sync_method(self.admission, "choose", "admission policy")
                _require_sync_method(
                    self.admission,
                    "next_session_due_ns",
                    "Session admission policy",
                )
            _require_sync_method(self.ready_selection, "choose", "ready-selection policy")
            _require_sync_method(self.think_time, "delay_ns", "think-time policy")
            _require_sync_method(self.error, "on_error", "error policy")
        else:
            _require_sync_method(self.admission, "decide", "admission policy")

    def next_arrival_ns(self, candidate: CandidateRef | None = None) -> int:
        return self._arrival_adapter.next_due_ns(candidate)

    def build_session_input(self, state: object, turn: object):
        return self._context_adapter.build(state, turn)

    def absorb_session_result(self, state: object, turn: object, result: object) -> None:
        self._context_adapter.on_result(state, turn, result)

    def seed_session_context(self, state: object, turn: object, unit_id: str) -> None:
        self._context_adapter.seed(state, turn, unit_id)

    def session_think_time_ns(
        self, current: object, next_turn: object, result: object
    ) -> int:
        return self.think_time.delay_ns(current, next_turn, result)

    def session_candidate_due_ns(self, candidate: CandidateRef) -> int:
        if candidate.kind is not CandidateKind.SESSION:
            raise ValueError("Session due time requires a Session candidate")
        if isinstance(self.admission, NotApplicablePolicy):
            return 0
        due_ns = self.admission.next_session_due_ns(self._pending_session(candidate))
        if due_ns < 0:
            raise ValueError("Session arrival due offset must not be negative")
        return due_ns

    def decide(self, snapshot: SchedulingSnapshot) -> SchedulingCommand:
        if snapshot.cause is SnapshotCause.ATTEMPT_COMPLETION:
            return self._decide_completion(snapshot)
        candidate = snapshot.candidate
        if snapshot.cause is SnapshotCause.INDEPENDENT_ADMISSION:
            if candidate is None:
                raise ValueError("independent admission requires a candidate")
            if candidate.kind is not CandidateKind.INDEPENDENT:
                raise ValueError("independent admission requires an independent candidate")
            decision = self.admission.decide(
                RequestAdmissionSnapshot(
                    snapshot.now_ns,
                    candidate.candidate_id,
                    candidate.candidate_id,
                    snapshot.in_flight,
                )
            )
            if isinstance(decision, AdmitRequestDecision):
                return AdmitRequest(candidate)
            if isinstance(decision, DeferRequestDecision):
                return DeferRequest(
                    candidate, decision.due_ns, SchedulingReason.ADMISSION_DEFERRED
                )
            if isinstance(decision, RejectRequestDecision):
                return RejectRequest(candidate, SchedulingReason.ADMISSION_REJECTED)
            raise TypeError(f"unsupported admission decision: {type(decision).__name__}")
        decision = self._session_decision(snapshot, candidate)
        if isinstance(decision, DispatchReadySessionDecision):
            return DispatchTurn(self.ready_selection.choose(snapshot.ready))
        if isinstance(decision, AdmitSessionDecision):
            if candidate is None:
                raise ValueError("Session activation requires a candidate")
            return ActivateSession(candidate)
        if isinstance(decision, DeferSessionDecision):
            raise ValueError("no eligible Session command")
        raise TypeError(f"unsupported Session decision: {type(decision).__name__}")

    def _session_decision(self, snapshot, candidate):
        if candidate is not None and candidate.kind is not CandidateKind.SESSION:
            raise ValueError("session selection requires a Session candidate")
        if isinstance(self.admission, NotApplicablePolicy):
            if candidate is not None and snapshot.active_sessions < self.max_active_sessions:
                return AdmitSessionDecision(candidate.candidate_id)
            if snapshot.ready:
                return DispatchReadySessionDecision()
            return DeferSessionDecision("no-ready-or-capacity")
        pending = None if candidate is None else self._pending_session(candidate)
        return self.admission.choose(
            SessionSchedulerSnapshot(
                snapshot.now_ns,
                len(snapshot.ready),
                snapshot.active_sessions,
                self.max_active_sessions,
                pending,
            )
        )

    @staticmethod
    def _pending_session(candidate: CandidateRef) -> ConversationTraceRef:
        started = (
            None
            if candidate.historical_ns is None
            else datetime.fromtimestamp(candidate.historical_ns / 1e9, tz=timezone.utc)
        )
        return ConversationTraceRef(
            candidate.candidate_id,
            candidate.candidate_id,
            None,
            1,
            started,
        )

    def _decide_completion(self, snapshot: SchedulingSnapshot) -> SchedulingCommand:
        completion = snapshot.completion
        if completion is None:
            raise ValueError("completion decision requires a completion reference")
        if completion.succeeded:
            if completion.candidate.kind is CandidateKind.TURN:
                if completion.has_next_turn:
                    return AdvanceSession(completion)
                return EndSession(completion, SchedulingReason.COMPLETED)
            return CompleteRequest(completion)
        if completion.candidate.kind is not CandidateKind.TURN:
            return CompleteRequest(completion)
        action = self.error.on_error(completion.turn_failures)
        if action is SessionErrorAction.RETRY_TURN:
            return RetryTurn(completion)
        if action is SessionErrorAction.SKIP_TURN:
            if completion.has_next_turn:
                return AdvanceSession(completion)
            return EndSession(completion, SchedulingReason.COMPLETED_AFTER_SKIPPED_TURN)
        if action is SessionErrorAction.ABORT_TRIAL:
            return AbortTrial(completion, SchedulingReason.SESSION_ERROR_POLICY)
        return EndSession(completion, SchedulingReason.SESSION_ERROR_POLICY)
