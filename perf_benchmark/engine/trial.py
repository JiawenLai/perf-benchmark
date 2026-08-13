from __future__ import annotations

import hashlib
import inspect
import json
from dataclasses import InitVar, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Protocol, TypeAlias

from perf_benchmark.core.models import (
    ExecutionSequence,
    ReadyDispatch,
    SessionErrorAction,
    WorkloadView,
)
from perf_benchmark.core.plugins import PluginBinding
from perf_benchmark.scheduling.randomness import SchedulingRandomness
from perf_benchmark.engine.admission import (
    AdmissionReason,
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
    SESSION_ERROR_POLICY = "session-error-policy"
    COMPLETED = "completed"
    COMPLETED_AFTER_SKIPPED_TURN = "completed-after-skipped-turn"


class _ReasonedCommand:
    reason: SchedulingReason

    def __post_init__(self) -> None:
        if not isinstance(self.reason, SchedulingReason):
            raise TypeError("command reason must be a SchedulingReason")


class _AdmissionReasonedCommand:
    reason: AdmissionReason

    def __post_init__(self) -> None:
        object.__setattr__(self, "reason", AdmissionReason(self.reason))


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
class DeferRequest(_AdmissionReasonedCommand):
    candidate: CandidateRef
    due_ns: int
    reason: AdmissionReason

    def __post_init__(self) -> None:
        _AdmissionReasonedCommand.__post_init__(self)
        if self.due_ns < 0:
            raise ValueError("defer due_ns must not be negative")


@dataclass(frozen=True, slots=True)
class RejectRequest(_AdmissionReasonedCommand):
    candidate: CandidateRef
    reason: AdmissionReason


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
    session_supply_count: int | None = None
    session_supply_cycle: bool = False

    def __post_init__(self) -> None:
        if min(self.max_in_flight, self.max_buffered_units, self.max_buffered_bytes) <= 0:
            raise ValueError("in-flight and input limits must be positive")
        if min(self.max_active_sessions, self.max_context_bytes) < 0:
            raise ValueError("session limits must not be negative")
        if self.session_supply_count is not None and self.session_supply_count < 0:
            raise ValueError("session supply count must not be negative")
        if self.session_supply_cycle and self.session_supply_count in {None, 0}:
            raise ValueError("cycling Session supply requires a non-empty frozen supply")
        if self.session_supply_cycle and self.max_active_sessions == 0:
            raise ValueError("cycling Session supply requires a Session Trial")


class WorkloadFeedContract(Protocol):
    plan: object

    async def fetch_units_async(self, max_units: int, max_bytes: int): ...

    async def fetch_turn_async(self, turn_offset: int, ordinal: int): ...

    def exhausted(self) -> bool: ...


@dataclass(frozen=True, slots=True)
class TrialInput:
    run_id: str
    trial_id: str
    feed: WorkloadFeedContract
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
    cycle: bool = False
    _first_historical_ns: int | None = field(default=None, init=False, repr=False)
    _previous_historical_ns: int | None = field(default=None, init=False, repr=False)
    _cycle_offset_ns: int = field(default=0, init=False, repr=False)
    _cycle_gap_ns: int = field(default=0, init=False, repr=False)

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
        elif self._previous_historical_ns is not None and self._cycle_gap_ns == 0:
            self._cycle_gap_ns = max(historical_ns - self._previous_historical_ns, 0)
        if self._previous_historical_ns is not None and historical_ns < self._previous_historical_ns:
            if not self.cycle:
                raise ValueError("historical arrival candidates are not time ordered")
            self._cycle_offset_ns += (
                self._previous_historical_ns - historical_ns + self._cycle_gap_ns
            )
        effective_historical_ns = historical_ns + self._cycle_offset_ns
        self._previous_historical_ns = historical_ns
        return int((effective_historical_ns - self._first_historical_ns) / self.time_scale)


class ArrivalSequencePolicy(Protocol):
    def next_due_ns(self) -> int: ...


class IndependentAdmissionPolicy(Protocol):
    def decide(self, snapshot: RequestAdmissionSnapshot) -> object: ...


class SessionAdmissionPolicy(Protocol):
    def choose(self, snapshot: SessionSchedulerSnapshot) -> object: ...

    def next_session_due_ns(self, pending: ExecutionSequence) -> int: ...


class ReadyCandidatePolicy(Protocol):
    def choose(self, ready: tuple[CandidateRef, ...]) -> CandidateRef: ...

    def offer_continuity(self, candidate: CandidateRef) -> None: ...

    def commit(self, candidate: CandidateRef) -> None: ...


class ThinkTimePolicy(Protocol):
    def delay_ns(self, current: object, next_turn: object, result: object) -> int: ...


class ErrorPolicy(Protocol):
    def on_error(self, turn_failures: int) -> SessionErrorAction: ...


class ContextPolicy(Protocol):
    def build(self, state: object, turn: object) -> object: ...

    def on_result(self, state: object, turn: object, result: object) -> None: ...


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

    def __post_init__(self) -> None:
        if isinstance(self._policy, NotApplicablePolicy):
            return
        for method in ("build", "on_result"):
            _require_sync_method(self._policy, method, "context policy")

    def build(self, state: object, turn: object):
        return self._policy.build(state, turn)

    def on_result(self, state: object, turn: object, result: object) -> None:
        self._policy.on_result(state, turn, result)


@dataclass(frozen=True, slots=True)
class _ReadySelectionAdapter:
    _policy: ReadyPolicy = field(repr=False)

    def __post_init__(self) -> None:
        if isinstance(self._policy, NotApplicablePolicy):
            return
        for method in ("choose", "offer_continuity", "commit"):
            _require_sync_method(self._policy, method, "ready-selection policy")

    def choose(self, ready: tuple[CandidateRef, ...]) -> CandidateRef:
        return self._policy.choose(ready)

    def offer_continuity(self, candidate: CandidateRef) -> None:
        self._policy.offer_continuity(candidate)

    def commit(self, candidate: CandidateRef) -> None:
        self._policy.commit(candidate)

@dataclass(slots=True)
class ReadySelectionPolicy:
    mode: ReadyDispatch
    session_reselection_probability: float = 0.0
    randomness: SchedulingRandomness | None = None
    _event_ordinal: int = field(default=0, init=False, repr=False)
    _reselection_ordinal: int = field(default=0, init=False, repr=False)
    _round_robin_after: int | None = field(default=None, init=False, repr=False)
    _preferred_candidates: set[CandidateRef] = field(
        default_factory=set, init=False, repr=False
    )

    def __post_init__(self) -> None:
        self.mode = ReadyDispatch(self.mode)
        if self.mode not in {ReadyDispatch.ROUND_ROBIN, ReadyDispatch.RANDOM}:
            raise ValueError("ready selection supports only round-robin and random")
        if not 0 <= self.session_reselection_probability <= 1:
            raise ValueError("session_reselection_probability must be between 0 and 1")

    def bind_randomness(self, randomness: SchedulingRandomness) -> None:
        self.randomness = randomness

    def choose(self, ready: tuple[CandidateRef, ...]) -> CandidateRef:
        if not ready:
            raise ValueError("ready selection requires candidates")
        ready_set = set(ready)
        self._preferred_candidates.intersection_update(ready_set)
        candidates = tuple(
            candidate for candidate in ready if candidate in self._preferred_candidates
        )
        if not candidates:
            candidates = ready
        if self.mode is ReadyDispatch.RANDOM:
            if self.randomness is None:
                raise RuntimeError("random ready selection requires scheduling randomness")
            ordered = tuple(sorted(candidates, key=lambda candidate: candidate.candidate_id))
            event_ordinal = self._event_ordinal
            self._event_ordinal += 1
            return self.randomness.rng(
                "ready-selection", event_ordinal, *(candidate.candidate_id for candidate in ordered)
            ).choice(ordered)
        if any(candidate.session_order is None for candidate in candidates):
            raise ValueError("round-robin selection requires stable Session order")
        ordered = sorted(candidates, key=lambda candidate: candidate.session_order)
        selected = next(
            (
                candidate
                for candidate in ordered
                if self._round_robin_after is None
                or candidate.session_order > self._round_robin_after
            ),
            ordered[0],
        )
        return selected

    def offer_continuity(self, candidate: CandidateRef) -> None:
        probability = self.session_reselection_probability
        if probability == 1:
            return
        if probability == 0:
            self._preferred_candidates.add(candidate)
            return
        if self.randomness is None:
            raise RuntimeError("session reselection requires scheduling randomness")
        ordinal = self._reselection_ordinal
        self._reselection_ordinal += 1
        draw = self.randomness.rng(
            "session-reselection", ordinal, candidate.session_id or candidate.candidate_id
        ).random()
        if draw >= probability:
            self._preferred_candidates.add(candidate)

    def commit(self, candidate: CandidateRef) -> None:
        self._preferred_candidates.discard(candidate)
        if self.mode is ReadyDispatch.ROUND_ROBIN:
            if candidate.session_order is None:
                raise ValueError("round-robin selection requires stable Session order")
            self._round_robin_after = candidate.session_order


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
    randomness: SchedulingRandomness | None = None
    policy_hash: str = field(init=False)
    arrival_mode: ArrivalMode = field(init=False)
    _arrival_adapter: _ArrivalAdapter = field(init=False, repr=False)
    _context_adapter: _ContextAdapter = field(init=False, repr=False)
    _ready_selection_adapter: _ReadySelectionAdapter = field(init=False, repr=False)
    _identity_json: str = field(init=False, repr=False)
    _bindings_json: str = field(init=False, repr=False)

    def __post_init__(
        self,
        bindings: tuple[PluginBinding, ...],
        arrival: ArrivalPolicy,
        context: ResolvedContextPolicy,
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
        self._validate_components(is_session)
        payload = [item.as_dict() for item in bindings]
        identity = {"bindings": payload}
        if self.randomness is not None:
            identity["randomness"] = self.randomness.manifest()
        identity_json = json.dumps(
            identity, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        )
        digest = hashlib.sha256(identity_json.encode()).hexdigest()
        object.__setattr__(self, "_arrival_adapter", _ArrivalAdapter(arrival))
        object.__setattr__(self, "_context_adapter", _ContextAdapter(context))
        object.__setattr__(self, "_ready_selection_adapter", _ReadySelectionAdapter(self.ready_selection))
        object.__setattr__(self, "policy_hash", digest)
        object.__setattr__(self, "_identity_json", identity_json)
        object.__setattr__(
            self,
            "_bindings_json",
            json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")),
        )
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
        manifest = {
            "scheduling_contract_version": SCHEDULING_CONTRACT_VERSION,
            "scheduling_policy_hash": self.policy_hash,
            "bindings": json.loads(self._bindings_json),
        }
        if self.randomness is not None:
            manifest["randomness"] = self.randomness.manifest()
        return manifest

    @property
    def arrival_policy(self) -> ArrivalPolicy:
        return self._arrival_adapter._policy

    @property
    def context_policy(self) -> ResolvedContextPolicy:
        return self._context_adapter._policy

    def _validate_components(self, is_session: bool) -> None:
        if is_session:
            if not isinstance(self.admission, NotApplicablePolicy):
                _require_sync_method(self.admission, "choose", "admission policy")
                _require_sync_method(
                    self.admission,
                    "next_session_due_ns",
                    "Session admission policy",
                )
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

    def offer_session_reselection(self, candidate: CandidateRef) -> None:
        self._ready_selection_adapter.offer_continuity(candidate)

    def commit_ready_selection(self, candidate: CandidateRef) -> None:
        self._ready_selection_adapter.commit(candidate)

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
                return DeferRequest(candidate, decision.due_ns, decision.reason)
            if isinstance(decision, RejectRequestDecision):
                return RejectRequest(candidate, decision.reason)
            raise TypeError(f"unsupported admission decision: {type(decision).__name__}")
        decision = self._session_decision(snapshot, candidate)
        if isinstance(decision, DispatchReadySessionDecision):
            return DispatchTurn(self._ready_selection_adapter.choose(snapshot.ready))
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
    def _pending_session(candidate: CandidateRef) -> ExecutionSequence:
        started = (
            None
            if candidate.historical_ns is None
            else datetime.fromtimestamp(candidate.historical_ns / 1e9, tz=timezone.utc)
        )
        return ExecutionSequence(
            sequence_id=candidate.candidate_id,
            workload_view=WorkloadView.SESSION,
            turn_count=1,
            session_key=candidate.candidate_id,
            historical_started_at=started,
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
