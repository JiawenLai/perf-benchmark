from __future__ import annotations

import sqlite3
from dataclasses import asdict
from typing import Any, Mapping

from perf_benchmark.core.models import MetricName
from perf_benchmark.results.formulas import FORMULA_VERSION
from perf_benchmark.results.models import TrialSummary


_DISTRIBUTION_UNITS = {
    "ttft": "ms",
    "e2e": "ms",
    "tpot": "ms/token",
    "itl": "ms",
    MetricName.PREFILL_THROUGHPUT.value: "tokens/s",
    MetricName.DECODE_THROUGHPUT.value: "tokens/s",
    "session_duration": "ms",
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
    "request_throughput": "req/s",
    "session_arrival_rate": "sessions/s",
    "output_token_throughput": "tokens/s",
    "input_token_throughput": "tokens/s",
    "cached_prompt_throughput": "tokens/s",
    "new_prompt_throughput": "tokens/s",
    "mean_output_throughput": "tokens/s",
    "total_token_throughput": "tokens/s",
    "decode_throughput_harmonic_mean": "tokens/s",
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
}
_WORKLOAD_UNITS = {"rps": "req/s"}


def summary_metric_point_rows(summary: TrialSummary) -> tuple[tuple[object, ...], ...]:
    data = asdict(summary)
    rows: list[tuple[object, ...]] = []
    workload_windows = data.pop("workload_windows", None) or {}
    for window, values in workload_windows.items():
        for metric, value in values.items():
            _append(
                rows,
                window,
                f"workload_{metric}",
                "value",
                value,
                _WORKLOAD_UNITS.get(metric, "tokens/s"),
            )
    for metric, value in data.items():
        if isinstance(value, Mapping):
            unit = _DISTRIBUTION_UNITS.get(metric, _nested_unit(metric))
            for statistic, nested in value.items():
                if isinstance(nested, (int, float)) and not isinstance(nested, bool):
                    _append(rows, "overall", metric, statistic, nested, unit)
                elif isinstance(nested, bool):
                    _append(rows, "overall", metric, statistic, float(nested), "boolean")
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            _append(rows, "overall", metric, "value", value, _SCALAR_UNITS.get(metric, "count"))
    return tuple(rows)


def insert_summary_metric_points(
    connection: sqlite3.Connection, trial_id: str, summary: TrialSummary
) -> None:
    connection.execute("DELETE FROM metric_points WHERE trial_id=?", (trial_id,))
    connection.executemany(
        "INSERT INTO metric_points("
        "trial_id, scope, scope_id, window, metric, statistic, value, unit, formula_version"
        ") VALUES (?, 'trial', '', ?, ?, ?, ?, ?, ?)",
        ((trial_id, *row) for row in summary_metric_point_rows(summary)),
    )


def load_summary_from_metric_points(
    connection: sqlite3.Connection, trial_id: str
) -> dict[str, Any]:
    rows = connection.execute(
        "SELECT window, metric, statistic, value FROM metric_points "
        "WHERE trial_id=? AND scope='trial' AND scope_id='' AND formula_version=?",
        (trial_id, FORMULA_VERSION),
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
            summary.setdefault(metric, {})[statistic] = value
    return summary


def _append(
    rows: list[tuple[object, ...]],
    window: str,
    metric: str,
    statistic: str,
    value: object,
    unit: str,
) -> None:
    if value is not None:
        rows.append((window, metric, statistic, float(value), unit, FORMULA_VERSION))


def _nested_unit(metric: str) -> str:
    if metric == "goodput":
        return "mixed"
    if metric in {"sweep_guard", "capacity"}:
        return "boolean"
    return "count"
