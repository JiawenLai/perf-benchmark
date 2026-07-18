from __future__ import annotations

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


class SweepPlanner:
    def plan(
        self,
        *,
        run_id: str,
        workload: WorkloadConfig,
        sweep: SweepConfig | None,
        selected_count: int,
    ) -> tuple[TrialPlan, ...]:
        if selected_count < 0:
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

        required = (
            sweep.units_per_trial
            if sweep.trial_data_policy == "reuse"
            else sweep.units_per_trial * len(sweep.concurrencies)
        )
        if required > selected_count:
            raise ValueError(
                f"sweep requires {required} units but selection has "
                f"only {selected_count} selected units"
            )
        return tuple(
            TrialPlan(
                trial_id=f"{run_id}-trial-{index + 1:04d}",
                workload=workload.model_copy(
                    update={"concurrency": concurrency}
                ),
                rank_start=(
                    0
                    if sweep.trial_data_policy == "reuse"
                    else index * sweep.units_per_trial
                ),
                rank_count=sweep.units_per_trial,
            )
            for index, concurrency in enumerate(sweep.concurrencies)
        )
