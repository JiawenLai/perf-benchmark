from __future__ import annotations

import pytest

from perf_benchmark.application.tuner import (
    CapacitySearch,
    SEARCH_CANDIDATES,
    TrialObservation,
)
from perf_benchmark.config import SweepTrialPlannerPluginConfig, TrialMetricCriterionConfig
from perf_benchmark.core.models import CriteriaLogic, SearchMethod


def test_capacity_search_requires_ordered_unique_positive_seed_points() -> None:
    for points in ((1, 4, 4), (0, 2), (4, 1)):
        with pytest.raises(ValueError):
            CapacitySearch(points, lambda lower, upper, _observed: (lower + upper) // 2)


def test_binary_search_inserts_candidates_between_passing_and_failing_seeds() -> None:
    trials = SweepTrialPlannerPluginConfig(
        mode="adaptive",
        concurrencies=(1, 4, 8),
        search_method="binary",
    )
    candidate = SEARCH_CANDIDATES[SearchMethod.BINARY](trials, (), CriteriaLogic.ALL)
    search = CapacitySearch(trials.concurrencies, candidate)

    observed = []
    for passed in (True, True, False, False, True):
        concurrency = search.next_concurrency()
        observed.append(concurrency)
        search.record(concurrency, TrialObservation(passed, True, {}))

    assert observed == [1, 4, 8, 6, 5]
    assert search.next_concurrency() is None
    assert search.maximum_acceptable_concurrency == 5


def test_interpolated_search_uses_tightest_multi_metric_boundary() -> None:
    trials = SweepTrialPlannerPluginConfig(
        mode="adaptive",
        concurrencies=(1, 10, 20),
        search_method="interpolated",
    )
    criteria = (
        TrialMetricCriterionConfig(metric="ttft_mean", operator="<=", threshold=100),
        TrialMetricCriterionConfig(metric="tpot_mean", operator="<=", threshold=50),
    )
    candidate = SEARCH_CANDIDATES[SearchMethod.INTERPOLATED](
        trials, criteria, CriteriaLogic.ALL
    )
    search = CapacitySearch(trials.concurrencies, candidate)

    for concurrency, passed, values in (
        (1, True, {"ttft_mean": 20, "tpot_mean": 10}),
        (10, True, {"ttft_mean": 80, "tpot_mean": 45}),
        (20, False, {"ttft_mean": 180, "tpot_mean": 80}),
    ):
        assert search.next_concurrency() == concurrency
        search.record(concurrency, TrialObservation(passed, True, values))

    assert search.next_concurrency() == 12


def test_sweep_guard_failure_prunes_larger_unobserved_seeds() -> None:
    search = CapacitySearch((1, 4, 8), lambda lower, upper, _observed: (lower + upper) // 2)
    assert search.next_concurrency() == 1
    search.record(1, TrialObservation(True, False, {}))

    assert search.next_concurrency() is None
