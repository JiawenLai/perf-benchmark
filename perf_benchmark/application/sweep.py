from __future__ import annotations
from collections.abc import Mapping
from dataclasses import dataclass
from perf_benchmark.config.models import FixedConcurrencyConfig, SweepConfig, WorkloadConfig

@dataclass(frozen=True, slots=True)
class TrialPlan:
    trial_id: str
    workload: WorkloadConfig
    rank_start: int
    rank_count: int
    length_pair: tuple[int, int] | None = None

class SweepPlanner:
    def plan(self, *, run_id: str, workload: WorkloadConfig, sweep: SweepConfig | None,
             selected_count: int | Mapping[tuple[int, int], int]) -> tuple[TrialPlan, ...]:
        counts = selected_count.values() if isinstance(selected_count, Mapping) else (selected_count,)
        if any(value < 0 for value in counts):
            raise ValueError("selected_count must not be negative")
        if sweep is None:
            assert isinstance(selected_count, int)
            return (TrialPlan(f"{run_id}-trial-0001", workload, 0, selected_count),)
        if not isinstance(workload, FixedConcurrencyConfig):
            raise TypeError("sweep requires fixed-concurrency workload")
        required = sweep.units_per_trial * (
            1 if sweep.trial_data_policy == "reuse" else len(sweep.concurrencies)
        )
        plans = []
        for pair_index, pair in enumerate(sweep.length_pairs or (None,)):
            available = selected_count[pair] if isinstance(selected_count, Mapping) else selected_count
            if required > available:
                raise ValueError(f"sweep requires {required} units but selection has only {available} selected units")
            for concurrency_index, concurrency in enumerate(sweep.concurrencies):
                index = pair_index * len(sweep.concurrencies) + concurrency_index
                plans.append(TrialPlan(
                    f"{run_id}-trial-{index + 1:04d}",
                    workload.model_copy(update={"concurrency": concurrency}),
                    0 if sweep.trial_data_policy == "reuse" else concurrency_index * sweep.units_per_trial,
                    sweep.units_per_trial, pair,
                ))
        return tuple(plans)
