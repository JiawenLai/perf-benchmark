from __future__ import annotations

import pytest

from perf_benchmark.config import (
    FixedConcurrencyConfig,
    SweepConfig,
    TrialMetricCriterionConfig,
)
from perf_benchmark.application.tuner import AdaptiveSweepPlanner


def test_auto_tuner_requires_ordered_unique_positive_seed_points() -> None:
    for points, message in (((1, 4, 4), "unique"), ((0, 2), "greater than 0")):
        with pytest.raises(ValueError, match=message):
            SweepConfig(
                concurrencies=points,
                trial_data_policy="reuse",
                units_per_trial=1,
                auto_tune=True,
            )


def test_acc_tuner_interpolates_the_tightest_multi_metric_boundary() -> None:
    planner = AdaptiveSweepPlanner(
        run_id="acc",
        workload=FixedConcurrencyConfig(concurrency=1),
        sweep=SweepConfig(
            concurrencies=(1, 10, 20),
            trial_data_policy="reuse",
            units_per_trial=1,
            auto_tune=True,
            stop_strategy="acc",
        ),
        criteria=(
            TrialMetricCriterionConfig(
                metric="ttft_mean", operator="<=", threshold=100
            ),
            TrialMetricCriterionConfig(
                metric="tpot_mean", operator="<=", threshold=50
            ),
        ),
        selected_count=1,
    )

    for concurrency, values in (
        (1, {"ttft_mean": 40, "tpot_mean": 20}),
        (10, {"ttft_mean": 130, "tpot_mean": 80}),
        (6, {"ttft_mean": 90, "tpot_mean": 55}),
        (5, {"ttft_mean": 80, "tpot_mean": 45}),
    ):
        plan = planner.next_plan()
        assert plan.workload.concurrency == concurrency
        planner.record(plan, passed=False, values=values)
    assert planner.next_plan() is None
    assert planner.best_concurrency == 5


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
