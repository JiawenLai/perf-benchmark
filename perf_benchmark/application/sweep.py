from __future__ import annotations
from collections.abc import Mapping
from dataclasses import dataclass
from perf_benchmark.config.models import FixedConcurrencyConfig, SweepConfig, WorkloadConfig
from perf_benchmark.core.models import TrialDataPolicy
@dataclass(frozen=True, slots=True)
class TrialPlan:
    trial_id: str
    workload: WorkloadConfig
    rank_start: int
    rank_count: int
    length_pair: tuple[int, int] | None = None
class SweepPlanner:
    def plan(
        self, *, run_id: str, workload: WorkloadConfig, sweep: SweepConfig | None,
        selected_count: int | Mapping[tuple[int, int], int],
    ) -> tuple[TrialPlan, ...]:
        is_mapping = isinstance(selected_count, Mapping)
        counts = selected_count.values() if is_mapping else (selected_count,)
        if any(value < 0 for value in counts):
            raise ValueError("selected_count must not be negative")
        if sweep is None:
            assert isinstance(selected_count, int)
            return (TrialPlan(f"{run_id}-trial-0001", workload, 0, selected_count),)
        if not isinstance(workload, FixedConcurrencyConfig):
            raise TypeError("sweep requires fixed-concurrency workload")
        required = sweep.required_selection_units
        plans = []
        for pair_index, pair in enumerate(sweep.length_pairs or (None,)):
            available = (
                selected_count[pair] if is_mapping else selected_count
            )
            if required > available:
                pair_label = ""
                if pair is not None:
                    pair_label = f" for length pair [{pair[0]}, {pair[1]}]"
                raise ValueError(
                    f"sweep requires {required} units{pair_label}, but selection has only "
                    f"{available} selected units; reduce sweep.units_per_trial, use "
                    "trial_data_policy='reuse', or provide more eligible dataset units"
                )
            disjoint_offset = 0
            trial_units = zip(sweep.concurrencies, sweep.trial_unit_counts)
            for concurrency_index, (concurrency, unit_count) in enumerate(trial_units):
                index = pair_index * len(sweep.concurrencies) + concurrency_index
                rank_start = (
                    0 if sweep.trial_data_policy is TrialDataPolicy.REUSE else disjoint_offset
                )
                plans.append(
                    TrialPlan(
                        f"{run_id}-trial-{index + 1:04d}",
                        workload.model_copy(update={"concurrency": concurrency}),
                        rank_start, unit_count, pair,
                    )
                )
                disjoint_offset += unit_count
        return tuple(plans)
