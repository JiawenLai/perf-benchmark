from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class FixedConcurrencyController:
    concurrency: int

    def __post_init__(self) -> None:
        if self.concurrency <= 0:
            raise ValueError("concurrency must be positive")

    def available_slots(self, in_flight: int) -> int:
        return max(0, self.concurrency - in_flight)

