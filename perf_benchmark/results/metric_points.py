from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, fields, replace
from typing import Any, Iterator, Mapping

from perf_benchmark.core.models import MetricName
from perf_benchmark.results.formulas import FORMULA_VERSION
from perf_benchmark.results.models import (
    CriteriaSummary,
    GoodputSummary,
    MetricDistribution,
    TrialSummary,
)
from perf_benchmark.core.models import CriteriaLogic
from perf_benchmark.results.quality import MetricCriterion, evaluate_criteria
from perf_benchmark.results.metric_catalog import (
    METRIC_UNITS,
    REPORT_METRICS_BY_GROUP,
    MetricCriterionSpec,
)


_DISTRIBUTION_METRICS = frozenset(REPORT_METRICS_BY_GROUP["distribution"])
_SUMMARY_FIELD_UNITS = {
    "duration_s": "s",
    "unmet_permits": "permits",
    "overall_successful_concurrency": "requests",
    "steady_successful_concurrency": "requests",
    "overall_actual_in_flight_concurrency": "requests",
    "steady_actual_in_flight_concurrency": "requests",
    "overall_actual_active_sessions": "sessions",
    "steady_actual_active_sessions": "sessions",
    "max_observed_occupancy": "count",
    "steady_occupancy_threshold": "count",
    "steady_state_available": "boolean",
    "capacity_qualified": "boolean",
    "sweep_qualified": "boolean",
    "steady_duration_s": "s",
    "underfill_duration_s": "s",
    "client_healthy": "boolean",
    "mean_output_throughput": "tokens/s",
    "avg_decoded_tokens_per_iter": "tokens/iteration",
    "approx_spec_acceptance_rate": "ratio",
}

_TYPED_DISTRIBUTION_STATISTICS = {
    "count": "n",
    "mean": "am",
    "minimum": "min",
    "maximum": "max",
    "trimmed_mean_10pct": "tm",
}
_DUPLICATE_SUMMARY_FIELDS = {
    "goodput",
    "total",
    "request_throughput",
    "output_token_throughput",
    "input_token_throughput",
    "cached_prompt_throughput",
    "new_prompt_throughput",
    "total_token_throughput",
    "overall_successful_concurrency",
    "steady_successful_concurrency",
    "overall_actual_in_flight_concurrency",
    "steady_actual_in_flight_concurrency",
    "overall_actual_active_sessions",
    "steady_actual_active_sessions",
    "window_metrics",
    "metric_point_metadata",
    "window_metadata",
}
_WINDOW_METRICS = _DISTRIBUTION_METRICS
_TRIAL_SUMMARY_FIELDS = frozenset(field.name for field in fields(TrialSummary))
_UNAVAILABLE_REASONS = {
    "token_cache_request_hit_rate": "cache_usage_unobservable",
    "token_cache_token_hit_rate": "cache_usage_unobservable",
    "total_cached_tokens": "cache_usage_unobservable",
    "total_new_prompt_tokens": "cache_usage_unobservable",
    "session_expected_turns_total": "session_expected_turns_unobservable",
}


def complete_window_metric_shapes(
    matrix: dict[str, dict[str, dict[str, float | int | None]]],
    bounds: Mapping[str, tuple[int, int] | None],
) -> dict[str, dict[str, dict[str, float | int | None]]]:
    template = matrix.get("last30s") or matrix["overall"]
    return {
        window: (
            matrix[window]
            if window_bounds is not None
            else {
                metric: {statistic: None for statistic in statistics}
                for metric, statistics in template.items()
            }
        )
        for window, window_bounds in bounds.items()
    }


def _metric_unit(metric: str) -> str:
    return METRIC_UNITS.get(metric, _SUMMARY_FIELD_UNITS.get(metric, "count"))


def _iter_summary_metric_point_rows(summary: TrialSummary) -> Iterator[tuple[object, ...]]:
    data = asdict(summary)
    window_metrics = data.pop("window_metrics", None) or {}
    canonical_metrics = set(window_metrics.get("overall", {}))
    data.pop("window_metadata", None)
    for window, metrics in window_metrics.items():
        for metric, statistics in metrics.items():
            unit = _metric_unit(metric)
            for statistic, value in statistics.items():
                if value is None:
                    continue
                yield (
                    window,
                    metric,
                    statistic,
                    float(value),
                    unit if statistic not in {"n", "eligible_n"} else "samples",
                    FORMULA_VERSION,
                )
    for metric, value in data.items():
        if (
            metric in _DUPLICATE_SUMMARY_FIELDS
            or metric in _WINDOW_METRICS
            or metric in canonical_metrics
        ):
            continue
        if isinstance(value, Mapping):
            if metric == "session_cache_by_turn":
                for turn, turn_values in value.items():
                    for statistic, nested in turn_values.items():
                        if isinstance(nested, (int, float)) and not isinstance(nested, bool):
                            yield (
                                "overall",
                                metric,
                                f"turn_{turn}_{statistic}",
                                float(nested),
                                "ratio" if "rate" in statistic else "requests",
                                FORMULA_VERSION,
                            )
                continue
            unit = METRIC_UNITS.get(
                metric,
                {"goodput": "mixed", "sweep_guard": "boolean", "capacity": "boolean"}.get(
                    metric, "count"
                ),
            )
            for statistic, nested in value.items():
                if isinstance(nested, (int, float)) and not isinstance(nested, bool):
                    persisted_statistic = _TYPED_DISTRIBUTION_STATISTICS.get(
                        statistic, statistic
                    )
                    yield "overall", metric, persisted_statistic, float(nested), unit, FORMULA_VERSION
                elif isinstance(nested, bool):
                    yield "overall", metric, statistic, float(nested), "boolean", FORMULA_VERSION
        elif isinstance(value, bool):
            yield "overall", metric, "value", float(value), "boolean", FORMULA_VERSION
        elif isinstance(value, (int, float)):
            yield (
                "overall",
                metric,
                "value",
                float(value),
                _SUMMARY_FIELD_UNITS.get(metric, "count"),
                FORMULA_VERSION,
            )


def insert_summary_metric_points(
    connection: sqlite3.Connection, trial_id: str, summary: TrialSummary
) -> None:
    connection.execute(
        "DELETE FROM metric_points WHERE trial_id=? AND scope='trial'",
        (trial_id,),
    )
    connection.executemany(
        "INSERT INTO metric_points("
        "trial_id, scope, scope_id, window, metric, statistic, value, unit, formula_version"
        ") VALUES (?, 'trial', '', ?, ?, ?, ?, ?, ?)",
        ((trial_id, *row) for row in _iter_summary_metric_point_rows(summary)),
    )
    connection.executemany(
        "UPDATE metric_points SET valid_sample_count=?,expected_sample_count=?,"
        "missing_sample_count=? WHERE trial_id=? AND scope='trial' AND scope_id='' "
        "AND window=? AND metric=? AND statistic=? AND formula_version=?",
        _iter_distribution_sample_count_rows(trial_id, summary),
    )
    connection.executemany(
        "INSERT INTO metric_points("
        "trial_id,scope,scope_id,window,metric,statistic,value,unit,formula_version,"
        "availability,unavailable_reason,valid_sample_count,expected_sample_count,"
        "missing_sample_count) VALUES (?, 'trial', '', ?, ?, ?, NULL, ?, ?, "
        "'unavailable', ?, ?, ?, ?)",
        (
            (trial_id, *row)
            for row in _iter_unavailable_metric_point_rows(summary)
        ),
    )


def _iter_distribution_sample_count_rows(
    trial_id: str,
    summary: TrialSummary,
) -> Iterator[tuple[object, ...]]:
    for window, metrics in (summary.window_metrics or {}).items():
        for metric, statistics in metrics.items():
            if metric not in _DISTRIBUTION_METRICS:
                continue
            valid = int(statistics.get("n") or 0)
            expected_value = statistics.get("eligible_n")
            expected = int(expected_value) if expected_value is not None else None
            missing = max(expected - valid, 0) if expected is not None else None
            for statistic, value in statistics.items():
                if value is None:
                    continue
                yield (
                    valid,
                    expected,
                    missing,
                    trial_id,
                    window,
                    metric,
                    statistic,
                    FORMULA_VERSION,
                )


def _iter_unavailable_metric_point_rows(
    summary: TrialSummary,
) -> Iterator[tuple[object, ...]]:
    matrix = summary.window_metrics or {}
    window_metadata = summary.window_metadata or {}
    for window, metrics in matrix.items():
        window_values = window_metadata.get(window, {})
        window_unavailable = not bool(window_values.get("available", False))
        window_reason = str(
            window_values.get("unavailable_reason") or "window_unavailable"
        )
        for metric, statistics in metrics.items():
            if window_unavailable:
                valid, expected, missing = 0, 0, 0
            else:
                valid = int(statistics.get("n") or 0)
                expected_value = statistics.get("eligible_n")
                expected = int(expected_value) if expected_value is not None else None
                missing = max(expected - valid, 0) if expected is not None else None
            unit = _metric_unit(metric)
            for statistic, value in statistics.items():
                if value is not None or (
                    statistic in {"n", "eligible_n"} and not window_unavailable
                ):
                    continue
                if window_unavailable:
                    reason = window_reason
                elif statistic == "std" and valid == 1:
                    reason = "insufficient_samples"
                elif statistic == "hm" and valid > 0:
                    reason = "no_positive_samples"
                elif statistic == "twm" and valid > 0:
                    reason = "no_valid_token_weights"
                elif metric in {"workload_cached_prompt", "workload_new_prompt"}:
                    workload_rps = metrics.get("workload_rps", {}).get("value")
                    reason = (
                        "cache_usage_unobservable"
                        if workload_rps is not None
                        else "no_qualified_requests"
                    )
                elif metric.startswith("workload_"):
                    reason = "no_qualified_requests"
                else:
                    reason = _UNAVAILABLE_REASONS.get(metric, "no_valid_samples")
                yield (
                    window,
                    metric,
                    statistic,
                    unit,
                    FORMULA_VERSION,
                    reason,
                    valid,
                    expected,
                    missing,
                )


def load_summary_from_metric_points(
    connection: sqlite3.Connection, trial_id: str
) -> dict[str, Any]:
    formula_version = _projection_formula_version(connection)
    rows = connection.execute(
        "SELECT window,metric,statistic,value,availability,unavailable_reason "
        "FROM metric_points "
        "WHERE trial_id=? AND scope='trial' AND scope_id='' AND formula_version=?",
        (trial_id, formula_version),
    ).fetchall()
    summary: dict[str, Any] = {
        "window_metrics": {},
        "metric_point_metadata": {},
    }
    for window, metric, statistic, value, availability, unavailable_reason in rows:
        summary["window_metrics"].setdefault(window, {}).setdefault(metric, {})[statistic] = value
        summary["metric_point_metadata"].setdefault(window, {}).setdefault(metric, {})[
            statistic
        ] = {
            "availability": availability,
            "unavailable_reason": unavailable_reason,
        }
    summary["window_metadata"] = {
        window: {
            "start_ns": start_ns,
            "end_ns": end_ns,
            "duration_ns": duration_ns,
            "available": bool(available),
            "unavailable_reason": reason,
        }
        for window, start_ns, end_ns, duration_ns, available, reason in connection.execute(
            "SELECT window,start_ns,end_ns,duration_ns,available,unavailable_reason "
            "FROM trial_windows WHERE trial_id=? AND formula_version=? ORDER BY rowid",
            (trial_id, formula_version),
        )
    }
    for window in summary["window_metadata"]:
        summary["window_metrics"].setdefault(window, {})
    return summary


def _projection_formula_version(connection: sqlite3.Connection) -> str:
    if connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='projection_metadata'"
    ).fetchone():
        row = connection.execute("SELECT formula_identity FROM projection_metadata").fetchone()
        if row is not None:
            return str(row[0])
    return FORMULA_VERSION


def load_trial_summary_from_metric_points(
    connection: sqlite3.Connection, trial_id: str
) -> TrialSummary:
    canonical = load_summary_from_metric_points(connection, trial_id)
    windows = canonical["window_metrics"]
    overall, steady = windows["overall"], windows.get("steady", {})

    def point(metric: str, *, window: Mapping[str, Any] = overall) -> Any:
        values = window.get(metric)
        return values.get("value") if values is not None else None

    def distribution(metric: str) -> MetricDistribution:
        values = overall[metric]
        return MetricDistribution(
            count=int(values["n"]),
            mean=values["am"],
            std=values["std"],
            minimum=values["min"],
            maximum=values["max"],
            p1=values["p1"],
            p5=values["p5"],
            p10=values["p10"],
            p50=values["p50"],
            p90=values["p90"],
            p95=values["p95"],
            p99=values["p99"],
            trimmed_mean_10pct=values["tm"],
        )

    summary = {
        name: values["value"]
        for name, values in overall.items()
        if name in _TRIAL_SUMMARY_FIELDS and "value" in values
    }
    summary.update(
        total=int(point("offered")),
        request_throughput=point("workload_rps"),
        output_token_throughput=point("workload_completion"),
        input_token_throughput=point("workload_prompt"),
        cached_prompt_throughput=point("workload_cached_prompt"),
        new_prompt_throughput=point("workload_new_prompt"),
        total_token_throughput=point("workload_total"),
        overall_successful_concurrency=point("successful_concurrency"),
        steady_successful_concurrency=point("successful_concurrency", window=steady),
        overall_actual_in_flight_concurrency=point("actual_in_flight_concurrency"),
        steady_actual_in_flight_concurrency=point(
            "actual_in_flight_concurrency", window=steady
        ),
        overall_actual_active_sessions=point("actual_active_sessions"),
        steady_actual_active_sessions=point("actual_active_sessions", window=steady),
        goodput=GoodputSummary(
            int(point("goodput_qualified") or 0),
            point("goodput_rate") or 0.0,
            (point("goodput_percentage") or 0.0) * 100,
        ),
        window_metrics=windows,
        metric_point_metadata=canonical["metric_point_metadata"],
        window_metadata=canonical["window_metadata"],
    )
    for name in (
        "ttft",
        "e2e",
        "tpot",
        "itl",
        MetricName.PREFILL_THROUGHPUT.value,
        MetricName.DECODE_THROUGHPUT.value,
        "session_duration",
        "session_first_turn_ttft",
        "session_subsequent_turn_ttft",
    ):
        summary[name] = distribution(name)
    for name in ("sweep_guard", "capacity"):
        summary[name] = CriteriaSummary(
            bool(overall.get(name, {}).get("passed", True)), CriteriaLogic.ALL, ()
        )
    for name in (
        "total",
        "offered",
        "admitted",
        "succeeded",
        "failed",
        "rejected",
        "expired",
        "attempts",
        "retries",
        "unmet_permits",
        "sessions_started",
        "sessions_completed",
        "sessions_failed",
        "session_completed_turns_total",
        "session_incomplete_count",
        "token_cache_observable_requests",
        "token_cache_hit_requests",
    ):
        if summary.get(name) is not None:
            summary[name] = int(summary[name])
    for name in (
        "steady_state_available",
        "capacity_qualified",
        "sweep_qualified",
        "client_healthy",
    ):
        if name in summary:
            summary[name] = bool(summary[name])
    result = TrialSummary(**summary)
    policy_row = connection.execute(
        "SELECT projection_policy_json FROM trials WHERE trial_id=?", (trial_id,)
    ).fetchone()
    if policy_row is None:
        return result
    policy = json.loads(policy_row[0])
    values = _projected_trial_metric_values(connection, trial_id)
    decisions = {}
    for name in ("sweep_guard", "capacity"):
        criteria = tuple(
            _trial_criterion(item)
            for item in policy.get(name, ())
        )
        evaluated = evaluate_criteria(
            values,
            criteria,
            CriteriaLogic(policy.get(f"{name}_logic", CriteriaLogic.ALL)),
            threshold_tolerance_pct=float(policy.get("threshold_tolerance_pct", 0)),
        )
        decisions[name] = CriteriaSummary(
            getattr(result, name).passed,
            evaluated.logic,
            evaluated.checks,
        )
    return replace(result, **decisions)


def _trial_criterion(item: Mapping[str, object]) -> MetricCriterion:
    if "statistic" not in item:
        raise ValueError("trial metric criterion requires a canonical statistic")
    spec = MetricCriterionSpec.parse(
        metric=str(item["metric"]),
        statistic=str(item["statistic"]),
        operator=str(item["operator"]),
        threshold=item["threshold"],
    )
    return MetricCriterion(spec.metric, spec.operator, spec.threshold, spec.statistic)


def _projected_trial_metric_values(
    connection: sqlite3.Connection, trial_id: str
) -> dict[str, float]:
    values: dict[str, float] = {}
    for metric, statistic, value in connection.execute(
        "SELECT metric, statistic, value FROM metric_points "
        "WHERE trial_id=? AND scope='trial' AND scope_id='' AND window='overall' "
        "AND value IS NOT NULL",
        (trial_id,),
    ):
        if statistic == "value":
            continue
        values[f"{metric}.{statistic}"] = float(value)
    return values
