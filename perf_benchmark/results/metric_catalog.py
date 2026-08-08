from __future__ import annotations

import math
import re
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping


TIME_STATISTICS = frozenset({"mean", "median", "min", "max", "p90", "p95", "p99"})
TPOT_STATISTICS = frozenset({"am", "twm", "tm", "median", "min", "max", "p90", "p95", "p99"})
THROUGHPUT_STATISTICS = frozenset(
    {"am", "hm", "twm", "tm", "median", "min", "max", "p90", "p95", "p99"}
)
METRIC_STATISTICS: Mapping[str, frozenset[str]] = MappingProxyType(
    {
        "ttft": TIME_STATISTICS,
        "tpot": TPOT_STATISTICS,
        "itl": TIME_STATISTICS,
        "e2el": TIME_STATISTICS,
        "decode_throughput": THROUGHPUT_STATISTICS,
    }
)
METRIC_UNITS: Mapping[str, str] = MappingProxyType(
    {
        "ttft": "ms",
        "tpot": "ms",
        "itl": "ms",
        "e2el": "ms",
        "decode_throughput": "tokens/s",
    }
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
        unit = METRIC_UNITS[normalized_metric]
        value = _threshold_value(threshold, unit)
        return cls(normalized_metric, normalized_statistic, normalized_operator, value, unit)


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
    if unit == "ms":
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
    "METRIC_STATISTICS",
    "METRIC_UNITS",
    "MetricCriterionSpec",
    "truncated_mean",
    "validate_criteria_set",
]
