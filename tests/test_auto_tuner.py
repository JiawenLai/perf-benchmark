from __future__ import annotations

import pytest

from perf_benchmark.application.tuner import AdaptiveSweepPlanner
from perf_benchmark.config import FixedConcurrencyConfig, SweepConfig, TrialMetricCriterionConfig


def test_capacity_search_requires_ordered_unique_positive_seed_points() -> None:
    for points, message in (((1, 4, 4), "unique"), ((0, 2), "greater than 0")):
        with pytest.raises(ValueError, match=message):
            SweepConfig(
                concurrencies=points,
                trial_data_policy="reuse",
                units_per_trial=1,
                auto_tune=True,
            )


def test_interpolated_search_uses_tightest_multi_metric_boundary() -> None:
    criteria = (
        TrialMetricCriterionConfig(metric="ttft_mean", operator="<=", threshold=100),
        TrialMetricCriterionConfig(metric="tpot_mean", operator="<=", threshold=50),
    )
    planner = AdaptiveSweepPlanner(
        run_id="interpolated",
        workload=FixedConcurrencyConfig(concurrency=1),
        sweep=SweepConfig(
            concurrencies=(1, 10, 20),
            trial_data_policy="reuse",
            units_per_trial=1,
            auto_tune=True,
            search_method="interpolated",
        ),
        capacity_criteria=criteria,
        selected_count=1,
    )
    for concurrency, passed, values in (
        (1, True, {"ttft_mean": 40, "tpot_mean": 20}),
        (10, False, {"ttft_mean": 130, "tpot_mean": 80}),
        (6, False, {"ttft_mean": 90, "tpot_mean": 55}),
        (5, True, {"ttft_mean": 80, "tpot_mean": 45}),
    ):
        plan = planner.next_plan()
        assert plan.workload.concurrency == concurrency
        planner.record(plan, capacity_passed=passed, values=values)
    assert planner.next_plan() is None
    assert planner.maximum_acceptable_concurrency == 5


def test_threshold_tolerance_applies_in_both_health_directions() -> None:
    planner = AdaptiveSweepPlanner(
        run_id="tolerance",
        workload=FixedConcurrencyConfig(concurrency=1),
        sweep=SweepConfig(
            concurrencies=(1, 2),
            trial_data_policy="reuse",
            units_per_trial=1,
            auto_tune=True,
            threshold_tolerance_pct=5,
        ),
        capacity_criteria=(
            TrialMetricCriterionConfig(metric="ttft_mean", operator="<=", threshold=100),
            TrialMetricCriterionConfig(
                metric="decode_throughput_mean", operator=">=", threshold=50
            ),
        ),
        selected_count=1,
    )
    for concurrency, passed, values in (
        (1, True, {"ttft_mean": 104, "decode_throughput_mean": 48}),
        (2, False, {"ttft_mean": 106, "decode_throughput_mean": 47}),
    ):
        plan = planner.next_plan()
        assert plan.workload.concurrency == concurrency
        planner.record(plan, capacity_passed=passed, values=values)
    assert planner.next_plan() is None
    assert planner.maximum_acceptable_concurrency == 1
    assert planner.tested == ((1, True), (2, False))


def test_sweep_guard_prunes_larger_seed_points() -> None:
    planner = AdaptiveSweepPlanner(
        run_id="guard",
        workload=FixedConcurrencyConfig(concurrency=1),
        sweep=SweepConfig(
            concurrencies=(10, 20, 30, 40),
            trial_data_policy="reuse",
            units_per_trial=1,
            auto_tune=True,
        ),
        capacity_criteria=(
            TrialMetricCriterionConfig(metric="ttft_mean", operator="<=", threshold=5000),
        ),
        selected_count=1,
    )
    for concurrency, guard_passed in ((10, True), (20, True), (30, False)):
        plan = planner.next_plan()
        assert plan.workload.concurrency == concurrency
        planner.record(plan, capacity_passed=True, sweep_guard_passed=guard_passed)
    while (plan := planner.next_plan()) is not None:
        assert plan.workload.concurrency < 30
        planner.record(plan, capacity_passed=True, sweep_guard_passed=False)
    assert planner.next_plan() is None
    assert planner.maximum_acceptable_concurrency == 20
    assert 40 not in dict(planner.tested)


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
        capacity_criteria=(
            TrialMetricCriterionConfig(metric="ttft_mean", operator="<=", threshold=100),
        ),
        selected_count=10,
    )
    observed = []
    for passed in (True, True, False, False, True):
        plan = planner.next_plan()
        observed.append((plan.trial_id, plan.workload.concurrency, plan.rank_start, plan.rank_count))
        planner.record(plan, capacity_passed=passed)
    assert observed == [
        ("run-trial-0001", 1, 0, 10),
        ("run-trial-0002", 4, 0, 10),
        ("run-trial-0003", 8, 0, 10),
        ("run-trial-0004", 6, 0, 10),
        ("run-trial-0005", 5, 0, 10),
    ]
    assert planner.next_plan() is None
    assert planner.maximum_acceptable_concurrency == 5
