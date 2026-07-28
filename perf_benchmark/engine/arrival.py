from __future__ import annotations
import random
from dataclasses import dataclass, field
from perf_benchmark.core.models import ArrivalKind


_NANOSECONDS_PER_SECOND = 1_000_000_000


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
