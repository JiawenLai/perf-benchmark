from __future__ import annotations

import random
import math
from dataclasses import dataclass, field
from datetime import timezone
from typing import TypeAlias

from perf_benchmark.core.models import ChatInput, ConversationTraceRef, Message, Turn
from perf_benchmark.core.runtime import RequestResult
from perf_benchmark.engine.arrival import RequestRateController
from perf_benchmark.engine.session_warmup import FirstTurnStateSource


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

    def seed(self, state: ContextState, turn: Turn, generated_text: str) -> None:
        self.build(state, turn)
        state.messages.append(Message("assistant", generated_text))


@dataclass(frozen=True, slots=True)
class FixedActiveSessionsController:
    active_sessions: int
    max_in_flight: int
    think_time: ThinkTimePolicy
    context: RecordedContextPolicy | AppendActualOutputPolicy
    skip_first_turn: bool = False
    max_request_turns: int | None = None
    first_turn_state: FirstTurnStateSource | None = None
    duration_s: float | None = None

    def __post_init__(self) -> None:
        if self.active_sessions <= 0 or self.max_in_flight <= 0:
            raise ValueError("active_sessions and max_in_flight must be positive")
        if self.max_request_turns is not None and self.max_request_turns <= 0:
            raise ValueError("max_request_turns must be positive")
        if self.duration_s is not None and self.duration_s <= 0:
            raise ValueError("session duration must be positive")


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

    def choose(
        self,
        *,
        has_ready: bool,
        can_admit: bool,
        now_offset_ns: int = 0,
        pending_session: ConversationTraceRef | None = None,
    ) -> str | None:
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
class FixedSessionArrivalRateAdmission:
    session_rate: float
    arrival: str = "poisson"
    burstiness: float = 1.0
    seed: int = 2024
    _arrivals: RequestRateController = field(init=False, repr=False)
    _next_due_ns: int = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._arrivals = RequestRateController(
            request_rate=self.session_rate,
            arrival=self.arrival,
            burstiness=self.burstiness,
            seed=self.seed,
            max_in_flight=1,
        )
        self._next_due_ns = self._arrivals.next_due_ns()

    def choose(
        self,
        *,
        has_ready: bool,
        can_admit: bool,
        now_offset_ns: int,
        pending_session: ConversationTraceRef | None,
    ) -> str | None:
        if can_admit and now_offset_ns >= self._next_due_ns:
            self._next_due_ns = self._arrivals.next_due_ns()
            return "new"
        return "ready" if has_ready else None


@dataclass(slots=True)
class HistoricalSessionArrivalAdmission:
    time_scale: float = 1.0
    _first_start_ns: int | None = field(default=None, init=False, repr=False)
    _last_start_ns: int | None = field(default=None, init=False, repr=False)
    _pending_id: str | None = field(default=None, init=False, repr=False)
    _pending_due_ns: int | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.time_scale <= 0:
            raise ValueError("historical session time scale must be positive")

    def choose(
        self,
        *,
        has_ready: bool,
        can_admit: bool,
        now_offset_ns: int,
        pending_session: ConversationTraceRef | None,
    ) -> str | None:
        due_ns = self._due_ns(pending_session) if pending_session else None
        if can_admit and due_ns is not None and now_offset_ns >= due_ns:
            self._pending_id = self._pending_due_ns = None
            return "new"
        return "ready" if has_ready else None

    def _due_ns(self, session: ConversationTraceRef) -> int:
        if self._pending_id == session.unit_id:
            assert self._pending_due_ns is not None
            return self._pending_due_ns
        started = session.historical_started_at
        if started is None:
            raise ValueError(f"historical session has no start time: {session.unit_id}")
        if started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        started_ns = int(started.timestamp() * 1e9)
        if self._last_start_ns is not None and started_ns < self._last_start_ns:
            raise ValueError("historical sessions are not time ordered")
        if self._first_start_ns is None:
            self._first_start_ns = started_ns
        self._last_start_ns = started_ns
        self._pending_id = session.unit_id
        self._pending_due_ns = int(
            (started_ns - self._first_start_ns) / self.time_scale
        )
        return self._pending_due_ns


SessionAdmissionPolicy: TypeAlias = (
    WeightedReadyVsNewAdmission
    | FixedSessionArrivalRateAdmission
    | HistoricalSessionArrivalAdmission
)


@dataclass(slots=True)
class ReadySessionQueue:
    mode: str
    seed: int
    _items: list[str] = field(default_factory=list, init=False, repr=False)
    _order: list[str] = field(default_factory=list, init=False, repr=False)
    _last: str | None = field(default=None, init=False, repr=False)
    _rng: random.Random = field(init=False, repr=False)

    def __post_init__(self) -> None:
        if self.mode not in {"fifo", "round-robin", "random"}:
            raise ValueError(f"unsupported ready dispatch mode: {self.mode}")
        self._rng = random.Random(self.seed)

    def __bool__(self) -> bool:
        return bool(self._items)

    def register(self, session_id: str) -> None:
        if session_id not in self._order:
            self._order.append(session_id)

    def add(self, session_id: str) -> None:
        if session_id not in self._order:
            raise ValueError(f"ready session is not active: {session_id}")
        if session_id not in self._items:
            self._items.append(session_id)

    def pop(self) -> str:
        if not self._items:
            raise IndexError("pop from empty ready queue")
        if self.mode == "fifo":
            index = 0
        elif self.mode == "random":
            index = self._rng.randrange(len(self._items))
        else:
            start = (
                (self._order.index(self._last) + 1) % len(self._order)
                if self._last in self._order
                else 0
            )
            selected = next(
                self._order[(start + offset) % len(self._order)]
                for offset in range(len(self._order))
                if self._order[(start + offset) % len(self._order)] in self._items
            )
            index = self._items.index(selected)
        self._last = self._items[index]
        return self._items.pop(index)

    def remove(self, session_id: str) -> None:
        if session_id in self._items:
            self._items.remove(session_id)
        if session_id in self._order:
            index = self._order.index(session_id)
            self._order.remove(session_id)
            if self._last == session_id:
                self._last = (
                    self._order[(index - 1) % len(self._order)]
                    if self._order
                    else None
                )


@dataclass(slots=True)
class SessionRequestRateController:
    request_rate: float
    arrival: str
    max_active_sessions: int
    max_in_flight: int
    think_time: ThinkTimePolicy
    context: RecordedContextPolicy | AppendActualOutputPolicy
    admission: SessionAdmissionPolicy
    ready_dispatch: str = "round-robin"
    burstiness: float = 1.0
    seed: int = 2024
    skip_first_turn: bool = False
    max_request_turns: int | None = None
    first_turn_state: FirstTurnStateSource | None = None
    unmet_permits: int = field(default=0, init=False)
    _permits: RequestRateController = field(init=False, repr=False)

    def __post_init__(self) -> None:
        if self.max_active_sessions <= 0:
            raise ValueError("max_active_sessions must be positive")
        if self.max_request_turns is not None and self.max_request_turns <= 0:
            raise ValueError("max_request_turns must be positive")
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
    end_ordinal: int
    next_ordinal: int = 0
    turns_completed: int = 0
    current_turn: Turn | None = None
    context_state: ContextState = field(default_factory=ContextState)


def build_session_runtime(
    ref: ConversationTraceRef,
    session_id: str,
    *,
    skip_first_turn: bool,
    max_request_turns: int | None,
) -> SessionRuntime:
    start = min(ref.turn_count, int(skip_first_turn))
    end = ref.turn_count
    if max_request_turns is not None:
        end = min(end, start + max_request_turns)
    return SessionRuntime(ref, session_id, end_ordinal=end, next_ordinal=start)


def prepare_session_runtime(
    ref,
    session_id: str,
    controller,
    first_turn: Turn | None = None,
) -> SessionRuntime:
    warmed = controller.first_turn_state is not None
    runtime = build_session_runtime(
        ref,
        session_id,
        skip_first_turn=controller.skip_first_turn or warmed,
        max_request_turns=controller.max_request_turns,
    )
    if warmed and runtime.next_ordinal < runtime.end_ordinal:
        if not isinstance(controller.context, AppendActualOutputPolicy):
            raise TypeError("first-turn state requires append-actual-output context")
        if first_turn is None:
            raise ValueError("warmed session requires its first turn")
        controller.context.seed(
            runtime.context_state,
            first_turn,
            controller.first_turn_state.load(ref.unit_id),
        )
    return runtime
