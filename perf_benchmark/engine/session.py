from __future__ import annotations

import random
import math
from dataclasses import dataclass, field
from typing import TypeAlias

from perf_benchmark.core.models import ChatInput, ConversationTraceRef, Message, Turn
from perf_benchmark.core.runtime import RequestResult
from perf_benchmark.engine.arrival import RequestRateController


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
    distribution: str
    mean_seconds: float
    stddev_seconds: float | None = None
    minimum_seconds: float = 0
    maximum_seconds: float | None = None
    seed: int = 2024
    _rng: random.Random = field(init=False, repr=False)

    def __post_init__(self) -> None:
        if self.mean_seconds <= 0 or self.minimum_seconds < 0:
            raise ValueError("distribution mean must be positive and minimum non-negative")
        if self.distribution in {"uniform", "lognormal"} and self.stddev_seconds is None:
            raise ValueError(f"{self.distribution} requires a standard deviation")
        if self.distribution == "exponential" and self.stddev_seconds is not None:
            raise ValueError("exponential standard deviation is derived from its mean")
        if self.distribution == "uniform" and self.mean_seconds < math.sqrt(3) * self.stddev_seconds:
            raise ValueError("uniform parameters produce negative think time")
        if self.distribution not in {"uniform", "exponential", "lognormal"}:
            raise ValueError(f"unsupported think-time distribution: {self.distribution}")
        if self.maximum_seconds is not None and self.maximum_seconds < self.minimum_seconds:
            raise ValueError("maximum think time must not be below minimum")
        self._rng = random.Random(self.seed)

    def delay_ns(self, current: Turn, next_turn: Turn, result: RequestResult) -> int:
        if self.distribution == "uniform":
            radius = math.sqrt(3) * self.stddev_seconds
            seconds = self._rng.uniform(self.mean_seconds - radius, self.mean_seconds + radius)
        elif self.distribution == "exponential":
            seconds = self._rng.expovariate(1 / self.mean_seconds)
        else:
            variance_ratio = (self.stddev_seconds / self.mean_seconds) ** 2
            sigma_squared = math.log1p(variance_ratio)
            seconds = self._rng.lognormvariate(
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
        completed = current.request.historical_completed_at
        next_created = next_turn.request.historical_created_at
        if completed is None:
            raise ValueError(
                f"recorded think time requires historical completion: {current.turn_id}"
            )
        if next_created is None:
            raise ValueError(
                f"recorded think time requires next historical arrival: {next_turn.turn_id}"
            )
        return max(0, int((next_created - completed).total_seconds() * 1e9))


@dataclass(frozen=True, slots=True)
class ArrivalGapApproximationThinkTime:
    def delay_ns(self, current: Turn, next_turn: Turn, result: RequestResult) -> int:
        current_created = current.request.historical_created_at
        next_created = next_turn.request.historical_created_at
        if current_created is None or next_created is None:
            raise ValueError("arrival gap approximation requires historical arrivals")
        arrival_gap_ns = int(
            (next_created - current_created).total_seconds() * 1e9
        )
        actual_latency_ns = max(
            0, result.completed_offset_ns - result.started_offset_ns
        )
        return max(0, arrival_gap_ns - actual_latency_ns)


ThinkTimePolicy: TypeAlias = (
    ZeroThinkTime
    | FixedThinkTime
    | DistributionThinkTime
    | RecordedCompletionGapThinkTime
    | ArrivalGapApproximationThinkTime
)


@dataclass(slots=True)
class ContextState:
    messages: list[Message] = field(default_factory=list)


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
    def build(self, state: ContextState, turn: Turn) -> ChatInput:
        if not isinstance(turn.request.input, ChatInput):
            raise TypeError("session chat requires ChatInput")
        state.messages.extend(turn.request.input.messages)
        return ChatInput(
            messages=tuple(state.messages),
            tools=turn.request.input.tools,
            tool_choice=turn.request.input.tool_choice,
        )

    def on_result(self, state: ContextState, turn: Turn, result: RequestResult) -> None:
        state.messages.append(Message("assistant", result.generated_text))


@dataclass(frozen=True, slots=True)
class FixedActiveSessionsController:
    active_sessions: int
    max_in_flight: int
    think_time: ThinkTimePolicy
    context: RecordedContextPolicy | AppendActualOutputPolicy

    def __post_init__(self) -> None:
        if self.active_sessions <= 0 or self.max_in_flight <= 0:
            raise ValueError("active_sessions and max_in_flight must be positive")


@dataclass(slots=True)
class WeightedReadyVsNewAdmission:
    ready_weight: float
    new_session_weight: float
    seed: int = 2024
    _rng: random.Random = field(init=False, repr=False)

    def __post_init__(self) -> None:
        if self.ready_weight < 0 or self.new_session_weight < 0:
            raise ValueError("session admission weights must not be negative")
        if self.ready_weight + self.new_session_weight <= 0:
            raise ValueError("at least one session admission weight must be positive")
        self._rng = random.Random(self.seed)

    def choose(self, *, has_ready: bool, can_admit: bool) -> str | None:
        if has_ready and not can_admit:
            return "ready"
        if can_admit and not has_ready:
            return "new"
        if not has_ready and not can_admit:
            return None
        threshold = self.ready_weight / (
            self.ready_weight + self.new_session_weight
        )
        return "ready" if self._rng.random() < threshold else "new"


@dataclass(slots=True)
class SessionRequestRateController:
    request_rate: float
    arrival: str
    max_active_sessions: int
    max_in_flight: int
    think_time: ThinkTimePolicy
    context: RecordedContextPolicy | AppendActualOutputPolicy
    admission: WeightedReadyVsNewAdmission
    burstiness: float = 1.0
    seed: int = 2024
    unmet_permits: int = field(default=0, init=False)
    _permits: RequestRateController = field(init=False, repr=False)

    def __post_init__(self) -> None:
        if self.max_active_sessions <= 0:
            raise ValueError("max_active_sessions must be positive")
        self._permits = RequestRateController(
            request_rate=self.request_rate,
            arrival=self.arrival,
            burstiness=self.burstiness,
            seed=self.seed,
            max_in_flight=self.max_in_flight,
        )

    def next_due_ns(self) -> int:
        return self._permits.next_due_ns()


@dataclass(slots=True)
class SessionRuntime:
    ref: ConversationTraceRef
    session_id: str
    next_ordinal: int = 0
    turns_completed: int = 0
    current_turn: Turn | None = None
    context_state: ContextState = field(default_factory=ContextState)
