from __future__ import annotations
from dataclasses import dataclass, field
from perf_benchmark.core.models import ArrivalKind
from perf_benchmark.scheduling.randomness import SchedulingRandomness


_NANOSECONDS_PER_SECOND = 1_000_000_000


@dataclass(slots=True)
class RequestRateArrival:
    request_rate: float
    arrival: ArrivalKind = ArrivalKind.POISSON
    burstiness: float = 1.0
    randomness: SchedulingRandomness | None = None
    random_domain: str = "arrival"
    _next_due_ns: int = field(default=0, init=False)
    _event_ordinal: int = field(default=0, init=False, repr=False)

    def __post_init__(self) -> None:
        self.arrival = ArrivalKind(self.arrival)
        if self.request_rate <= 0:
            raise ValueError("request rate must be positive")
        if self.request_rate > _NANOSECONDS_PER_SECOND:
            raise ValueError("request rate exceeds nanosecond timer resolution")
        if self.burstiness <= 0:
            raise ValueError("burstiness must be positive")

    @property
    def stochastic(self) -> bool:
        return self.arrival is not ArrivalKind.DETERMINISTIC

    def bind_randomness(self, randomness: SchedulingRandomness) -> None:
        self.randomness = randomness

    def _rng(self):
        if self.randomness is None:
            raise RuntimeError("stochastic arrival requires scheduling randomness")
        rng = self.randomness.rng(self.random_domain, self._event_ordinal)
        self._event_ordinal += 1
        return rng

    def next_due_ns(self) -> int:
        due = self._next_due_ns
        if self.arrival is ArrivalKind.DETERMINISTIC:
            interval = 1 / self.request_rate
        elif self.arrival is ArrivalKind.POISSON:
            interval = self._rng().expovariate(self.request_rate)
        else:
            interval = self._rng().gammavariate(
                self.burstiness,
                1 / (self.request_rate * self.burstiness),
            )
        self._next_due_ns += int(interval * 1e9)
        return due
