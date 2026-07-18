from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from perf_benchmark.config.models import (
    FixedConcurrencyConfig,
    SweepConfig,
    WorkloadConfig,
)


@dataclass(frozen=True, slots=True)
class TrialPlan:
    trial_id: str
    workload: WorkloadConfig
    rank_start: int
    rank_count: int
    length_pair: tuple[int, int] | None = None


class SweepPlanner:
    def plan(
        self,
        *,
        run_id: str,
        workload: WorkloadConfig,
        sweep: SweepConfig | None,
        selected_count: int | Mapping[tuple[int, int], int],
    ) -> tuple[TrialPlan, ...]:
        if isinstance(selected_count, Mapping):
            if any(value < 0 for value in selected_count.values()):
                raise ValueError("selected_count must not be negative")
        elif selected_count < 0:
            raise ValueError("selected_count must not be negative")
        if sweep is None:
            return (
                TrialPlan(
                    f"{run_id}-trial-0001",
                    workload,
                    0,
                    selected_count,
                ),
            )
        if not isinstance(workload, FixedConcurrencyConfig):
            raise TypeError("sweep requires fixed-concurrency workload")

        pairs = sweep.length_pairs or (None,)
        plans: list[TrialPlan] = []
        for pair_index, pair in enumerate(pairs):
            available = selected_count[pair] if isinstance(selected_count, Mapping) else selected_count
            required = sweep.units_per_trial if sweep.trial_data_policy == "reuse" else sweep.units_per_trial * len(sweep.concurrencies)
            if required > available:
                raise ValueError(f"sweep requires {required} units but selection has only {available} selected units")
            for concurrency_index, concurrency in enumerate(sweep.concurrencies):
                index = pair_index * len(sweep.concurrencies) + concurrency_index
                plans.append(TrialPlan(
                    trial_id=f"{run_id}-trial-{index + 1:04d}",
                    workload=workload.model_copy(update={"concurrency": concurrency}),
                    rank_start=(0 if sweep.trial_data_policy == "reuse" else concurrency_index * sweep.units_per_trial),
                    rank_count=sweep.units_per_trial,
                    length_pair=pair,
                ))
        return tuple(plans)
