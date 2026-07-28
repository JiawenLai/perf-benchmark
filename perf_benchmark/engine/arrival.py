from __future__ import annotations
import random
from dataclasses import dataclass, field
from datetime import timezone
from enum import Enum, auto
from perf_benchmark.core.models import ArrivalKind, IndependentRequest
from perf_benchmark.engine.admission import AlwaysAdmit


_NANOSECONDS_PER_SECOND = 1_000_000_000


@dataclass(frozen=True, slots=True)
class SchedulerSnapshot:
    now_offset_ns: int
    in_flight: int
    source_exhausted: bool
    pending: IndependentRequest | None


@dataclass(frozen=True, slots=True)
class DispatchAvailable:
    limit: int
    deadline_offset_ns: int | None = None


@dataclass(frozen=True, slots=True)
class SchedulePending:
    due_offset_ns: int
    max_in_flight: int
    expire_if_full: bool


class ControlCommand(Enum):
    LOAD_NEXT = auto()
    WAIT = auto()
    STOP = auto()


@dataclass(frozen=True, slots=True)
class FixedConcurrencyController:
    concurrency: int
    duration_s: float | None = None
    admission: object = field(default_factory=AlwaysAdmit)

    def __post_init__(self) -> None:
        if self.concurrency <= 0:
            raise ValueError("concurrency must be positive")
        if self.duration_s is not None and self.duration_s <= 0:
            raise ValueError("duration must be positive")

    def decide(self, snapshot: SchedulerSnapshot):
        deadline = None if self.duration_s is None else int(self.duration_s * 1e9)
        if deadline is not None and snapshot.now_offset_ns >= deadline:
            return ControlCommand.STOP
        capacity = max(0, self.concurrency - snapshot.in_flight)
        if capacity and (snapshot.pending is not None or not snapshot.source_exhausted):
            return DispatchAvailable(capacity, deadline)
        return ControlCommand.WAIT if snapshot.in_flight else ControlCommand.STOP


@dataclass(slots=True)
class RequestRateArrival:
    request_rate: float
    arrival: ArrivalKind = ArrivalKind.POISSON
    burstiness: float = 1.0
    seed: int = 2024
    _next_due_ns: int = field(default=0, init=False)
    _rng: random.Random = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self.arrival = ArrivalKind(self.arrival)
        if self.request_rate <= 0:
            raise ValueError("request rate must be positive")
        if self.request_rate > _NANOSECONDS_PER_SECOND:
            raise ValueError("request rate exceeds nanosecond timer resolution")
        if self.burstiness <= 0:
            raise ValueError("burstiness must be positive")
        self._rng = random.Random(self.seed)

    def next_due_ns(self) -> int:
        due = self._next_due_ns
        if self.arrival is ArrivalKind.DETERMINISTIC:
            interval = 1 / self.request_rate
        elif self.arrival is ArrivalKind.POISSON:
            interval = self._rng.expovariate(self.request_rate)
        else:
            interval = self._rng.gammavariate(
                self.burstiness,
                1 / (self.request_rate * self.burstiness),
            )
        self._next_due_ns += int(interval * 1e9)
        return due


@dataclass(slots=True)
class RequestRateController:
    request_rate: float
    max_in_flight: int
    arrival: ArrivalKind = ArrivalKind.POISSON
    burstiness: float = 1.0
    seed: int = 2024
    duration_s: float | None = None
    admission: object = field(default_factory=AlwaysAdmit)
    unmet_permits: int = field(default=0, init=False)
    _arrivals: RequestRateArrival = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self.arrival = ArrivalKind(self.arrival)
        if self.request_rate <= 0 or self.max_in_flight <= 0:
            raise ValueError("request rate and max_in_flight must be positive")
        if self.burstiness <= 0:
            raise ValueError("burstiness must be positive")
        if self.duration_s is not None and self.duration_s <= 0:
            raise ValueError("duration_s must be positive")
        self._arrivals = RequestRateArrival(
            self.request_rate,
            self.arrival,
            self.burstiness,
            self.seed,
        )

    def next_due_ns(self) -> int:
        return self._arrivals.next_due_ns()

    def decide(self, snapshot: SchedulerSnapshot):
        if snapshot.pending is None:
            return ControlCommand.STOP if snapshot.source_exhausted else ControlCommand.LOAD_NEXT
        due = self.next_due_ns()
        deadline = None if self.duration_s is None else int(self.duration_s * 1e9)
        if deadline is not None and due > deadline:
            return ControlCommand.STOP
        return SchedulePending(due, self.max_in_flight, True)


@dataclass(slots=True)
class HistoricalReplayController:
    time_scale: float
    max_in_flight: int
    admission: object = field(default_factory=AlwaysAdmit)
    _first_created_ns: int | None = field(default=None, init=False)

    def __post_init__(self) -> None:
        if self.time_scale <= 0 or self.max_in_flight <= 0:
            raise ValueError("time_scale and max_in_flight must be positive")

    def decide(self, snapshot: SchedulerSnapshot):
        if snapshot.pending is None:
            return ControlCommand.STOP if snapshot.source_exhausted else ControlCommand.LOAD_NEXT
        created_at = snapshot.pending.request.historical_created_at
        if created_at is not None and created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        created_ns = None if created_at is None else int(created_at.timestamp() * 1e9)
        if created_ns is None:
            raise ValueError(
                f"historical replay request has no created time: {snapshot.pending.unit_id}"
            )
        if self._first_created_ns is None:
            self._first_created_ns = created_ns
        if created_ns < self._first_created_ns:
            raise ValueError("historical replay input is not time ordered")
        return SchedulePending(
            int((created_ns - self._first_created_ns) / self.time_scale),
            self.max_in_flight,
            False,
        )
