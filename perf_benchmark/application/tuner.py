from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import NamedTuple

from perf_benchmark.core.models import SearchMethod


@dataclass(frozen=True, slots=True)
class TrialObservation:
    slo_passed: bool
    stop_passed: bool
    values: Mapping[str, float]
    qualified: bool = True
    hard_failure: str | None = None

    @property
    def acceptable(self) -> bool | None:
        if not self.qualified:
            return None
        return self.slo_passed


CapacitySearchSnapshot = NamedTuple(
    "CapacitySearchSnapshot",
    [("tested", tuple[tuple[int, bool | None], ...]),
     ("maximum_acceptable_concurrency", int | None),
     ("bracket", tuple[int, int] | None),
     ("diagnostic", str | None)],
)


class AdaptiveSloSearch:
    """Deterministic seed-prefix and bracket refinement state machine."""

    def __init__(self, seeds, *, method="interpolated", concurrency_tolerance=1, criteria=(), stop=None):
        if not seeds or any(not isinstance(item, int) or isinstance(item, bool) or item <= 0 for item in seeds):
            raise ValueError("adaptive SLO seeds must be positive integers")
        if len(set(seeds)) != len(seeds):
            raise ValueError("adaptive SLO seeds must be unique")
        if concurrency_tolerance <= 0:
            raise ValueError("concurrency tolerance must be positive")
        self.seeds = tuple(seeds)
        self.method = SearchMethod(method)
        self.concurrency_tolerance = concurrency_tolerance
        self.criteria = tuple(criteria)
        self.stop = tuple(stop or ())
        self.observed: dict[int, TrialObservation] = {}
        self.pending: int | None = None
        self._bracket: tuple[int, int] | None = None
        self._diagnostic: str | None = None

    @property
    def bracket(self):
        return self._bracket

    @property
    def maximum_acceptable_concurrency(self) -> int | None:
        return max(
            (item for item, value in self.observed.items() if value.acceptable is True),
            default=None,
        )

    def next_concurrency(self) -> int | None:
        if self.pending is not None or self._diagnostic is not None:
            return self.pending
        if self._bracket is not None:
            lower, upper = self._bracket
            if upper - lower <= self.concurrency_tolerance:
                self._diagnostic = "bracket_complete"
                return None
            self.pending = self._candidate(lower, upper)
            return self.pending
        self.pending = next((item for item in self.seeds if item not in self.observed), None)
        if self.pending is None:
            self._diagnostic = (
                "no_bracket:adjust the declared concurrency range or add a seed that crosses the SLO"
            )
            return None
        return self.pending

    def record(self, concurrency: int, observation: TrialObservation) -> None:
        if concurrency != self.pending:
            raise ValueError("adaptive SLO result does not match pending concurrency")
        self.observed[concurrency] = observation
        self.pending = None
        if observation.hard_failure is not None:
            self._diagnostic = f"hard_failure:{observation.hard_failure}"
            return
        if not observation.qualified:
            self._diagnostic = "hard_failure:unqualified_projection"
            return
        passing = sorted(item for item, value in self.observed.items() if value.acceptable is True)
        failing = sorted(item for item, value in self.observed.items() if value.acceptable is False)
        if passing and failing:
            upper = min(failing)
            lower = max((item for item in passing if item < upper), default=None)
            if lower is not None:
                self._bracket = (lower, upper)
                return
        if self._bracket is None and observation.stop_passed:
            self._diagnostic = "no_bracket:stop_criterion"

    def snapshot(self) -> CapacitySearchSnapshot:
        return CapacitySearchSnapshot(
            tuple((item, value.acceptable) for item, value in self.observed.items()),
            max((item for item, value in self.observed.items() if value.acceptable is True), default=None),
            self._bracket,
            self._diagnostic,
        )

    def _candidate(self, lower: int, upper: int) -> int | None:
        if self.method is SearchMethod.INTERPOLATED:
            estimates: list[int] = []
            for criterion in self.criteria:
                low = _criterion_value(self.observed[lower].values, criterion)
                high = _criterion_value(self.observed[upper].values, criterion)
                if low is None or high is None or low == high:
                    continue
                fraction = (criterion.threshold - low) / (high - low)
                if math.isfinite(fraction) and 0 <= fraction <= 1:
                    estimates.append(round(lower + fraction * (upper - lower)))
            if estimates:
                estimate = max(lower + 1, min(upper - 1, min(estimates)))
                if estimate not in self.observed:
                    return estimate
        return _midpoint(lower, upper, self.observed, self.concurrency_tolerance)


def _criterion_value(values: Mapping[str, float], criterion) -> float | None:
    return values.get(f"{criterion.metric}.{criterion.statistic}")


def _midpoint(lower, upper, observed, tolerance=1):
    if upper - lower <= tolerance:
        return None
    middle = (lower + upper) // 2
    for distance in range(upper - lower):
        for candidate in (middle - distance, middle + distance):
            if lower < candidate < upper and candidate not in observed:
                return candidate
    return None
