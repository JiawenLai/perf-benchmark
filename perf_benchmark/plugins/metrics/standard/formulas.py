from __future__ import annotations

import math

from perf_benchmark.core.models import MetricValue
from perf_benchmark.plugins.metrics.standard.catalog import MetricDefinition


def unavailable(definition: MetricDefinition, reason: str) -> MetricValue:
    return MetricValue(
        unit=definition.unit,
        availability="unavailable",
        unavailable_reason=reason,
        source=None,
        statistics={name: None for name in definition.statistics},
    )


def scalar(
    definition: MetricDefinition,
    value: float | int | None,
    *,
    source: str | None = None,
    reason: str = "not_observed",
) -> MetricValue:
    if value is None or not math.isfinite(float(value)):
        return unavailable(definition, reason)
    return MetricValue(
        unit=definition.unit,
        availability="available",
        unavailable_reason=None,
        source=source,
        statistics={"value": value},
    )


__all__ = ["scalar", "unavailable"]
