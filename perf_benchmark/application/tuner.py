from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType

from perf_benchmark.application.sweep import TrialPlan
from perf_benchmark.config.models import (
    FixedConcurrencyConfig,
    SweepConfig,
    TrialMetricCriterionConfig,
)
from perf_benchmark.core.models import CriteriaLogic, SearchMethod, TrialDataPolicy
from perf_benchmark.results.quality import adjusted_threshold


@dataclass(frozen=True, slots=True)
class TrialObservation:
    capacity_passed: bool
    sweep_guard_passed: bool
    values: Mapping[str, float]

    @property
    def acceptable(self) -> bool:
        return self.capacity_passed and self.sweep_guard_passed


class CapacitySearch:
    def __init__(self, seeds, candidate) -> None:
        if not seeds or any(item <= 0 for item in seeds):
            raise ValueError("capacity search seeds must be positive")
        if any(left >= right for left, right in zip(seeds, seeds[1:])):
            raise ValueError("capacity search seeds must be strictly increasing")
        self.seeds = seeds
        self.candidate = candidate
        self.observed: dict[int, TrialObservation] = {}
        self.pending: int | None = None

    @property
    def tested(self) -> dict[int, bool]:
        return {
            concurrency: observation.acceptable
            for concurrency, observation in sorted(self.observed.items())
        }

    @property
    def maximum_acceptable_concurrency(self) -> int | None:
        return max(
            (concurrency for concurrency, passed in self.tested.items() if passed),
            default=None,
        )

    def next_concurrency(self) -> int | None:
        if self.pending is not None:
            return self.pending
        passing = [item for item, value in self.tested.items() if value]
        failing = [item for item, value in self.tested.items() if not value]
        if passing and failing:
            upper = min(failing)
            lower = max((item for item in passing if item < upper), default=None)
            if lower is not None:
                self.pending = self.candidate(lower, upper, self.observed)
            return self.pending
        if failing:
            return None
        guard_failures = [
            concurrency
            for concurrency, observation in self.observed.items()
            if not observation.sweep_guard_passed
        ]
        self.pending = next(
            (
                item
                for item in self.seeds
                if item not in self.observed
                and all(item < failed_at for failed_at in guard_failures)
            ),
            None,
        )
        return self.pending

    def record(self, concurrency: int, observation: TrialObservation) -> None:
        if concurrency != self.pending:
            raise ValueError("capacity result does not match pending concurrency")
        self.observed[concurrency] = observation
        self.pending = None


def _midpoint(lower, upper, observed, tolerance=1):
    if upper - lower <= tolerance:
        return None
    middle = (lower + upper) // 2
    for distance in range(upper - lower):
        for candidate in (middle - distance, middle + distance):
            if lower < candidate < upper and candidate not in observed:
                return candidate
    return None


def _binary_candidate(sweep, _criteria, _logic):
    return lambda lower, upper, observed: _midpoint(
        lower,
        upper,
        observed,
        sweep.concurrency_tolerance,
    )


def _interpolated_candidate(sweep, criteria, logic):
    if not criteria:
        raise ValueError("interpolated capacity search requires capacity criteria")
    logic = CriteriaLogic(logic)

    def candidate(lower, upper, observed):
        if upper - lower <= sweep.concurrency_tolerance:
            return None
        estimates = []
        for item in criteria:
            low = observed[lower].values.get(item.metric)
            high = observed[upper].values.get(item.metric)
            if low is None or high is None or low == high:
                continue
            threshold = adjusted_threshold(
                item.operator,
                item.threshold,
                sweep.threshold_tolerance_pct,
            )
            fraction = (threshold - low) / (high - low)
            if math.isfinite(fraction) and 0 <= fraction <= 1:
                estimates.append(round(lower + fraction * (upper - lower)))
        estimate = (min if logic is CriteriaLogic.ALL else max)(estimates) if estimates else None
        if estimate is not None:
            estimate = max(lower + 1, min(upper - 1, estimate))
            if estimate not in observed:
                return estimate
        return _midpoint(lower, upper, observed, sweep.concurrency_tolerance)

    return candidate


SEARCH_CANDIDATES = MappingProxyType(
    {
        SearchMethod.BINARY: _binary_candidate,
        SearchMethod.INTERPOLATED: _interpolated_candidate,
    }
)


class AdaptiveSweepPlanner:
    def __init__(
        self,
        *,
        run_id: str,
        workload: FixedConcurrencyConfig,
        sweep: SweepConfig,
        selected_count: int,
        capacity_criteria: Sequence[TrialMetricCriterionConfig] = (),
        capacity_logic: CriteriaLogic = CriteriaLogic.ALL,
    ) -> None:
        if not sweep.auto_tune:
            raise ValueError("adaptive sweep requires auto_tune=true")
        required_units = sweep.required_selection_units
        if required_units > selected_count:
            raise ValueError(
                f"adaptive sweep worst-case requires {required_units} selected units, but the "
                f"selection contains only {selected_count}; set sampling.count >= "
                f"{required_units} for first/random selection, provide more eligible dataset "
                "units, reduce sweep.units_per_trial/concurrencies, or use "
                "trial_data_policy='reuse'"
            )
        candidate = SEARCH_CANDIDATES[sweep.search_method](
            sweep,
            capacity_criteria,
            capacity_logic,
        )
        self.run_id = run_id
        self.workload = workload
        self.sweep = sweep
        self.search = CapacitySearch(sweep.concurrencies, candidate)
        self.trial_index = 0
        self.next_rank_start = 0

    @property
    def maximum_acceptable_concurrency(self) -> int | None:
        return self.search.maximum_acceptable_concurrency

    @property
    def tested(self) -> tuple[tuple[int, bool], ...]:
        return tuple(self.search.tested.items())

    def next_plan(self) -> TrialPlan | None:
        concurrency = self.search.next_concurrency()
        if concurrency is None:
            return None
        self.trial_index += 1
        unit_count = self.sweep.units_for_concurrency(concurrency)
        disjoint = self.sweep.trial_data_policy is TrialDataPolicy.DISJOINT
        rank_start = self.next_rank_start if disjoint else 0
        self.next_rank_start += unit_count if disjoint else 0
        return TrialPlan(
            f"{self.run_id}-trial-{self.trial_index:04d}",
            self.workload.model_copy(update={"concurrency": concurrency}),
            rank_start,
            unit_count,
        )

    def record(
        self,
        plan,
        *,
        capacity_passed: bool,
        sweep_guard_passed: bool = True,
        values=None,
    ) -> None:
        self.search.record(
            plan.workload.concurrency,
            TrialObservation(
                capacity_passed,
                sweep_guard_passed,
                values or {},
            ),
        )
