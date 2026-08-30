from __future__ import annotations

import math
from typing import Iterable

import numpy as np

from perf_benchmark.plugins.builtin.metrics.standard.catalog import MetricDefinition


def unavailable(definition: MetricDefinition, reason: str) -> dict:
    return {
        "unit": definition.unit,
        "availability": "unavailable",
        "unavailable_reason": reason,
        "source": None,
        "statistics": {name: None for name in definition.statistics},
    }


def scalar(
    definition: MetricDefinition,
    value: float | int | None,
    *,
    source: str | None = None,
    reason: str = "not_observed",
) -> dict:
    if value is None or not math.isfinite(float(value)):
        return unavailable(definition, reason)
    return {
        "unit": definition.unit,
        "availability": "available",
        "unavailable_reason": None,
        "source": source,
        "statistics": {"value": value},
    }


def distribution(
    definition: MetricDefinition,
    values: Iterable[float | int],
    *,
    eligible_n: int,
    weights: Iterable[float | int] | None = None,
    source: str | None = None,
) -> dict:
    samples = np.asarray(list(values), dtype=float)
    samples = samples[np.isfinite(samples)]
    if not len(samples):
        result = unavailable(definition, "no_samples")
        result["statistics"]["n"] = 0
        result["statistics"]["eligible_n"] = eligible_n
        result["source"] = source
        return result
    ordered = np.sort(samples)
    trim = int(len(ordered) * 0.1)
    trimmed = ordered[trim:len(ordered) - trim] if trim and trim * 2 < len(ordered) else ordered
    percentiles = np.percentile(samples, [1, 5, 10, 50, 90, 95, 99])
    statistics: dict[str, float | int | None] = {
        "n": int(len(samples)),
        "eligible_n": int(eligible_n),
        "am": float(np.mean(samples)),
        "std": float(np.std(samples)),
        "tm": float(np.mean(trimmed)),
        "p1": float(percentiles[0]),
        "p5": float(percentiles[1]),
        "p10": float(percentiles[2]),
        "p50": float(percentiles[3]),
        "p90": float(percentiles[4]),
        "p95": float(percentiles[5]),
        "p99": float(percentiles[6]),
        "min": float(np.min(samples)),
        "max": float(np.max(samples)),
    }
    if "hm" in definition.statistics:
        positive = samples[samples > 0]
        statistics["hm"] = (
            float(len(positive) / np.sum(1.0 / positive)) if len(positive) == len(samples) else None
        )
    if "twm" in definition.statistics:
        weight_values = np.asarray(list(weights or []), dtype=float)
        statistics["twm"] = (
            float(np.average(samples, weights=weight_values))
            if len(weight_values) == len(samples) and float(np.sum(weight_values)) > 0
            else None
        )
    return {
        "unit": definition.unit,
        "availability": "available",
        "unavailable_reason": None,
        "source": source,
        "statistics": statistics,
    }


def time_weighted(
    timeline: list[tuple[int, int]],
    start_ns: int,
    end_ns: int,
) -> float | None:
    if end_ns <= start_ns or not timeline:
        return None
    points = sorted((max(start_ns, int(at)), int(value)) for at, value in timeline)
    value = 0
    cursor = start_ns
    area = 0
    for at, next_value in points:
        bounded = min(max(at, start_ns), end_ns)
        area += value * max(0, bounded - cursor)
        cursor = max(cursor, bounded)
        value = next_value
    area += value * max(0, end_ns - cursor)
    return area / (end_ns - start_ns)


__all__ = ["distribution", "scalar", "time_weighted", "unavailable"]
