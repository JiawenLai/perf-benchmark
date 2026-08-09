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
from perf_benchmark.results.metric_catalog import MetricCriterionSpec


_DISTRIBUTION_UNITS = {
    "ttft": "ms",
    "e2e": "ms",
    "tpot": "ms/token",
    "itl": "ms",
    MetricName.PREFILL_THROUGHPUT.value: "tokens/s",
    MetricName.DECODE_THROUGHPUT.value: "tokens/s",
    "session_duration": "ms",
    "session_first_turn_ttft": "ms",
    "session_subsequent_turn_ttft": "ms",
}
_SCALAR_UNITS = {
    "duration_s": "s",
    "total": "requests",
    "succeeded": "requests",
    "failed": "requests",
    "offered": "requests",
    "admitted": "requests",
    "rejected": "requests",
    "expired": "requests",
    "attempts": "attempts",
    "retries": "attempts",
    "unmet_permits": "permits",
    "target_concurrency": "requests",
    "target_active_sessions": "sessions",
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
    "request_throughput": "req/s",
    "session_arrival_rate": "sessions/s",
    "output_token_throughput": "tokens/s",
    "input_token_throughput": "tokens/s",
    "cached_prompt_throughput": "tokens/s",
    "new_prompt_throughput": "tokens/s",
    "mean_output_throughput": "tokens/s",
    "total_token_throughput": "tokens/s",
    "decode_throughput_harmonic_mean": "tokens/s",
    "decode_throughput_token_weighted_mean": "tokens/s",
    "mean_input_tokens": "tokens/request",
    "mean_output_tokens": "tokens/request",
    "total_prompt_tokens": "tokens",
    "total_completion_tokens": "tokens",
    "total_cached_tokens": "tokens",
    "total_new_prompt_tokens": "tokens",
    "sessions_started": "sessions",
    "sessions_completed": "sessions",
    "sessions_failed": "sessions",
    "session_success_rate": "ratio",
    "avg_decoded_tokens_per_iter": "tokens/iteration",
    "approx_spec_acceptance_rate": "ratio",
    "token_cache_observable_requests": "requests",
    "token_cache_hit_requests": "requests",
    "token_cache_observation_rate": "ratio",
    "token_cache_request_hit_rate": "ratio",
    "token_cache_token_hit_rate": "ratio",
}
_WORKLOAD_UNITS = {"rps": "req/s"}


def _iter_summary_metric_point_rows(summary: TrialSummary) -> Iterator[tuple[object, ...]]:
    data = asdict(summary)
    workload_windows = data.pop("workload_windows", None) or {}
    for window, values in workload_windows.items():
        for metric, value in values.items():
            yield (
                window,
                f"workload_{metric}",
                "value",
                float(value),
                _WORKLOAD_UNITS.get(metric, "tokens/s"),
                FORMULA_VERSION,
            )
    for metric, value in data.items():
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
            unit = _DISTRIBUTION_UNITS.get(
                metric,
                {"goodput": "mixed", "sweep_guard": "boolean", "capacity": "boolean"}.get(
                    metric, "count"
                ),
            )
            for statistic, nested in value.items():
                if isinstance(nested, (int, float)) and not isinstance(nested, bool):
                    persisted_statistic = (
                        "am"
                        if metric in {"tpot", MetricName.DECODE_THROUGHPUT.value}
                        and statistic == "mean"
                        else statistic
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
                _SCALAR_UNITS.get(metric, "count"),
                FORMULA_VERSION,
            )


def insert_summary_metric_points(
    connection: sqlite3.Connection, trial_id: str, summary: TrialSummary
) -> None:
    connection.execute(
        "DELETE FROM metric_points WHERE trial_id=? AND formula_version=?",
        (trial_id, FORMULA_VERSION),
    )
    connection.executemany(
        "INSERT INTO metric_points("
        "trial_id, scope, scope_id, window, metric, statistic, value, unit, formula_version"
        ") VALUES (?, 'trial', '', ?, ?, ?, ?, ?, ?)",
        ((trial_id, *row) for row in _iter_summary_metric_point_rows(summary)),
    )


def load_summary_from_metric_points(
    connection: sqlite3.Connection, trial_id: str
) -> dict[str, Any]:
    formula_version = _projection_formula_version(connection)
    rows = connection.execute(
        "SELECT window, metric, statistic, value FROM metric_points "
        "WHERE trial_id=? AND scope='trial' AND scope_id='' AND formula_version=?",
        (trial_id, formula_version),
    ).fetchall()
    summary: dict[str, Any] = {}
    for window, metric, statistic, value in rows:
        if metric.startswith("workload_"):
            summary.setdefault("workload_windows", {}).setdefault(window, {})[
                metric.removeprefix("workload_")
            ] = value
        elif statistic == "value":
            summary[metric] = value
        else:
            restored_statistic = (
                "mean"
                if metric in {"tpot", MetricName.DECODE_THROUGHPUT.value} and statistic == "am"
                else statistic
            )
            summary.setdefault(metric, {})[restored_statistic] = value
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
    summary = load_summary_from_metric_points(connection, trial_id)
    for metric in tuple(summary):
        if metric in {
            "slo_passed",
            "slo_qualified",
            "stop_passed",
            "stop_qualified",
            "trial_qualified",
            "hard_failure",
        } or metric.startswith("hard_failure_"):
            summary.pop(metric)
    distribution_defaults = {
        field.name: 0 if field.name == "count" else None for field in fields(MetricDistribution)
    }
    distribution_fields = frozenset(distribution_defaults)
    for name in (
        "ttft",
        "e2e",
        "tpot",
        "itl",
        MetricName.PREFILL_THROUGHPUT.value,
        MetricName.DECODE_THROUGHPUT.value,
        "session_duration",
    ):
        summary.setdefault(name, {})
    for name in _DISTRIBUTION_UNITS:
        value = summary.get(name)
        if value is not None:
            summary[name] = MetricDistribution(
                **(distribution_defaults | {
                    key: nested for key, nested in value.items() if key in distribution_fields
                })
            )
    for name in (
        "total",
        "succeeded",
        "failed",
        "request_throughput",
        "session_arrival_rate",
        "output_token_throughput",
        "sessions_started",
        "sessions_completed",
        "sessions_failed",
        "session_success_rate",
    ):
        summary.setdefault(name, 0)
    summary.setdefault("mean_input_tokens", None)
    summary.setdefault("mean_output_tokens", None)
    summary["goodput"] = GoodputSummary(
        **summary.get(
            "goodput",
            {
                "qualified": 0,
                "rate": 0,
                "percentage": 0,
            },
        )
    )
    for name in ("sweep_guard", "capacity"):
        summary[name] = CriteriaSummary(
            bool(summary.get(name, {}).get("passed", True)), CriteriaLogic.ALL, ()
        )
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
    statistic_names = {
        "minimum": "min",
        "maximum": "max",
        "trimmed_mean_10pct": "tm",
    }
    values: dict[str, float] = {}
    for metric, statistic, value in connection.execute(
        "SELECT metric, statistic, value FROM metric_points "
        "WHERE trial_id=? AND scope='trial' AND scope_id='' AND window='overall' "
        "AND value IS NOT NULL",
        (trial_id,),
    ):
        if statistic == "value":
            continue
        canonical_metric = "e2el" if metric == "e2e" else metric
        canonical_statistic = statistic_names.get(statistic, statistic)
        values[f"{canonical_metric}.{canonical_statistic}"] = float(value)
    return values
