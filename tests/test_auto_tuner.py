from __future__ import annotations

import pytest

from perf_benchmark.config import FixedConcurrencyConfig, SweepConfig
from perf_benchmark.planning.tuner import AdaptiveSweepPlanner, ConcurrencyAutoTuner


def test_auto_tuner_prunes_larger_points_and_bisects_capacity_boundary() -> None:
    tuner = ConcurrencyAutoTuner((1, 4, 8, 16))

    assert tuner.next_concurrency() == 1
    tuner.record(1, passed=True)
    assert tuner.next_concurrency() == 4
    tuner.record(4, passed=True)
    assert tuner.next_concurrency() == 8
    tuner.record(8, passed=False)
    assert tuner.next_concurrency() == 6
    tuner.record(6, passed=False)
    assert tuner.next_concurrency() == 5
    tuner.record(5, passed=True)

    assert tuner.next_concurrency() is None
    assert tuner.best_concurrency == 5
    assert tuner.tested == {1: True, 4: True, 5: True, 6: False, 8: False}


def test_auto_tuner_requires_ordered_unique_positive_seed_points() -> None:
    with pytest.raises(ValueError, match="increasing"):
        ConcurrencyAutoTuner((1, 4, 4))
    with pytest.raises(ValueError, match="positive"):
        ConcurrencyAutoTuner((0, 2))


def test_adaptive_sweep_allocates_reused_trial_ranges_for_inserted_points() -> None:
    planner = AdaptiveSweepPlanner(
        run_id="run",
        workload=FixedConcurrencyConfig(concurrency=1),
        sweep=SweepConfig(
            concurrencies=(1, 4, 8, 16),
            trial_data_policy="reuse",
            units_per_trial=10,
            auto_tune=True,
        ),
        selected_count=10,
    )

    observed = []
    for passed in (True, True, False, False, True):
        plan = planner.next_plan()
        observed.append(
            (plan.trial_id, plan.workload.concurrency, plan.rank_start, plan.rank_count)
        )
        planner.record(plan, passed=passed)

    assert observed == [
        ("run-trial-0001", 1, 0, 10),
        ("run-trial-0002", 4, 0, 10),
        ("run-trial-0003", 8, 0, 10),
        ("run-trial-0004", 6, 0, 10),
        ("run-trial-0005", 5, 0, 10),
    ]
    assert planner.next_plan() is None
    assert planner.best_concurrency == 5
