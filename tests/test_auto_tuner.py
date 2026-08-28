from __future__ import annotations

import pytest
from types import SimpleNamespace

from perf_benchmark.application.execution.tuner import (
    AdaptiveSloSearch,
    TrialObservation,
)
from perf_benchmark.application.preparation.trial_assembly import (
    ExecutableTrialEntry,
    ExecutableTrialPlan,
    PreparedTrialRun,
    WarmupPlan,
)
from perf_benchmark.config import MetricCriterionConfig
from perf_benchmark.scheduling.specs import FixedConcurrencyConfig
from perf_benchmark.core.models import WarmupKind


def test_capacity_search_requires_unique_positive_seed_points() -> None:
    for points in ((1, 4, 4), (0, 2)):
        with pytest.raises(ValueError):
            AdaptiveSloSearch(points, method="binary")


def test_binary_search_inserts_candidates_between_passing_and_failing_seeds() -> None:
    search = AdaptiveSloSearch((1, 4, 8), method="binary")

    observed = []
    for passed in (True, True, False, False, True):
        concurrency = search.next_concurrency()
        assert concurrency is not None
        observed.append(concurrency)
        search.record(concurrency, TrialObservation(passed, False, {}))

    assert observed == [1, 4, 8, 6, 5]
    assert search.next_concurrency() is None
    assert search.maximum_acceptable_concurrency == 5


def test_interpolated_search_uses_tightest_multi_metric_boundary() -> None:
    criteria = (
        MetricCriterionConfig(metric="ttft", statistic="am", operator="<=", threshold="100ms"),
        MetricCriterionConfig(metric="tpot", statistic="am", operator="<=", threshold="50ms"),
    )
    search = AdaptiveSloSearch((1, 10, 20), method="interpolated", criteria=criteria)

    for concurrency, passed, values in (
        (1, True, {"ttft.mean": 20, "tpot.am": 10}),
        (10, True, {"ttft.mean": 80, "tpot.am": 45}),
        (20, False, {"ttft.mean": 180, "tpot.am": 80}),
    ):
        assert search.next_concurrency() == concurrency
        search.record(concurrency, TrialObservation(passed, False, values))

    assert search.next_concurrency() == 11


def test_stop_criterion_ends_seed_expansion_without_bracket() -> None:
    search = AdaptiveSloSearch((1, 4, 8), method="binary")
    assert search.next_concurrency() == 1
    search.record(1, TrialObservation(True, True, {}))

    assert search.next_concurrency() is None


def test_fixed_sweep_stop_waits_for_every_repetition_in_the_point() -> None:
    selection = SimpleNamespace(selection_id="selection")
    entries = tuple(
        ExecutableTrialEntry(
            ExecutableTrialPlan(
                f"trial-{point}-{repetition}",
                FixedConcurrencyConfig(concurrency=point),
                WarmupPlan(WarmupKind.DISABLED, 1),
                None,  # type: ignore[arg-type]
                point_id=f"point-{point}",
                repetition_index=repetition,
            ),
            selection,  # type: ignore[arg-type]
        )
        for point in (1, 2)
        for repetition in (1, 2)
    )
    run = PreparedTrialRun(entries=entries, stop_enabled=True)

    first = run.next_entry()
    assert first is not None
    run.record(first, TrialObservation(True, True, {}, qualified=True))

    second = run.next_entry()
    assert second is not None and second.plan.point_id == "point-1"
    run.record(second, TrialObservation(True, True, {}, qualified=True))
    assert run.next_entry() is None
