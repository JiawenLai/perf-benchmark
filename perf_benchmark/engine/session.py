from __future__ import annotations
import json
import math
from dataclasses import dataclass, field
from datetime import timezone
from typing import TypeAlias
from perf_benchmark.core.models import (
    ArrivalKind,
    ChatInput,
    ExecutionSequence,
    Message,
    MessageRole,
    SessionErrorAction,
    ThinkTimeDistribution,
    Turn,
)
from perf_benchmark.core.memory import format_mb
from perf_benchmark.core.runtime import RequestOutcome, RequestResult
from perf_benchmark.engine.arrival import RequestRateArrival
from perf_benchmark.scheduling.randomness import SchedulingRandomness

@dataclass(frozen=True, slots=True)
class SessionSchedulerSnapshot:
    now_offset_ns: int
    ready_count: int
    active_count: int
    max_active_sessions: int
    pending_session: ExecutionSequence | None

    @property
    def can_admit(self) -> bool:
        return self.pending_session is not None and self.active_count < self.max_active_sessions


@dataclass(frozen=True, slots=True)
class AdmitSessionDecision:
    unit_id: str


@dataclass(frozen=True, slots=True)
class DispatchReadySessionDecision:
    session_id: str | None = None


@dataclass(frozen=True, slots=True)
class DeferSessionDecision:
    reason: str


SessionAdmissionDecision: TypeAlias = (
    AdmitSessionDecision | DispatchReadySessionDecision | DeferSessionDecision
)


@dataclass(frozen=True, slots=True)
class ZeroThinkTime:
    def delay_ns(self, current: Turn, next_turn: Turn, result: RequestResult) -> int:
        return 0


@dataclass(frozen=True, slots=True)
class FixedThinkTime:
    seconds: float

    def __post_init__(self) -> None:
        if self.seconds < 0:
            raise ValueError("think time must not be negative")

    def delay_ns(self, current: Turn, next_turn: Turn, result: RequestResult) -> int:
        return int(self.seconds * 1e9)


@dataclass(slots=True)
class DistributionThinkTime:
    distribution: ThinkTimeDistribution
    mean_seconds: float
    stddev_seconds: float | None = None
    minimum_seconds: float = 0
    maximum_seconds: float | None = None
    randomness: SchedulingRandomness | None = None

    def __post_init__(self) -> None:
        self.distribution = ThinkTimeDistribution(self.distribution)
        if self.mean_seconds <= 0 or self.minimum_seconds < 0:
            raise ValueError("distribution mean must be positive and minimum non-negative")
        if (
            self.distribution
            in {
                ThinkTimeDistribution.UNIFORM,
                ThinkTimeDistribution.LOGNORMAL,
            }
            and self.stddev_seconds is None
        ):
            raise ValueError(f"{self.distribution} requires a standard deviation")
        if (
            self.distribution is ThinkTimeDistribution.EXPONENTIAL
            and self.stddev_seconds is not None
        ):
            raise ValueError("exponential standard deviation is derived from its mean")
        if (
            self.distribution is ThinkTimeDistribution.UNIFORM
            and self.mean_seconds < math.sqrt(3) * self.stddev_seconds
        ):
            raise ValueError("uniform parameters produce negative think time")
        if self.maximum_seconds is not None and self.maximum_seconds < self.minimum_seconds:
            raise ValueError("maximum think time must not be below minimum")

    def bind_randomness(self, randomness: SchedulingRandomness) -> None:
        self.randomness = randomness

    def _rng(self, current: Turn, next_turn: Turn):
        if self.randomness is None:
            raise RuntimeError("distribution think time requires scheduling randomness")
        return self.randomness.rng("think-time", current.turn_id, next_turn.turn_id)

    def delay_ns(self, current: Turn, next_turn: Turn, result: RequestResult) -> int:
        if self.distribution is ThinkTimeDistribution.UNIFORM:
            radius = math.sqrt(3) * self.stddev_seconds
            seconds = self._rng(current, next_turn).uniform(
                self.mean_seconds - radius, self.mean_seconds + radius
            )
        elif self.distribution is ThinkTimeDistribution.EXPONENTIAL:
            seconds = self._rng(current, next_turn).expovariate(1 / self.mean_seconds)
        else:
            variance_ratio = (self.stddev_seconds / self.mean_seconds) ** 2
            sigma_squared = math.log1p(variance_ratio)
            seconds = self._rng(current, next_turn).lognormvariate(
                math.log(self.mean_seconds) - sigma_squared / 2,
                math.sqrt(sigma_squared),
            )
        seconds = max(self.minimum_seconds, seconds)
        if self.maximum_seconds is not None:
            seconds = min(self.maximum_seconds, seconds)
        return int(seconds * 1e9)


@dataclass(frozen=True, slots=True)
class RecordedCompletionGapThinkTime:
    def delay_ns(self, current: Turn, next_turn: Turn, result: RequestResult) -> int:
        return max(
            0,
            _required_gap_ns(
                current.request.historical_completed_at,
                next_turn.request.historical_created_at,
                "recorded think time requires historical completion and next arrival",
            ),
        )


@dataclass(frozen=True, slots=True)
class ArrivalGapApproximationThinkTime:
    def delay_ns(self, current: Turn, next_turn: Turn, result: RequestResult) -> int:
        actual_latency_ns = max(0, result.completed_offset_ns - result.started_offset_ns)
        return max(
            0,
            _required_gap_ns(
                current.request.historical_created_at,
                next_turn.request.historical_created_at,
                "arrival gap approximation requires historical arrivals",
            )
            - actual_latency_ns,
        )


ThinkTimePolicy: TypeAlias = (
    ZeroThinkTime
    | FixedThinkTime
    | DistributionThinkTime
    | RecordedCompletionGapThinkTime
    | ArrivalGapApproximationThinkTime
)


def _required_gap_ns(start, end, error: str) -> int:
    if start is None or end is None:
        raise ValueError(error)
    return int((end - start).total_seconds() * 1e9)


@dataclass(slots=True)
class ContextState:
    session_id: str = "unknown"
    unit_id: str = "unknown"
    messages: list[Message] = field(default_factory=list)
    bytes_used: int = 0


@dataclass(frozen=True, slots=True)
class RecordedContextPolicy:
    def build(self, state: ContextState, turn: Turn) -> ChatInput:
        if not isinstance(turn.request.input, ChatInput):
            raise TypeError("session chat requires ChatInput")
        return turn.request.input

    def on_result(self, state: ContextState, turn: Turn, result: RequestResult) -> None:
        pass


@dataclass(frozen=True, slots=True)
class AppendActualOutputPolicy:
    max_bytes: int = 64 * 1024 * 1024

    @staticmethod
    def validate_turn(turn: Turn) -> None:
        if not isinstance(turn.request.input, ChatInput):
            raise ValueError("live text continuation requires chat input")
        request = turn.request.input
        if request.tools or request.tool_choice is not None:
            raise ValueError("live text continuation does not support structured tools")
        if not request.messages or request.messages[-1].role != MessageRole.USER:
            raise ValueError("live text continuation requires a final user message")
        if any(
            message.role not in {MessageRole.USER, MessageRole.ASSISTANT}
            or not isinstance(message.content, str)
            or bool(message.extra)
            for message in request.messages
        ):
            raise ValueError(
                "live text continuation requires unstructured text user/assistant messages"
            )

    @staticmethod
    def _new_user_message(turn: Turn) -> Message:
        AppendActualOutputPolicy.validate_turn(turn)
        message = turn.request.input.messages[-1]
        return Message(MessageRole.USER, message.content)

    def _extend(self, state: ContextState, messages) -> None:
        size = len(
            json.dumps(
                [(message.role, message.content, dict(message.extra)) for message in messages],
                ensure_ascii=False,
            ).encode()
        )
        observed_bytes = state.bytes_used + size
        if observed_bytes > self.max_bytes:
            raise MemoryError(
                "append-actual-output context exceeds its frozen bound: "
                f"session_id={state.session_id!r}, unit_id={state.unit_id!r}, "
                f"observed_mb={format_mb(observed_bytes)}, "
                f"configured_mb={format_mb(self.max_bytes)}"
            )
        state.messages.extend(messages)
        state.bytes_used += size

    def build(self, state: ContextState, turn: Turn) -> ChatInput:
        self.validate_turn(turn)
        current = self._new_user_message(turn)
        return ChatInput(
            messages=(*state.messages, current),
        )

    def on_result(self, state: ContextState, turn: Turn, result: RequestResult) -> None:
        if result.outcome is not RequestOutcome.SUCCESS:
            return
        self._extend(state, (self._new_user_message(turn), Message("assistant", result.generated_text)))

    def seed(self, state: ContextState, turn: Turn, generated_text: str) -> None:
        self.validate_turn(turn)
        self._extend(
            state,
            (self._new_user_message(turn), Message("assistant", generated_text)),
        )


@dataclass(frozen=True, slots=True)
class SessionErrorPolicy:
    kind: SessionErrorAction = SessionErrorAction.END_SESSION
    max_retries: int = 1

    def on_error(self, turn_failures: int) -> SessionErrorAction:
        retry = self.kind is SessionErrorAction.RETRY_TURN and turn_failures < self.max_retries
        return (
            self.kind
            if self.kind is not SessionErrorAction.RETRY_TURN or retry
            else SessionErrorAction.END_SESSION
        )


@dataclass(slots=True)
class WeightedReadyVsNewAdmission:
    ready_weight: float
    new_session_weight: float
    randomness: SchedulingRandomness | None = None
    _event_ordinal: int = field(default=0, init=False, repr=False)

    def __post_init__(self) -> None:
        if min(self.ready_weight, self.new_session_weight) < 0 or not (
            self.ready_weight + self.new_session_weight
        ):
            raise ValueError("session admission weights require a positive non-negative pair")

    def bind_randomness(self, randomness: SchedulingRandomness) -> None:
        self.randomness = randomness

    def choose(
        self, snapshot: SessionSchedulerSnapshot
    ) -> SessionAdmissionDecision:
        has_ready, can_admit = snapshot.ready_count > 0, snapshot.can_admit
        if has_ready == can_admit:
            if not has_ready:
                return DeferSessionDecision("no_ready_or_admissible_session")
            threshold = self.ready_weight / (self.ready_weight + self.new_session_weight)
            return (
                DispatchReadySessionDecision()
                if self._rng(snapshot).random() < threshold
                else AdmitSessionDecision(snapshot.pending_session.unit_id)
            )
        return (
            DispatchReadySessionDecision()
            if has_ready
            else AdmitSessionDecision(snapshot.pending_session.unit_id)
        )

    def next_session_due_ns(self, _pending: ExecutionSequence) -> int:
        return 0

    def _rng(self, snapshot: SessionSchedulerSnapshot):
        if self.randomness is None:
            raise RuntimeError("weighted admission requires scheduling randomness")
        event_ordinal = self._event_ordinal
        self._event_ordinal += 1
        return self.randomness.rng(
            "ready-vs-new-admission",
            event_ordinal,
            snapshot.pending_session.unit_id,
            snapshot.ready_count,
            snapshot.active_count,
        )

@dataclass(slots=True)
class FixedSessionArrivalRateAdmission:
    session_rate: float
    arrival: ArrivalKind = ArrivalKind.POISSON
    burstiness: float = 1.0
    randomness: SchedulingRandomness | None = None
    _arrivals: RequestRateArrival | None = field(default=None, init=False, repr=False)
    _next_due_ns: int | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        self.arrival = ArrivalKind(self.arrival)
        if self.arrival is ArrivalKind.DETERMINISTIC:
            self._initialize_arrivals()

    def bind_randomness(self, randomness: SchedulingRandomness) -> None:
        self.randomness = randomness
        self._initialize_arrivals()

    def _initialize_arrivals(self) -> None:
        if self._arrivals is not None:
            return
        self._arrivals = RequestRateArrival(
            request_rate=self.session_rate,
            arrival=self.arrival,
            burstiness=self.burstiness,
            randomness=self.randomness,
            random_domain="session-admission-arrival",
        )
        self._next_due_ns = self._arrivals.next_due_ns()

    def choose(
        self, snapshot: SessionSchedulerSnapshot
    ) -> SessionAdmissionDecision:
        if self._arrivals is None or self._next_due_ns is None:
            raise RuntimeError("stochastic session admission requires scheduling randomness")
        if snapshot.can_admit and snapshot.now_offset_ns >= self._next_due_ns:
            self._next_due_ns = self._arrivals.next_due_ns()
            return AdmitSessionDecision(snapshot.pending_session.unit_id)
        if snapshot.ready_count:
            return DispatchReadySessionDecision()
        return DeferSessionDecision("session_arrival_not_due")

    def next_session_due_ns(self, _pending: ExecutionSequence) -> int:
        if self._next_due_ns is None:
            raise RuntimeError("stochastic session admission requires scheduling randomness")
        return self._next_due_ns

@dataclass(slots=True)
class HistoricalSessionArrivalAdmission:
    time_scale: float = 1.0
    _first_start_ns: int | None = field(default=None, init=False, repr=False)
    _last_start_ns: int | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.time_scale <= 0:
            raise ValueError("historical session time scale must be positive")

    def choose(
        self, snapshot: SessionSchedulerSnapshot
    ) -> SessionAdmissionDecision:
        pending = snapshot.pending_session
        due_ns = self.next_session_due_ns(pending) if pending else None
        if snapshot.can_admit and due_ns is not None and snapshot.now_offset_ns >= due_ns:
            started_ns = self._started_ns(pending)
            if self._first_start_ns is None:
                self._first_start_ns = started_ns
            self._last_start_ns = started_ns
            return AdmitSessionDecision(pending.unit_id)
        if snapshot.ready_count:
            return DispatchReadySessionDecision()
        return DeferSessionDecision("historical_session_not_due")

    def next_session_due_ns(self, session: ExecutionSequence) -> int:
        started_ns = self._started_ns(session)
        if self._last_start_ns is not None and started_ns < self._last_start_ns:
            raise ValueError("historical sessions are not time ordered")
        first_start_ns = (
            started_ns if self._first_start_ns is None else self._first_start_ns
        )
        return int((started_ns - first_start_ns) / self.time_scale)

    @staticmethod
    def _started_ns(session: ExecutionSequence) -> int:
        started = session.historical_started_at
        if started is None:
            raise ValueError(f"historical session has no start time: {session.unit_id}")
        if started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        return int(started.timestamp() * 1e9)


SessionAdmissionPolicy: TypeAlias = (
    WeightedReadyVsNewAdmission
    | FixedSessionArrivalRateAdmission
    | HistoricalSessionArrivalAdmission
)
