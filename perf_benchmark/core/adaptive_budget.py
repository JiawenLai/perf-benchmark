from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from perf_benchmark.core.models import (
    RepetitionAllocation,
    SearchMethod,
    TrialDataPolicy,
    WarmupKind,
)


@dataclass(frozen=True, slots=True)
class AdaptiveBudgetEnvelope:
    maximum_concurrency: int
    maximum_trials: int
    warmup_reserved: int
    measured_reserved: int

    @property
    def required_units(self) -> int:
        return self.warmup_reserved + self.measured_reserved

    @property
    def possible_concurrencies(self) -> range:
        return range(1, self.maximum_concurrency + 1)


@dataclass(frozen=True, slots=True)
class _PathBudget:
    points: int
    concurrency_sum: int
    maximum_concurrency: int
    warmup_sum: int

    def extend(self, other: "_PathBudget") -> "_PathBudget":
        return _PathBudget(
            self.points + other.points,
            self.concurrency_sum + other.concurrency_sum,
            max(self.maximum_concurrency, other.maximum_concurrency),
            self.warmup_sum + other.warmup_sum,
        )


def calculate_adaptive_budget(
    *,
    concurrencies: tuple[int, ...],
    method: SearchMethod,
    concurrency_tolerance: int,
    measured_count_multiplier: int,
    measured_allocation: TrialDataPolicy,
    warmup_kind: WarmupKind,
    warmup_count: int = 0,
    warmup_ratio: float | None = None,
    repetitions: int = 1,
    repetition_allocation: RepetitionAllocation = RepetitionAllocation.SAME_SELECTION,
) -> AdaptiveBudgetEnvelope:
    method = SearchMethod(method)
    measured_allocation = TrialDataPolicy(measured_allocation)
    warmup_kind = WarmupKind(warmup_kind)
    repetition_allocation = RepetitionAllocation(repetition_allocation)
    ratio = None if warmup_ratio is None else Fraction(str(warmup_ratio))
    if not concurrencies or any(value <= 0 for value in concurrencies):
        raise ValueError("adaptive concurrencies must be positive")
    if len(set(concurrencies)) != len(concurrencies):
        raise ValueError("adaptive concurrencies must be unique")
    if concurrency_tolerance <= 0:
        raise ValueError("adaptive concurrency tolerance must be positive")
    if measured_count_multiplier <= 0:
        raise ValueError("adaptive measured multiplier must be positive")
    if repetitions <= 0:
        raise ValueError("adaptive repetitions must be positive")

    def warmup_for(concurrency: int) -> int:
        if warmup_kind is WarmupKind.DISABLED:
            return 0
        if warmup_kind in {WarmupKind.REQUEST_COUNT, WarmupKind.FIRST_TURN}:
            return warmup_count
        assert ratio is not None
        return ceil_fraction(concurrency * measured_count_multiplier, ratio)

    def warmup_interval_sum(first: int, last: int) -> int:
        if first > last or warmup_kind is WarmupKind.DISABLED:
            return 0
        count = last - first + 1
        if warmup_kind in {WarmupKind.REQUEST_COUNT, WarmupKind.FIRST_TURN}:
            return count * warmup_count
        assert ratio is not None
        scaled = ratio * measured_count_multiplier
        return floor_sum(
            last,
            scaled.denominator,
            scaled.numerator,
            scaled.numerator + scaled.denominator - 1,
        ) - floor_sum(
            first - 1,
            scaled.denominator,
            scaled.numerator,
            scaled.numerator + scaled.denominator - 1,
        )

    def summarize(values: tuple[int, ...]) -> _PathBudget:
        return _PathBudget(
            len(values),
            sum(values),
            max(values, default=0),
            sum(warmup_for(value) for value in values),
        )

    paths = [summarize(concurrencies)]
    for index in range(1, len(concurrencies)):
        prefix = concurrencies[: index + 1]
        current = concurrencies[index]
        ordered = sorted(prefix)
        current_index = ordered.index(current)
        adjacent = []
        if current_index:
            adjacent.append((ordered[current_index - 1], current))
        if current_index + 1 < len(ordered):
            adjacent.append((current, ordered[current_index + 1]))
        for lower, upper in adjacent:
            if upper - lower <= concurrency_tolerance:
                refinement = _PathBudget(0, 0, 0, 0)
            elif method is SearchMethod.INTERPOLATED:
                refinement = _interpolated_refinement_budget(
                    lower,
                    upper,
                    concurrency_tolerance,
                    frozenset(prefix),
                    warmup_for,
                    warmup_interval_sum,
                )
            else:
                refinement = _binary_refinement_budget(
                    lower,
                    upper,
                    concurrency_tolerance,
                    frozenset(prefix),
                    warmup_for,
                    measured_count_multiplier,
                    measured_allocation,
                    repetitions,
                    repetition_allocation,
                )
            paths.append(summarize(prefix).extend(refinement))

    maximum_trials = max(path.points for path in paths)
    repetition_groups = (
        repetitions
        if repetition_allocation is RepetitionAllocation.DISJOINT_SELECTION
        else 1
    )
    warmup_reserved = max(
        (
            warmup_for(path.maximum_concurrency)
            if measured_allocation is TrialDataPolicy.REUSE
            else path.warmup_sum
        )
        * repetition_groups
        for path in paths
    )
    measured_reserved = max(
        (
            path.maximum_concurrency
            if measured_allocation is TrialDataPolicy.REUSE
            else path.concurrency_sum
        )
        * measured_count_multiplier
        for path in paths
    )
    if repetition_allocation is RepetitionAllocation.DISJOINT_SELECTION:
        measured_reserved *= repetitions
    return AdaptiveBudgetEnvelope(
        maximum_concurrency=max(concurrencies),
        maximum_trials=maximum_trials,
        warmup_reserved=warmup_reserved,
        measured_reserved=measured_reserved,
    )


def _interpolated_refinement_budget(
    lower: int,
    upper: int,
    tolerance: int,
    observed: frozenset[int],
    warmup_for,
    warmup_interval_sum,
) -> _PathBudget:
    first, last = lower + tolerance, upper - 1
    if first > last:
        return _PathBudget(0, 0, 0, 0)
    excluded = tuple(value for value in observed if first <= value <= last)
    count = last - first + 1 - len(excluded)
    concurrency_sum = (first + last) * (last - first + 1) // 2 - sum(excluded)
    warmup_sum = warmup_interval_sum(first, last) - sum(
        warmup_for(value) for value in excluded
    )
    maximum = next((value for value in range(last, first - 1, -1) if value not in observed), 0)
    return _PathBudget(count, concurrency_sum, maximum, warmup_sum)


def _binary_refinement_budget(
    lower: int,
    upper: int,
    tolerance: int,
    observed: frozenset[int],
    warmup_for,
    measured_multiplier: int,
    measured_allocation: TrialDataPolicy,
    repetitions: int,
    repetition_allocation: RepetitionAllocation,
) -> _PathBudget:
    if upper - lower <= tolerance:
        return _PathBudget(0, 0, 0, 0)
    middle = (lower + upper) // 2
    candidate = next(
        (
            value
            for distance in range(upper - lower)
            for value in (middle - distance, middle + distance)
            if lower < value < upper and value not in observed
        ),
        None,
    )
    if candidate is None:
        return _PathBudget(0, 0, 0, 0)
    next_observed = observed.union((candidate,))
    branches = (
        _binary_refinement_budget(
            lower,
            candidate,
            tolerance,
            next_observed,
            warmup_for,
            measured_multiplier,
            measured_allocation,
            repetitions,
            repetition_allocation,
        ),
        _binary_refinement_budget(
            candidate,
            upper,
            tolerance,
            next_observed,
            warmup_for,
            measured_multiplier,
            measured_allocation,
            repetitions,
            repetition_allocation,
        ),
    )
    candidate_budget = _PathBudget(1, candidate, candidate, warmup_for(candidate))
    return candidate_budget.extend(
        max(
            branches,
            key=lambda path: _path_required(
                path,
                measured_multiplier,
                measured_allocation,
                repetitions,
                repetition_allocation,
                warmup_for,
            ),
        )
    )


def _path_required(
    path: _PathBudget,
    measured_multiplier: int,
    measured_allocation: TrialDataPolicy,
    repetitions: int,
    repetition_allocation: RepetitionAllocation,
    warmup_for,
) -> int:
    point_reuse = measured_allocation is TrialDataPolicy.REUSE
    measured = (
        path.maximum_concurrency if point_reuse else path.concurrency_sum
    ) * measured_multiplier
    repetition_groups = (
        repetitions
        if repetition_allocation is RepetitionAllocation.DISJOINT_SELECTION
        else 1
    )
    warmup = (
        warmup_for(path.maximum_concurrency)
        if point_reuse and path.points
        else path.warmup_sum
    )
    return (warmup + measured) * repetition_groups


def floor_sum(n: int, modulus: int, multiplier: int, offset: int) -> int:
    result = 0
    while True:
        if multiplier >= modulus:
            result += (n - 1) * n * (multiplier // modulus) // 2
            multiplier %= modulus
        if offset >= modulus:
            result += n * (offset // modulus)
            offset %= modulus
        maximum = multiplier * n + offset
        if maximum < modulus:
            return result
        n = maximum // modulus
        offset = maximum % modulus
        multiplier, modulus = modulus, multiplier


def ceil_fraction(count: int, ratio: Fraction) -> int:
    return (count * ratio.numerator + ratio.denominator - 1) // ratio.denominator
