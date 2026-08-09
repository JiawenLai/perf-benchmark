from __future__ import annotations

import pytest

from perf_benchmark.config.models import MetricCriterionConfig
from perf_benchmark.results.metric_catalog import (
    MetricCriterionSpec,
    truncated_mean,
    validate_criteria_set,
)
from perf_benchmark.results.quality_config import TrialMetricCriterionConfig


def test_metric_criteria_normalize_names_and_duration_units() -> None:
    criterion = MetricCriterionConfig(
        metric=" TTFT ", statistic=" P95 ", operator=" <= ", threshold="1.5s"
    )
    assert criterion.metric == "ttft"
    assert criterion.statistic == "p95"
    assert criterion.operator == "<="
    assert criterion.threshold == pytest.approx(1500.0)
    assert criterion.unit == "ms"


@pytest.mark.parametrize(
    ("metric", "statistic"),
    [("tpot", "hm"), ("ttft", "am"), ("decode_throughput", "mean")],
)
def test_catalog_rejects_unsupported_metric_statistic_pairs(metric: str, statistic: str) -> None:
    with pytest.raises(ValueError, match="unsupported statistic"):
        MetricCriterionSpec.parse(metric=metric, statistic=statistic, operator="<=", threshold="1ms")


def test_throughput_threshold_is_numeric_and_tm_is_ten_percent_trimmed() -> None:
    criterion = MetricCriterionConfig(
        metric="decode_throughput", statistic="tm", operator=">=", threshold=12
    )
    assert criterion.threshold == 12.0
    assert truncated_mean(tuple(float(value) for value in range(10))) == pytest.approx(4.5)
    assert truncated_mean(()) is None


def test_time_threshold_requires_explicit_unit() -> None:
    with pytest.raises(ValueError, match="duration string"):
        MetricCriterionConfig(metric="e2el", statistic="median", operator="<=", threshold=12)


def test_trial_quality_criteria_use_canonical_metric_and_statistic_fields() -> None:
    criterion = TrialMetricCriterionConfig(
        metric=" TTFT ", statistic=" P95 ", operator=" <= ", threshold="1.5s"
    )
    assert criterion.model_dump(mode="json") == {
        "metric": "ttft",
        "statistic": "p95",
        "operator": "<=",
        "threshold": "1500ms",
    }


@pytest.mark.parametrize(
    "value",
    [
        {"metric": "ttft_mean", "operator": "<=", "threshold": "1s"},
        {"metric": "ttft", "statistic": "mean", "operator": "<=", "threshold": 1},
    ],
)
def test_trial_quality_criteria_reject_legacy_aliases_and_invalid_units(value) -> None:
    with pytest.raises(ValueError):
        TrialMetricCriterionConfig.model_validate(value)


def test_one_criterion_set_rejects_duplicate_canonical_metrics() -> None:
    criterion = MetricCriterionSpec.parse(
        metric="ttft", statistic="mean", operator="<=", threshold="1s"
    )
    with pytest.raises(ValueError, match="only once"):
        validate_criteria_set((criterion, criterion))


@pytest.mark.parametrize("value", [None, 1, [], {"metric": "ttft"}])
def test_metric_criterion_malformed_input_is_a_validation_error(value) -> None:
    with pytest.raises(ValueError, match="metric criterion"):
        MetricCriterionConfig.model_validate(value)
