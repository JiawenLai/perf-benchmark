from __future__ import annotations

import math
import re
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal, Mapping


MetricGroup = Literal["load", "distribution", "operational"]
MetricApplicability = Literal["always", "session", "cache"]

_BASE_STATISTICS = (
    "n", "eligible_n", "am", "std", "tm", "p1", "p5", "p10",
    "p50", "p90", "p95", "p99", "min", "max",
)
_TPOT_STATISTICS = _BASE_STATISTICS + ("twm",)
_THROUGHPUT_STATISTICS = _BASE_STATISTICS + ("hm", "twm")
_SCALAR_STATISTICS = ("value",)

REPORT_STATISTIC_ORDER = (
    "n", "am", "std", "tm", "hm", "twm", "p1", "p5", "p10",
    "p50", "p90", "p95", "p99", "min", "max",
)
STATISTIC_LABELS: Mapping[str, str] = MappingProxyType(
    {
        "value": "Value",
        "n": "N / eligible",
        "eligible_n": "Eligible N",
        "am": "AM",
        "std": "Std",
        "tm": "Trimmed AM",
        "hm": "HM",
        "twm": "Token-WM",
        "p1": "P1",
        "p5": "P5",
        "p10": "P10",
        "p50": "P50",
        "p90": "P90",
        "p95": "P95",
        "p99": "P99",
        "min": "Min",
        "max": "Max",
    }
)


@dataclass(frozen=True, slots=True)
class MetricDefinition:
    name: str
    label: str
    unit: str
    group: MetricGroup
    statistics: tuple[str, ...]
    applicability: MetricApplicability = "always"


def _metric(
    name: str,
    label: str,
    unit: str,
    group: MetricGroup,
    statistics: tuple[str, ...],
    applicability: MetricApplicability = "always",
) -> MetricDefinition:
    return MetricDefinition(name, label, unit, group, statistics, applicability)


_REPORT_METRICS = (
    _metric("offered", "Offered", "requests", "load", _SCALAR_STATISTICS),
    _metric("admitted", "Admitted", "requests", "load", _SCALAR_STATISTICS),
    _metric("succeeded", "Succeeded", "requests", "load", _SCALAR_STATISTICS),
    _metric("failed", "Failed", "requests", "load", _SCALAR_STATISTICS),
    _metric("cancelled", "Cancelled", "requests", "load", _SCALAR_STATISTICS),
    _metric("cancellation_rate", "Cancellation rate", "ratio", "load", _SCALAR_STATISTICS),
    _metric("policy_cancelled", "Policy-cancelled Attempts", "attempts", "load", _SCALAR_STATISTICS),
    _metric("policy_cancellation_rate", "Policy cancellation rate", "ratio", "load", _SCALAR_STATISTICS),
    _metric("rejected", "Rejected", "requests", "load", _SCALAR_STATISTICS),
    _metric("expired", "Expired", "requests", "load", _SCALAR_STATISTICS),
    _metric("success_rate", "Success rate", "ratio", "load", _SCALAR_STATISTICS),
    _metric(
        "goodput_qualified", "Qualified requests", "requests", "load", _SCALAR_STATISTICS
    ),
    _metric("workload_rps", "Request throughput", "req/s", "load", _SCALAR_STATISTICS),
    _metric("goodput_rate", "Goodput", "req/s", "load", _SCALAR_STATISTICS),
    _metric(
        "goodput_percentage", "Goodput percentage", "ratio", "load", _SCALAR_STATISTICS
    ),
    _metric(
        "total_prompt_tokens", "Total input tokens", "tokens", "load", _SCALAR_STATISTICS
    ),
    _metric(
        "total_new_prompt_tokens", "Total new input tokens", "tokens", "load",
        _SCALAR_STATISTICS, "cache",
    ),
    _metric(
        "total_cached_tokens", "Total cached input tokens", "tokens", "load",
        _SCALAR_STATISTICS, "cache",
    ),
    _metric(
        "total_completion_tokens", "Total output tokens", "tokens", "load",
        _SCALAR_STATISTICS,
    ),
    _metric(
        "mean_input_tokens", "Mean input tokens per request", "tokens/request", "load",
        _SCALAR_STATISTICS,
    ),
    _metric(
        "mean_output_tokens", "Mean output tokens per request", "tokens/request", "load",
        _SCALAR_STATISTICS,
    ),
    _metric(
        "workload_prompt", "Input throughput", "tokens/s", "load", _SCALAR_STATISTICS
    ),
    _metric(
        "workload_new_prompt", "New input throughput", "tokens/s", "load",
        _SCALAR_STATISTICS,
    ),
    _metric(
        "workload_cached_prompt", "Cached input throughput", "tokens/s", "load",
        _SCALAR_STATISTICS,
    ),
    _metric(
        "workload_completion", "Output throughput", "tokens/s", "load",
        _SCALAR_STATISTICS,
    ),
    _metric(
        "workload_total", "Total token throughput", "tokens/s", "load", _SCALAR_STATISTICS
    ),
    _metric("input_tokens", "Input tokens", "tokens", "distribution", _BASE_STATISTICS),
    _metric("output_tokens", "Output tokens", "tokens", "distribution", _BASE_STATISTICS),
    _metric("ttft", "TTFT", "ms", "distribution", _BASE_STATISTICS),
    _metric("tpot", "TPOT", "ms/token", "distribution", _TPOT_STATISTICS),
    _metric("itl", "ITL", "ms", "distribution", _BASE_STATISTICS),
    _metric("e2e", "E2EL", "ms", "distribution", _BASE_STATISTICS),
    _metric(
        "prefill_throughput", "Prefill throughput", "tokens/s", "distribution",
        _THROUGHPUT_STATISTICS,
    ),
    _metric(
        "decode_throughput", "Decode throughput", "tokens/s", "distribution",
        _THROUGHPUT_STATISTICS,
    ),
    _metric(
        "session_duration", "Session duration", "ms", "distribution", _BASE_STATISTICS,
        "session",
    ),
    _metric(
        "session_turns", "Session completed turns", "turns", "distribution",
        _BASE_STATISTICS, "session",
    ),
    _metric(
        "session_first_turn_ttft", "Session first-turn TTFT", "ms", "distribution",
        _BASE_STATISTICS, "session",
    ),
    _metric(
        "session_subsequent_turn_ttft", "Session subsequent-turn TTFT", "ms",
        "distribution", _BASE_STATISTICS, "session",
    ),
    _metric(
        "target_concurrency", "Target concurrency", "requests", "operational",
        _SCALAR_STATISTICS,
    ),
    _metric(
        "target_active_sessions", "Target active sessions", "sessions", "operational",
        _SCALAR_STATISTICS, "session",
    ),
    _metric("attempts", "Attempts", "attempts", "operational", _SCALAR_STATISTICS),
    _metric("retries", "Retries", "attempts", "operational", _SCALAR_STATISTICS),
    _metric(
        "token_cache_observable_requests", "Cache observable requests", "requests",
        "operational", _SCALAR_STATISTICS, "cache",
    ),
    _metric(
        "token_cache_hit_requests", "Cache hit requests", "requests", "operational",
        _SCALAR_STATISTICS, "cache",
    ),
    _metric(
        "token_cache_observation_rate", "Cache observation rate", "ratio", "operational",
        _SCALAR_STATISTICS, "cache",
    ),
    _metric(
        "token_cache_request_hit_rate", "Cache request hit rate", "ratio", "operational",
        _SCALAR_STATISTICS, "cache",
    ),
    _metric(
        "token_cache_token_hit_rate", "Cache token hit rate", "ratio", "operational",
        _SCALAR_STATISTICS, "cache",
    ),
    _metric(
        "successful_concurrency", "Successful request concurrency", "requests",
        "operational", _SCALAR_STATISTICS,
    ),
    _metric(
        "actual_in_flight_concurrency", "Actual in-flight concurrency", "requests",
        "operational", _SCALAR_STATISTICS,
    ),
    _metric(
        "actual_active_sessions", "Actual active sessions", "sessions", "operational",
        _SCALAR_STATISTICS, "session",
    ),
    _metric(
        "sessions_started", "Sessions started", "sessions", "operational",
        _SCALAR_STATISTICS, "session",
    ),
    _metric(
        "sessions_completed", "Sessions completed", "sessions", "operational",
        _SCALAR_STATISTICS, "session",
    ),
    _metric(
        "sessions_failed", "Sessions failed", "sessions", "operational",
        _SCALAR_STATISTICS, "session",
    ),
    _metric(
        "session_completed_turns_total", "Session completed turns total", "turns",
        "operational", _SCALAR_STATISTICS, "session",
    ),
    _metric(
        "session_expected_turns_total", "Session expected turns total", "turns",
        "operational", _SCALAR_STATISTICS, "session",
    ),
    _metric(
        "session_incomplete_count", "Incomplete sessions", "sessions", "operational",
        _SCALAR_STATISTICS, "session",
    ),
    _metric(
        "session_arrival_rate", "Session arrival rate", "sessions/s", "operational",
        _SCALAR_STATISTICS, "session",
    ),
    _metric(
        "session_success_rate", "Session success rate", "ratio", "operational",
        _SCALAR_STATISTICS, "session",
    ),
)

METRIC_CATALOG: Mapping[str, MetricDefinition] = MappingProxyType(
    {definition.name: definition for definition in _REPORT_METRICS}
)
REPORT_METRICS_BY_GROUP: Mapping[MetricGroup, tuple[str, ...]] = MappingProxyType(
    {
        group: tuple(
            definition.name for definition in _REPORT_METRICS if definition.group == group
        )
        for group in ("load", "distribution", "operational")
    }
)
METRIC_STATISTICS: Mapping[str, frozenset[str]] = MappingProxyType(
    {
        name: frozenset(definition.statistics)
        for name, definition in METRIC_CATALOG.items()
    }
)
METRIC_UNITS: Mapping[str, str] = MappingProxyType(
    {name: definition.unit for name, definition in METRIC_CATALOG.items()}
)
OPERATORS = frozenset({"<", "<=", ">", ">="})
_DURATION = re.compile(r"(?P<value>[0-9]+(?:\.[0-9]+)?)\s*(?P<unit>us|ms|s)", re.I)
_DURATION_TO_MS = {"us": 0.001, "ms": 1.0, "s": 1000.0}


@dataclass(frozen=True, slots=True)
class MetricCriterionSpec:
    metric: str
    statistic: str
    operator: str
    threshold: float
    unit: str

    @classmethod
    def parse(
        cls,
        *,
        metric: str,
        statistic: str,
        operator: str,
        threshold: str | int | float,
    ) -> "MetricCriterionSpec":
        normalized_metric = metric.strip().casefold()
        normalized_statistic = statistic.strip().casefold()
        normalized_operator = operator.strip()
        if normalized_metric not in METRIC_STATISTICS:
            raise ValueError(
                f"unknown metric {metric!r}; allowed: {', '.join(sorted(METRIC_STATISTICS))}"
            )
        allowed = METRIC_STATISTICS[normalized_metric]
        if normalized_statistic not in allowed:
            raise ValueError(
                f"unsupported statistic {statistic!r} for {normalized_metric}; "
                f"allowed: {', '.join(sorted(allowed))}"
            )
        if normalized_operator not in OPERATORS:
            raise ValueError(
                f"unsupported operator {operator!r}; allowed: {', '.join(sorted(OPERATORS))}"
            )
        unit = criterion_unit(normalized_metric, normalized_statistic)
        value = _threshold_value(threshold, unit)
        return cls(normalized_metric, normalized_statistic, normalized_operator, value, unit)


def criterion_unit(metric: str, statistic: str) -> str:
    if statistic in {"n", "eligible_n"}:
        return "samples"
    return METRIC_UNITS[metric]


def truncated_mean(values: tuple[float, ...]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    trim = int(len(ordered) * 0.1)
    retained = ordered[trim : len(ordered) - trim] if trim else ordered
    return sum(retained) / len(retained)


def validate_criteria_set(criteria: tuple[MetricCriterionSpec, ...]) -> tuple[MetricCriterionSpec, ...]:
    metrics = [item.metric for item in criteria]
    if len(metrics) != len(set(metrics)):
        raise ValueError("a metric may appear only once in one criterion set")
    return criteria


def _threshold_value(threshold: str | int | float, unit: str) -> float:
    if unit in {"ms", "ms/token"}:
        if not isinstance(threshold, str):
            raise ValueError("time metric threshold must be a duration string with us, ms, or s")
        match = _DURATION.fullmatch(threshold.strip())
        if match is None:
            raise ValueError("time metric threshold must be a duration string with us, ms, or s")
        value = float(match.group("value")) * _DURATION_TO_MS[match.group("unit").casefold()]
    else:
        if isinstance(threshold, bool) or not isinstance(threshold, (int, float)):
            raise ValueError("throughput metric threshold must be numeric")
        value = float(threshold)
    if not math.isfinite(value) or value < 0:
        raise ValueError("metric threshold must be finite and non-negative")
    return value


__all__ = [
    "METRIC_CATALOG",
    "METRIC_STATISTICS",
    "METRIC_UNITS",
    "REPORT_METRICS_BY_GROUP",
    "REPORT_STATISTIC_ORDER",
    "STATISTIC_LABELS",
    "MetricCriterionSpec",
    "MetricDefinition",
    "MetricGroup",
    "criterion_unit",
    "truncated_mean",
    "validate_criteria_set",
]
