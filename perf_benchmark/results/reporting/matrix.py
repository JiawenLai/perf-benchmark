from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from perf_benchmark.results.formulas import WINDOW_ORDER
from perf_benchmark.results.metric_catalog import (
    METRIC_CATALOG,
    REPORT_METRICS_BY_GROUP,
    MetricDefinition,
    MetricGroup,
)


def show_session_metrics(matrix: Mapping[str, Any]) -> bool:
    for window in WINDOW_ORDER:
        metrics = matrix.get(window, {})
        for metric in ("target_active_sessions", "actual_active_sessions"):
            if metrics.get(metric, {}).get("value") is not None:
                return True
        if (metrics.get("sessions_started", {}).get("value") or 0) > 0:
            return True
    return False


def show_cache_metrics(matrix: Mapping[str, Any]) -> bool:
    for window in WINDOW_ORDER:
        metrics = matrix.get(window, {})
        if metrics.get("token_cache_observation_rate", {}).get("value") is not None:
            return True
        if (metrics.get("token_cache_observable_requests", {}).get("value") or 0) > 0:
            return True
    return False


def visible_metric_definitions(
    group: MetricGroup,
    matrix: Mapping[str, Any],
) -> tuple[MetricDefinition, ...]:
    show_sessions = show_session_metrics(matrix)
    show_cache = show_cache_metrics(matrix)
    return tuple(
        definition
        for name in REPORT_METRICS_BY_GROUP[group]
        if (
            (definition := METRIC_CATALOG[name]).applicability == "always"
            or (definition.applicability == "session" and show_sessions)
            or (definition.applicability == "cache" and show_cache)
        )
    )


def unavailable_metric_points(
    metadata: Mapping[str, Any],
    window_labels: Mapping[str, str],
) -> tuple[str, ...]:
    unavailable = []
    for window in WINDOW_ORDER:
        for metric, statistics in metadata.get(window, {}).items():
            for statistic, values in statistics.items():
                reason = values.get("unavailable_reason")
                if values.get("availability") == "unavailable" and reason:
                    label = METRIC_CATALOG.get(metric)
                    unavailable.append(
                        f"{window_labels[window]}/{label.label if label else metric}/"
                        f"{statistic}: {reason}"
                    )
    return tuple(unavailable)
