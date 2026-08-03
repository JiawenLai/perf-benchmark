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


def calculate_adaptive_budget(
    *,
    concurrencies: tuple[int, ...],
    search_method: SearchMethod,
    concurrency_tolerance: int,
    measured_count_multiplier: int,
    measured_allocation: TrialDataPolicy,
    warmup_kind: WarmupKind,
    warmup_count: int = 0,
    warmup_ratio: float | None = None,
    repetitions: int = 1,
    repetition_allocation: RepetitionAllocation = RepetitionAllocation.SAME_SELECTION,
) -> AdaptiveBudgetEnvelope:
    search_method = SearchMethod(search_method)
    measured_allocation = TrialDataPolicy(measured_allocation)
    warmup_kind = WarmupKind(warmup_kind)
    repetition_allocation = RepetitionAllocation(repetition_allocation)
    ratio = None if warmup_ratio is None else Fraction(str(warmup_ratio))
    if repetitions <= 0:
        raise ValueError("adaptive repetitions must be positive")
    def warmup_for(concurrency: int) -> int:
        if warmup_kind is WarmupKind.DISABLED:
            return 0
        if warmup_kind in {WarmupKind.REQUEST_COUNT, WarmupKind.FIRST_TURN}:
            return warmup_count
        assert ratio is not None
        return ceil_fraction(concurrency * measured_count_multiplier, ratio)

    maximum_concurrency = concurrencies[-1]
    if search_method is SearchMethod.INTERPOLATED:
        maximum_trials = maximum_concurrency
        concurrency_sum = maximum_concurrency * (maximum_concurrency + 1) // 2
        if warmup_kind is WarmupKind.REQUEST_RATIO:
            assert ratio is not None
            scaled_ratio = ratio * measured_count_multiplier
            warmup_reserved = floor_sum(
                maximum_concurrency,
                scaled_ratio.denominator,
                scaled_ratio.numerator,
                scaled_ratio.numerator + scaled_ratio.denominator - 1,
            )
        else:
            warmup_reserved = maximum_concurrency * warmup_count
    else:
        maximum_trials = len(concurrencies)
        concurrency_sum = sum(concurrencies)
        warmup_reserved = sum(warmup_for(value) for value in concurrencies)
        prefix_sum = concurrencies[0]
        prefix_warmup = warmup_for(concurrencies[0])
        for index in range(1, len(concurrencies)):
            lower, upper = concurrencies[index - 1], concurrencies[index]
            prefix_sum += upper
            prefix_warmup += warmup_for(upper)
            depth = refinement_sum = refinement_warmup = 0
            while upper - lower > concurrency_tolerance:
                candidate = (lower + upper) // 2
                depth += 1
                refinement_sum += candidate
                refinement_warmup += warmup_for(candidate)
                lower = candidate
            maximum_trials = max(maximum_trials, index + 1 + depth)
            concurrency_sum = max(concurrency_sum, prefix_sum + refinement_sum)
            warmup_reserved = max(
                warmup_reserved,
                prefix_warmup + refinement_warmup,
            )

    warmup_reserved *= repetitions
    measured_reserved = (
        maximum_concurrency * measured_count_multiplier
        if measured_allocation is TrialDataPolicy.REUSE
        else concurrency_sum * measured_count_multiplier
    )
    if (
        measured_allocation is TrialDataPolicy.DISJOINT
        and repetition_allocation is RepetitionAllocation.DISJOINT_SELECTION
    ):
        measured_reserved *= repetitions
    return AdaptiveBudgetEnvelope(
        maximum_concurrency=maximum_concurrency,
        maximum_trials=maximum_trials,
        warmup_reserved=warmup_reserved,
        measured_reserved=measured_reserved,
    )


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
