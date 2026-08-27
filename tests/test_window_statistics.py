from __future__ import annotations

import math

import numpy as np
import pytest

from perf_benchmark.results.formulas import (
    WINDOW_ORDER,
    discrete_distribution,
    measurement_window_bounds,
)


def test_discrete_distribution_uses_sample_std_and_observed_percentiles() -> None:
    values = tuple(float(value) for value in range(1, 11))

    statistics = discrete_distribution(iter(values))

    assert statistics["n"] == 10
    assert statistics["am"] == pytest.approx(np.mean(values))
    assert statistics["std"] == pytest.approx(np.std(values, ddof=1))
    assert statistics["tm"] == pytest.approx(np.mean(values[1:-1]))
    for percentile in (1, 5, 10, 50, 90, 95, 99):
        value = statistics[f"p{percentile}"]
        assert value == np.percentile(values, percentile, method="inverted_cdf")
        assert value in values


def test_discrete_distribution_matches_tuple_and_single_pass_iterable() -> None:
    values = tuple(math.sin(index) * 100 for index in range(1, 101))

    loaded_at_once = discrete_distribution(values)
    loaded_for_one_metric_window = discrete_distribution(value for value in values)

    assert loaded_for_one_metric_window == loaded_at_once


def test_single_sample_std_is_unavailable() -> None:
    statistics = discrete_distribution((7.0,))

    assert statistics["std"] is None
    assert statistics["tm"] == 7.0
    assert statistics["p99"] == 7.0


def test_empty_and_sub_ten_sample_distributions_do_not_invent_values_or_trim() -> None:
    empty = discrete_distribution(())

    assert empty == {
        "n": 0,
        "am": None,
        "std": None,
        "tm": None,
        "p1": None,
        "p5": None,
        "p10": None,
        "p50": None,
        "p90": None,
        "p95": None,
        "p99": None,
        "min": None,
        "max": None,
    }

    values = tuple(float(value) for value in range(1, 10))
    assert discrete_distribution(values)["tm"] == pytest.approx(np.mean(values))


def test_measurement_windows_include_steady_strip_10pct_time_trim() -> None:
    bounds = measurement_window_bounds(
        (10_000_000_000, 110_000_000_000),
        (30_000_000_000, 90_000_000_000),
    )

    assert tuple(bounds) == WINDOW_ORDER
    assert bounds == {
        "overall": (10_000_000_000, 110_000_000_000),
        "last30s": (80_000_000_000, 110_000_000_000),
        "drop_first_20pct": (30_000_000_000, 110_000_000_000),
        "steady_occupancy": (30_000_000_000, 90_000_000_000),
        "steady_strip_10pct": (36_000_000_000, 84_000_000_000),
    }


def test_tail_windows_shorter_than_thirty_seconds_keep_full_measured_bounds() -> None:
    assert measurement_window_bounds((5_000_000_000, 15_000_000_000), None) == {
        "overall": (5_000_000_000, 15_000_000_000),
        "last30s": (5_000_000_000, 15_000_000_000),
        "drop_first_20pct": (7_000_000_000, 15_000_000_000),
        "steady_occupancy": None,
        "steady_strip_10pct": None,
    }
