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
        observed.append(
            (plan.trial_id, plan.workload.concurrency, plan.rank_start, plan.rank_count)
        )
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


def test_adaptive_sweep_interpolates_units_for_inserted_concurrency() -> None:
    planner = AdaptiveSweepPlanner(
        run_id="variable-units",
        workload=FixedConcurrencyConfig(concurrency=1),
        sweep=SweepConfig(
            concurrencies=(1, 8, 16),
            trial_data_policy="reuse",
            units_per_trial=(10, 80, 160),
            auto_tune=True,
        ),
        capacity_criteria=(
            TrialMetricCriterionConfig(metric="ttft_mean", operator="<=", threshold=100),
        ),
        selected_count=160,
    )

    observed = []
    for passed in (True, False, True, False):
        plan = planner.next_plan()
        observed.append((plan.workload.concurrency, plan.rank_start, plan.rank_count))
        planner.record(plan, capacity_passed=passed)

    assert observed == [(1, 0, 10), (8, 0, 80), (4, 0, 40), (6, 0, 60)]


def test_adaptive_disjoint_sweep_allocates_each_trial_a_new_contiguous_range() -> None:
    planner = AdaptiveSweepPlanner(
        run_id="disjoint-variable-units",
        workload=FixedConcurrencyConfig(concurrency=1),
        sweep=SweepConfig(
            concurrencies=(1, 2, 4, 8, 16),
            trial_data_policy="disjoint",
            units_per_trial=(10, 20, 40, 80, 160),
            auto_tune=True,
        ),
        capacity_criteria=(
            TrialMetricCriterionConfig(metric="ttft_mean", operator="<=", threshold=100),
        ),
        selected_count=720,
    )

    observed = []
    for passed in (True, True, True, True, False, False, True, False):
        plan = planner.next_plan()
        observed.append((plan.workload.concurrency, plan.rank_start, plan.rank_count))
        planner.record(plan, capacity_passed=passed)

    assert observed == [
        (1, 0, 10),
        (2, 10, 20),
        (4, 30, 40),
        (8, 70, 80),
        (16, 150, 160),
        (12, 310, 120),
        (10, 430, 100),
        (11, 530, 110),
    ]
    ranges = [(start, start + count) for _, start, count in observed]
    assert all(
        left_end <= right_start or right_end <= left_start
        for index, (left_start, left_end) in enumerate(ranges)
        for right_start, right_end in ranges[index + 1 :]
    )
    assert ranges[-1][1] == 640
    assert planner.maximum_acceptable_concurrency == 10


@pytest.mark.parametrize("tolerance", [1, 2, 3])
def test_binary_disjoint_budget_covers_every_monotonic_capacity_path(tolerance: int) -> None:
    sweep = SweepConfig(
        concurrencies=(1, 2, 4, 8, 16),
        trial_data_policy="disjoint",
        units_per_trial=(10, 20, 40, 80, 160),
        auto_tune=True,
        concurrency_tolerance=tolerance,
    )
    for capacity in range(17):
        planner = AdaptiveSweepPlanner(
            run_id=f"capacity-{capacity}",
            workload=FixedConcurrencyConfig(concurrency=1),
            sweep=sweep,
            selected_count=sweep.required_selection_units,
        )
        consumed = 0
        while (plan := planner.next_plan()) is not None:
            assert plan.rank_start == consumed
            consumed += plan.rank_count
            planner.record(plan, capacity_passed=plan.workload.concurrency <= capacity)
        assert consumed <= sweep.required_selection_units


def test_adaptive_disjoint_reports_actionable_selection_shortage() -> None:
    sweep = SweepConfig(
        concurrencies=(1, 2, 4, 8, 16),
        trial_data_policy="disjoint",
        units_per_trial=(10, 20, 40, 80, 160),
        auto_tune=True,
    )
    with pytest.raises(ValueError) as captured:
        AdaptiveSweepPlanner(
            run_id="short-selection",
            workload=FixedConcurrencyConfig(concurrency=1),
            sweep=sweep,
            selected_count=719,
        )
    message = str(captured.value)
    assert "worst-case requires 720" in message
    assert "selection contains only 719" in message
    assert "sampling.count >= 720" in message
