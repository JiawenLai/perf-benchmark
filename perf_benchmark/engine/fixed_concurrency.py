from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class FixedConcurrencyController:
    concurrency: int
    duration_s: float | None = None

    def __post_init__(self) -> None:
        if self.concurrency <= 0:
            raise ValueError("concurrency must be positive")
        if self.duration_s is not None and self.duration_s <= 0:
            raise ValueError("duration must be positive")

    def available_slots(self, in_flight: int) -> int:
        return max(0, self.concurrency - in_flight)

    @property
    def duration_ns(self) -> int | None:
        return None if self.duration_s is None else int(self.duration_s * 1e9)
