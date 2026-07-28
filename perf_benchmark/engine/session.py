from __future__ import annotations
import json
import random
import math
from collections import deque
from dataclasses import dataclass, field
from datetime import timezone
from typing import TypeAlias
from perf_benchmark.core.models import (
    ArrivalKind,
    ChatInput,
    ConversationTraceRef,
    Message,
    ReadyDispatch,
    SessionErrorAction,
    ThinkTimeDistribution,
    Turn,
)
from perf_benchmark.core.memory import format_mb
from perf_benchmark.core.runtime import RequestResult
from perf_benchmark.engine.arrival import RequestRateController


@dataclass(frozen=True, slots=True)
class SessionSchedulerSnapshot:
    now_offset_ns: int
    ready_count: int
    active_count: int
    max_active_sessions: int
    pending_session: ConversationTraceRef | None

    @property
    def can_admit(self) -> bool:
        return self.pending_session is not None and self.active_count < self.max_active_sessions


@dataclass(frozen=True, slots=True)
class AdmitSession:
    unit_id: str


@dataclass(frozen=True, slots=True)
class DispatchReadySession:
    session_id: str | None = None


@dataclass(frozen=True, slots=True)
class DeferSession:
    reason: str


SessionAdmissionCommand: TypeAlias = AdmitSession | DispatchReadySession | DeferSession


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
    seed: int = 2024
    _rng: random.Random = field(init=False, repr=False)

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
        self._rng = random.Random(self.seed)

    def delay_ns(self, current: Turn, next_turn: Turn, result: RequestResult) -> int:
        if self.distribution is ThinkTimeDistribution.UNIFORM:
            radius = math.sqrt(3) * self.stddev_seconds
            seconds = self._rng.uniform(self.mean_seconds - radius, self.mean_seconds + radius)
        elif self.distribution is ThinkTimeDistribution.EXPONENTIAL:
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
        if not isinstance(turn.request.input, ChatInput):
            raise TypeError("session chat requires ChatInput")
        self._extend(state, turn.request.input.messages)
        return ChatInput(
            messages=tuple(state.messages),
            tools=turn.request.input.tools,
            tool_choice=turn.request.input.tool_choice,
        )

    def on_result(self, state: ContextState, turn: Turn, result: RequestResult) -> None:
        self._extend(state, (Message("assistant", result.generated_text),))

    def seed(self, state: ContextState, turn: Turn, generated_text: str) -> None:
        self.build(state, turn)
        self._extend(state, (Message("assistant", generated_text),))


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


@dataclass(frozen=True, slots=True)
class FixedActiveSessionsController:
    active_sessions: int
    max_in_flight: int
    think_time: ThinkTimePolicy
    context: RecordedContextPolicy | AppendActualOutputPolicy
    error_policy: SessionErrorPolicy = field(default_factory=SessionErrorPolicy)
    skip_first_turn: bool = False
    max_request_turns: int | None = None
    first_turn_state: object | None = None
    duration_s: float | None = None

    def __post_init__(self) -> None:
        if self.active_sessions <= 0 or self.max_in_flight <= 0:
            raise ValueError("active_sessions and max_in_flight must be positive")
        if self.max_request_turns is not None and self.max_request_turns <= 0:
            raise ValueError("max_request_turns must be positive")
        if self.duration_s is not None and self.duration_s <= 0:
            raise ValueError("session duration must be positive")

    async def drive(self, engine, run_id, trial_id, cursor, state) -> None:
        from perf_benchmark.engine.session_rate import run_fixed_active_sessions

        await run_fixed_active_sessions(engine, run_id, trial_id, cursor, self, state)


@dataclass(slots=True)
class WeightedReadyVsNewAdmission:
    ready_weight: float
    new_session_weight: float
    seed: int = 2024
    _rng: random.Random = field(init=False, repr=False)

    def __post_init__(self) -> None:
        if min(self.ready_weight, self.new_session_weight) < 0 or not (
            self.ready_weight + self.new_session_weight
        ):
            raise ValueError("session admission weights require a positive non-negative pair")
        self._rng = random.Random(self.seed)

    def choose(
        self, snapshot: SessionSchedulerSnapshot
    ) -> SessionAdmissionCommand:
        has_ready, can_admit = snapshot.ready_count > 0, snapshot.can_admit
        if has_ready == can_admit:
            if not has_ready:
                return DeferSession("no_ready_or_admissible_session")
            threshold = self.ready_weight / (self.ready_weight + self.new_session_weight)
            return (
                DispatchReadySession()
                if self._rng.random() < threshold
                else AdmitSession(snapshot.pending_session.unit_id)
            )
        return (
            DispatchReadySession()
            if has_ready
            else AdmitSession(snapshot.pending_session.unit_id)
        )

    @staticmethod
    def next_session_due_ns(_pending: ConversationTraceRef) -> int:
        return 0


@dataclass(slots=True)
class FixedSessionArrivalRateAdmission:
    session_rate: float
    arrival: ArrivalKind = ArrivalKind.POISSON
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
        self, snapshot: SessionSchedulerSnapshot
    ) -> SessionAdmissionCommand:
        if snapshot.can_admit and snapshot.now_offset_ns >= self._next_due_ns:
            self._next_due_ns = self._arrivals.next_due_ns()
            return AdmitSession(snapshot.pending_session.unit_id)
        if snapshot.ready_count:
            return DispatchReadySession()
        return DeferSession("session_arrival_not_due")

    def next_session_due_ns(self, _pending: ConversationTraceRef) -> int:
        return self._next_due_ns


@dataclass(slots=True)
class HistoricalSessionArrivalAdmission:
    time_scale: float = 1.0
    _first_start_ns: int | None = field(default=None, init=False, repr=False)
    _last_start_ns: int | None = field(default=None, init=False, repr=False)
    _pending: tuple[str, int] | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.time_scale <= 0:
            raise ValueError("historical session time scale must be positive")

    def choose(
        self, snapshot: SessionSchedulerSnapshot
    ) -> SessionAdmissionCommand:
        pending = snapshot.pending_session
        due_ns = self._due_ns(pending) if pending else None
        if snapshot.can_admit and due_ns is not None and snapshot.now_offset_ns >= due_ns:
            self._pending = None
            return AdmitSession(pending.unit_id)
        if snapshot.ready_count:
            return DispatchReadySession()
        return DeferSession("historical_session_not_due")

    def next_session_due_ns(self, pending: ConversationTraceRef) -> int:
        return self._due_ns(pending)

    def _due_ns(self, session: ConversationTraceRef) -> int:
        if self._pending is not None and self._pending[0] == session.unit_id:
            return self._pending[1]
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
        due_ns = int((started_ns - self._first_start_ns) / self.time_scale)
        self._pending = (session.unit_id, due_ns)
        return due_ns


SessionAdmissionPolicy: TypeAlias = (
    WeightedReadyVsNewAdmission
    | FixedSessionArrivalRateAdmission
    | HistoricalSessionArrivalAdmission
)


@dataclass(slots=True)
class ReadySessionQueue:
    mode: ReadyDispatch
    seed: int
    _items: list[str] = field(default_factory=list, init=False, repr=False)
    _order: deque[str] = field(default_factory=deque, init=False, repr=False)
    _rng: random.Random = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self.mode = ReadyDispatch(self.mode)
        self._rng = random.Random(self.seed)

    def __bool__(self) -> bool:
        return bool(self._items)

    def __len__(self) -> int:
        return len(self._items)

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
        if self.mode is ReadyDispatch.FIFO:
            index = 0
        elif self.mode is ReadyDispatch.RANDOM:
            index = self._rng.randrange(len(self._items))
        else:
            while self._order[0] not in self._items:
                self._order.rotate(-1)
            selected = self._order[0]
            self._order.rotate(-1)
            index = self._items.index(selected)
        return self._items.pop(index)

    def take(self, session_id: str) -> str:
        if session_id not in self._items:
            raise ValueError(f"session is not ready: {session_id}")
        self._items.remove(session_id)
        return session_id

    def remove(self, session_id: str) -> None:
        if session_id in self._items:
            self._items.remove(session_id)
        if session_id in self._order:
            self._order.remove(session_id)


@dataclass(slots=True)
class SessionRequestRateController:
    request_rate: float
    arrival: ArrivalKind
    max_active_sessions: int
    max_in_flight: int
    think_time: ThinkTimePolicy
    context: RecordedContextPolicy | AppendActualOutputPolicy
    admission: SessionAdmissionPolicy
    error_policy: SessionErrorPolicy = field(default_factory=SessionErrorPolicy)
    ready_dispatch: ReadyDispatch = ReadyDispatch.ROUND_ROBIN
    burstiness: float = 1.0
    seed: int = 2024
    skip_first_turn: bool = False
    max_request_turns: int | None = None
    first_turn_state: object | None = None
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

    async def drive(self, engine, run_id, trial_id, cursor, state) -> None:
        from perf_benchmark.engine.session_rate import run_session_request_rate

        await run_session_request_rate(engine, run_id, trial_id, cursor, self, state)


@dataclass(slots=True)
class SessionRuntime:
    ref: ConversationTraceRef
    session_id: str
    end_ordinal: int
    next_ordinal: int = 0
    turns_completed: int = 0
    turn_failures: int = 0
    current_turn: Turn | None = None
    current_input: ChatInput | None = None
    current_request_id: str | None = None
    context_state: ContextState = field(default_factory=ContextState)


def prepare_session_runtime(
    ref,
    session_id: str,
    controller,
    first_turn: Turn | None = None,
) -> SessionRuntime:
    warmed = controller.first_turn_state is not None
    start = min(ref.turn_count, int(controller.skip_first_turn or warmed))
    end = ref.turn_count
    if controller.max_request_turns is not None:
        end = min(end, start + controller.max_request_turns)
    runtime = SessionRuntime(
        ref,
        session_id,
        end_ordinal=end,
        next_ordinal=start,
        context_state=ContextState(session_id=session_id, unit_id=ref.unit_id),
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
