from __future__ import annotations

import pytest

from perf_benchmark.config.models import MetricCriterionConfig
from perf_benchmark.results.formulas import FORMULA_VERSION
from perf_benchmark.results.metric_catalog import (
    METRIC_CATALOG,
    METRIC_STATISTICS,
    METRIC_UNITS,
    REPORT_METRICS_BY_GROUP,
    REPORT_STATISTIC_ORDER,
    STATISTIC_LABELS,
    MetricCriterionSpec,
    truncated_mean,
    validate_criteria_set,
)
from perf_benchmark.results.quality_config import TrialMetricCriterionConfig
from perf_benchmark.results.schema import ResultDatabase
from perf_benchmark.results.trial_criteria import (
    evaluate_persisted_criteria,
    evaluate_projected_criteria,
)


def test_metric_criteria_normalize_names_and_duration_units() -> None:
    criterion = MetricCriterionConfig(
        metric=" TTFT ", statistic=" P95 ", operator=" <= ", threshold="1.5s"
    )
    assert criterion.metric == "ttft"
    assert criterion.statistic == "p95"
    assert criterion.operator == "<="
    assert criterion.threshold == pytest.approx(1500.0)
    assert criterion.unit == "ms"


def test_metric_criteria_accept_composite_refs_and_mean_alias() -> None:
    criterion = MetricCriterionConfig.model_validate(
        {"metric": "ttft_mean", "operator": "<=", "threshold": "1s"}
    )
    assert criterion.metric == "ttft"
    assert criterion.statistic == "am"
    assert criterion.threshold == pytest.approx(1000.0)
    hour = MetricCriterionConfig.model_validate(
        {"metric": "e2e_p90", "operator": "<=", "threshold": "1h"}
    )
    assert hour.threshold == pytest.approx(3_600_000.0)
    scalar = MetricCriterionConfig.model_validate(
        {"metric": "workload_rps", "operator": ">=", "threshold": 1.0}
    )
    assert (scalar.metric, scalar.statistic) == ("workload_rps", "value")


@pytest.mark.parametrize(
    ("metric", "statistic"),
    [("tpot", "hm"), ("ttft", "hm"), ("decode_throughput", "median")],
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
        MetricCriterionConfig(metric="e2e", statistic="p50", operator="<=", threshold=12)


def test_catalog_covers_current_trial_matrix_metrics_and_units() -> None:
    expected = {
        "ttft", "tpot", "itl", "e2e", "input_tokens", "output_tokens",
        "prefill_throughput", "decode_throughput", "session_duration", "session_turns",
        "session_first_turn_ttft", "session_subsequent_turn_ttft", "offered", "admitted",
        "succeeded", "failed", "cancelled", "cancellation_rate", "policy_cancelled",
        "policy_cancellation_rate", "rejected", "expired", "success_rate", "attempts",
        "retries", "goodput_qualified", "goodput_rate", "goodput_percentage",
        "workload_rps", "workload_prompt", "workload_new_prompt", "workload_cached_prompt",
        "workload_completion", "workload_total", "target_concurrency",
        "target_active_sessions", "successful_concurrency", "actual_in_flight_concurrency",
        "actual_active_sessions", "token_cache_observable_requests",
        "token_cache_hit_requests", "token_cache_observation_rate",
        "token_cache_request_hit_rate", "token_cache_token_hit_rate", "sessions_started",
        "sessions_completed", "sessions_failed", "session_success_rate",
        "session_arrival_rate", "session_completed_turns_total",
        "session_expected_turns_total", "session_incomplete_count",
    }

    assert expected <= set(METRIC_STATISTICS)
    assert expected <= set(METRIC_UNITS)
    assert METRIC_STATISTICS["tpot"] - METRIC_STATISTICS["ttft"] == {"twm"}
    assert METRIC_STATISTICS["decode_throughput"] - METRIC_STATISTICS["ttft"] == {
        "hm", "twm"
    }
    assert METRIC_STATISTICS["offered"] == {"value"}
    assert MetricCriterionSpec.parse(
        metric="ttft", statistic="eligible_n", operator=">=", threshold=10
    ).unit == "samples"


def test_catalog_owns_report_metric_and_statistic_presentation_contract() -> None:
    assert tuple(REPORT_METRICS_BY_GROUP) == ("load", "distribution", "operational")
    assert REPORT_METRICS_BY_GROUP["distribution"][:4] == (
        "input_tokens",
        "output_tokens",
        "ttft",
        "tpot",
    )
    assert REPORT_METRICS_BY_GROUP["operational"][-2:] == (
        "session_arrival_rate",
        "session_success_rate",
    )

    ttft = METRIC_CATALOG["ttft"]
    assert (ttft.group, ttft.label, ttft.unit, ttft.applicability) == (
        "distribution",
        "TTFT",
        "ms",
        "always",
    )
    assert set(ttft.statistics) == METRIC_STATISTICS["ttft"]
    assert ttft.unit == METRIC_UNITS["ttft"]
    assert METRIC_CATALOG["session_duration"].applicability == "session"
    assert METRIC_CATALOG["token_cache_request_hit_rate"].applicability == "cache"

    assert REPORT_STATISTIC_ORDER[:6] == ("n", "am", "std", "tm", "hm", "twm")
    assert STATISTIC_LABELS["n"] == "N / eligible"
    assert STATISTIC_LABELS["twm"] == "Token-WM"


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
        {"metric": "ttft", "statistic": "mean", "operator": "<=", "threshold": 1},
        {"metric": "e2el", "statistic": "p50", "operator": "<=", "threshold": "1s"},
        {
            "metric": "ttft",
            "statistic": "trimmed_mean_10pct",
            "operator": "<=",
            "threshold": "1s",
        },
        {"metric": "ttft_p90", "statistic": "am", "operator": "<=", "threshold": "1s"},
    ],
)
def test_trial_quality_criteria_reject_invalid_units_and_conflicts(value) -> None:
    with pytest.raises(ValueError):
        TrialMetricCriterionConfig.model_validate(value)


def test_trial_quality_criteria_accept_composite_mean() -> None:
    criterion = TrialMetricCriterionConfig.model_validate(
        {"metric": "ttft_mean", "operator": "<=", "threshold": "1s"}
    )
    assert criterion.model_dump(mode="json") == {
        "metric": "ttft",
        "statistic": "am",
        "operator": "<=",
        "threshold": "1000ms",
    }


def test_one_criterion_set_rejects_duplicate_canonical_metrics() -> None:
    criterion = MetricCriterionSpec.parse(
        metric="ttft", statistic="am", operator="<=", threshold="1s"
    )
    with pytest.raises(ValueError, match="only once"):
        validate_criteria_set((criterion, criterion))


@pytest.mark.parametrize("value", [None, 1, [], {"metric": "ttft"}])
def test_metric_criterion_malformed_input_is_a_validation_error(value) -> None:
    with pytest.raises(ValueError, match="metric criterion"):
        MetricCriterionConfig.model_validate(value)


def test_criteria_read_only_available_current_formula_points(tmp_path) -> None:
    database = ResultDatabase(tmp_path / "criteria.db")
    with database.connect() as connection:
        connection.execute(
            "CREATE VIEW projected_metric_points AS SELECT trial_id,scope,scope_id,window,"
            "metric,statistic,value,unit,formula_version,availability FROM metric_points"
        )
        connection.executemany(
            "INSERT INTO metric_points("
            "trial_id,scope,scope_id,window,metric,statistic,value,unit,formula_version,"
            "availability,unavailable_reason) VALUES "
            "('trial','trial','','overall','ttft','am',?,'ms',?,?,?)",
            (
                (1.0, "5", "available", None),
                (999.0, FORMULA_VERSION, "unavailable", "no_valid_samples"),
            ),
        )
        criterion = ({"metric": "ttft", "statistic": "am", "operator": "<=", "threshold": 10},)

        persisted = evaluate_persisted_criteria(connection, "trial", criterion)
        projected = evaluate_projected_criteria(connection, "trial", criterion)
        assert persisted.qualified is False
        assert projected.qualified is False
        assert persisted.values == projected.values == {}

        connection.execute(
            "UPDATE metric_points SET value=5, availability='available', unavailable_reason=NULL "
            "WHERE trial_id='trial' AND formula_version=?",
            (FORMULA_VERSION,),
        )
        persisted = evaluate_persisted_criteria(connection, "trial", criterion)
        projected = evaluate_projected_criteria(connection, "trial", criterion)

    assert persisted.passed is projected.passed is True
    assert persisted.qualified is projected.qualified is True
    assert persisted.values == projected.values == {"ttft.am": 5.0}
