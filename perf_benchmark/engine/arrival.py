from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import datetime, timezone

from perf_benchmark.core.models import IndependentRequest


@dataclass(slots=True)
class RequestRateController:
    request_rate: float
    max_in_flight: int
    arrival: str = "poisson"
    burstiness: float = 1.0
    seed: int = 2024
    duration_s: float | None = None
    unmet_permits: int = field(default=0, init=False)
    _next_due_ns: int = field(default=0, init=False)
    _rng: random.Random = field(init=False, repr=False)

    def __post_init__(self) -> None:
        if self.request_rate <= 0 or self.max_in_flight <= 0:
            raise ValueError("request rate and max_in_flight must be positive")
        if self.arrival not in {"deterministic", "poisson", "gamma"}:
            raise ValueError(f"unsupported arrival distribution: {self.arrival}")
        if self.burstiness <= 0:
            raise ValueError("burstiness must be positive")
        if self.duration_s is not None and self.duration_s <= 0:
            raise ValueError("duration_s must be positive")
        self._rng = random.Random(self.seed)

    def next_due_ns(self) -> int:
        due = self._next_due_ns
        if self.arrival == "deterministic":
            interval = 1 / self.request_rate
        elif self.arrival == "poisson":
            interval = self._rng.expovariate(self.request_rate)
        else:
            interval = self._rng.gammavariate(
                self.burstiness,
                1 / (self.request_rate * self.burstiness),
            )
        self._next_due_ns += int(interval * 1e9)
        return due

    @property
    def duration_ns(self) -> int | None:
        return None if self.duration_s is None else int(self.duration_s * 1e9)


@dataclass(slots=True)
class HistoricalReplayController:
    time_scale: float
    max_in_flight: int
    _first_created_ns: int | None = field(default=None, init=False)

    def __post_init__(self) -> None:
        if self.time_scale <= 0 or self.max_in_flight <= 0:
            raise ValueError("time_scale and max_in_flight must be positive")

    def due_offset_ns(self, unit: IndependentRequest) -> int:
        created_ns = _datetime_to_ns(unit.request.historical_created_at)
        if created_ns is None:
            raise ValueError(
                f"historical replay request has no created time: {unit.unit_id}"
            )
        if self._first_created_ns is None:
            self._first_created_ns = created_ns
        if created_ns < self._first_created_ns:
            raise ValueError("historical replay input is not time ordered")
        return int((created_ns - self._first_created_ns) / self.time_scale)


def _datetime_to_ns(value: datetime | None) -> int | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return int(value.timestamp() * 1_000_000_000)
