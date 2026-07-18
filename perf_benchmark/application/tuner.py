from __future__ import annotations
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from perf_benchmark.application.sweep import TrialPlan
from perf_benchmark.config.models import FixedConcurrencyConfig, SweepConfig, TrialMetricCriterionConfig
OPS = MappingProxyType({
    "<=": lambda value, threshold: value <= threshold,
    ">=": lambda value, threshold: value >= threshold,
    "<": lambda value, threshold: value < threshold,
    ">": lambda value, threshold: value > threshold,
})

@dataclass(frozen=True, slots=True)
class TrialObservation:
    passed: bool
    values: Mapping[str, float]

class TuningSearch:
    def __init__(self, seeds, accepts, candidate) -> None:
        if not seeds or any(item <= 0 for item in seeds):
            raise ValueError("tuning seeds must be positive")
        if any(left >= right for left, right in zip(seeds, seeds[1:])):
            raise ValueError("tuning seeds must be strictly increasing")
        self.seeds = seeds
        self.accepts = accepts
        self.candidate = candidate
        self.observed: dict[int, TrialObservation] = {}
        self.pending: int | None = None
    @property
    def tested(self) -> dict[int, bool]:
        return {item: self.accepts(value) for item, value in sorted(self.observed.items())}
    @property
    def best_concurrency(self) -> int | None:
        return max((item for item, passed in self.tested.items() if passed), default=None)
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
        self.pending = next((item for item in self.seeds if item not in self.observed), None)
        return self.pending
    def record(self, concurrency: int, observation: TrialObservation) -> None:
        if concurrency != self.pending:
            raise ValueError("tuning result does not match pending concurrency")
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

def _sla_policy(_sweep, _criteria, _logic):
    return lambda observation: observation.passed, _midpoint

def _acc_policy(sweep, criteria, logic):
    if not criteria:
        raise ValueError("ACC search requires trial criteria")
    if logic not in {"all", "any"}:
        raise ValueError("ACC logic must be all or any")
    def accepts(observation):
        checks = [item.metric in observation.values and
                  OPS[item.operator](observation.values[item.metric], item.threshold)
                  for item in criteria]
        return (all if logic == "all" else any)(checks)
    def candidate(lower, upper, observed):
        if upper - lower <= sweep.acc_tolerance:
            return None
        estimates = []
        for item in criteria:
            low = observed[lower].values.get(item.metric)
            high = observed[upper].values.get(item.metric)
            if low is None or high is None or low == high:
                continue
            if OPS[item.operator](low, item.threshold) and not OPS[item.operator](high, item.threshold):
                fraction = (item.threshold - low) / (high - low)
                if math.isfinite(fraction):
                    estimates.append(round(lower + fraction * (upper - lower)))
        estimate = (min if logic == "all" else max)(estimates) if estimates else None
        if estimate is not None:
            estimate = max(lower + 1, min(upper - 1, estimate))
            if estimate not in observed:
                return estimate
        return _midpoint(lower, upper, observed, sweep.acc_tolerance)
    return accepts, candidate

TUNING_POLICIES = MappingProxyType({"sla": _sla_policy, "acc": _acc_policy})

class AdaptiveSweepPlanner:
    def __init__(self, *, run_id: str, workload: FixedConcurrencyConfig,
                 sweep: SweepConfig, selected_count: int,
                 criteria: Sequence[TrialMetricCriterionConfig] = (), logic: str = "all") -> None:
        if not sweep.auto_tune:
            raise ValueError("adaptive sweep requires auto_tune=true")
        if sweep.units_per_trial > selected_count:
            raise ValueError(f"adaptive sweep requires {sweep.units_per_trial} units but selection has only {selected_count}")
        try:
            policy = TUNING_POLICIES[sweep.stop_strategy]
        except KeyError as error:
            raise ValueError(f"unsupported tuning strategy: {sweep.stop_strategy}") from error
        accepts, candidate = policy(sweep, criteria, logic)
        self.run_id, self.workload = run_id, workload
        self.units_per_trial = sweep.units_per_trial
        self.search = TuningSearch(sweep.concurrencies, accepts, candidate)
        self.trial_index = 0
    @property
    def best_concurrency(self) -> int | None:
        return self.search.best_concurrency
    @property
    def tested(self) -> tuple[tuple[int, bool], ...]:
        return tuple(self.search.tested.items())
    def next_plan(self) -> TrialPlan | None:
        concurrency = self.search.next_concurrency()
        if concurrency is None:
            return None
        self.trial_index += 1
        return TrialPlan(
            f"{self.run_id}-trial-{self.trial_index:04d}",
            self.workload.model_copy(update={"concurrency": concurrency}),
            0,
            self.units_per_trial,
        )
    def record(self, plan, *, passed: bool, values=None) -> None:
        self.search.record(plan.workload.concurrency, TrialObservation(passed, values or {}))
