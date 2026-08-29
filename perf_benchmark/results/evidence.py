"""Canonical, validated read-side facts for persisted results."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path


SUPPORTED_SWEEP_POINT_FORMULA_VERSIONS = frozenset({"repetition-v2"})
# Catalog × 5 windows × 9 repetition summaries plus overall TrialReportSummary scalars.
MAX_SWEEP_POINT_METRICS = 16_384

@dataclass(frozen=True, slots=True)
class SweepPointMetricEvidence:
    window: str
    metric: str
    statistic: str
    statistic_kind: str
    statistic_source: str
    value: float | None
    unit: str
    formula_version: str
    availability: str
    unavailable_reason: str | None
    valid_sample_count: int | None
    expected_sample_count: int | None
    missing_sample_count: int | None


@dataclass(frozen=True, slots=True)
class SweepPointEvidence:
    point_id: str
    anchor_trial_id: str
    formula_version: str
    metrics: tuple[SweepPointMetricEvidence, ...]
    point_qualified: bool | None


def metric_row(item: SweepPointMetricEvidence) -> tuple[object, ...]:
    """Return the canonical persisted metric columns for report projections."""
    return (
        item.window,
        item.metric,
        item.statistic,
        item.value,
        item.unit,
        item.formula_version,
        item.availability,
        item.unavailable_reason,
        item.valid_sample_count,
        item.expected_sample_count,
        item.missing_sample_count,
    )


def comparison_metric_row(item: SweepPointMetricEvidence) -> tuple[object, ...]:
    return (
        item.metric,
        item.statistic,
        item.value,
        item.availability,
        item.unavailable_reason,
        item.valid_sample_count,
        item.expected_sample_count,
        item.missing_sample_count,
    )


def remote_metric_facts(evidence: SweepPointEvidence) -> Iterator[dict[str, object]]:
    """Yield the canonical remote representation from validated typed evidence."""

    for item in evidence.metrics:
        yield {
            "point_id": evidence.point_id,
            "window": item.window,
            "metric": item.metric,
            "statistic": item.statistic,
            "value": item.value,
            "unit": item.unit,
            "formula_version": item.formula_version,
            "availability": item.availability,
            "unavailable_reason": item.unavailable_reason,
            "valid_sample_count": item.valid_sample_count,
            "expected_sample_count": item.expected_sample_count,
            "missing_sample_count": item.missing_sample_count,
        }


def read_sweep_point_evidence(
    database: str | Path | object,
    point_id: str,
    *,
    batch_size: int = 1000,
) -> SweepPointEvidence:
    """Read and validate one point without decoding it in each consumer."""

    if batch_size <= 0:
        raise ValueError("Sweep Point evidence batch_size must be positive")
    path = getattr(database, "path", database)
    connection = sqlite3.connect(path)
    try:
        cursor = connection.execute(
            "SELECT trial_id, window, metric, statistic, value, unit, formula_version, "
            "availability, unavailable_reason, valid_sample_count, expected_sample_count, "
            "missing_sample_count FROM metric_points WHERE scope='sweep-point' AND scope_id=? "
            "ORDER BY window, metric, statistic",
            (point_id,),
        )
        rows: list[tuple[object, ...]] = []
        while batch := cursor.fetchmany(batch_size):
            if len(rows) + len(batch) > MAX_SWEEP_POINT_METRICS:
                raise ValueError(
                    f"Sweep Point {point_id!r} exceeds the supported metric fact bound "
                    f"of {MAX_SWEEP_POINT_METRICS}"
                )
            rows.extend(batch)
        if not rows:
            raise KeyError(f"Sweep Point not found: {point_id}")
        anchor_trial_id = str(rows[0][0])
        formula_versions = {str(row[6]) for row in rows}
        if len(formula_versions) != 1 or not formula_versions <= SUPPORTED_SWEEP_POINT_FORMULA_VERSIONS:
            raise ValueError(
                f"unsupported Sweep Point evidence formula version(s): "
                f"{sorted(formula_versions)!r}"
            )
        formula_version = next(iter(formula_versions))
        metrics = tuple(
            _metric_from_row(row, formula_version, anchor_trial_id, point_id)
            for row in rows
        )
        identities = [(item.window, item.metric, item.statistic) for item in metrics]
        if len(set(identities)) != len(identities):
            raise ValueError(f"duplicate Sweep Point metric fact for {point_id!r}")
        qualification = _find_metric(metrics, "repetition_qualified")
        point_qualified = None if qualification is None else _boolean_fact(qualification)
        for name in ("repetition_valid", "repetition_expected", "repetition_failed"):
            fact = _find_metric(metrics, name)
            if fact is not None and fact.value is not None:
                _integer_fact(fact)
        _validate_sample_facts(metrics, point_id)
        if qualification is None:
            raise ValueError(f"Sweep Point {point_id!r} has no qualification fact")
        return SweepPointEvidence(point_id, anchor_trial_id, formula_version, metrics, point_qualified)
    finally:
        connection.close()


def iter_sweep_point_evidence(
    database: str | Path | object,
    *,
    run_id: str | None = None,
    batch_size: int = 1000,
) -> Iterator[SweepPointEvidence]:
    """Yield points in database order while retaining only one point in memory."""

    if batch_size <= 0:
        raise ValueError("Sweep Point evidence batch_size must be positive")
    path = getattr(database, "path", database)
    connection = sqlite3.connect(path)
    try:
        if run_id is None:
            cursor = connection.execute(
                "SELECT DISTINCT scope_id FROM metric_points WHERE scope='sweep-point' "
                "ORDER BY scope_id"
            )
        else:
            cursor = connection.execute(
                "SELECT DISTINCT p.scope_id FROM metric_points p JOIN trials t ON t.trial_id=p.trial_id "
                "WHERE p.scope='sweep-point' AND t.run_id=? ORDER BY p.scope_id",
                (run_id,),
            )
        while batch := cursor.fetchmany(batch_size):
            for (point_id,) in batch:
                yield read_sweep_point_evidence(path, str(point_id), batch_size=batch_size)
    finally:
        connection.close()


def _metric_from_row(
    row: tuple[object, ...], formula_version: str, anchor_trial_id: str, point_id: str
) -> SweepPointMetricEvidence:
    (
        trial_id,
        window,
        metric,
        statistic,
        value,
        unit,
        _row_formula,
        availability,
        reason,
        valid,
        expected,
        missing,
    ) = row
    if str(trial_id) != anchor_trial_id:
        raise ValueError(f"Sweep Point {point_id!r} has inconsistent anchor Trial IDs")
    if availability not in {"available", "unavailable"}:
        raise ValueError(f"invalid Sweep Point metric availability: {availability!r}")
    if availability == "available" and value is None:
        raise ValueError(f"available Sweep Point metric {metric!r} has no value")
    if availability == "unavailable" and value is not None:
        raise ValueError(f"unavailable Sweep Point metric {metric!r} has a value")
    counts = tuple(_sample_count(item, metric) for item in (valid, expected, missing))
    if any(item is not None and item < 0 for item in counts):
        raise ValueError(f"negative Sweep Point sample count for metric {metric!r}")
    if any(item is not None for item in counts) and any(item is None for item in counts):
        raise ValueError(f"partial Sweep Point sample counts for metric {metric!r}")
    if counts[0] is not None and (counts[0] > counts[1] or counts[0] + counts[2] != counts[1]):
        raise ValueError(f"inconsistent Sweep Point sample counts for metric {metric!r}")
    statistic = str(statistic)
    kind, source = _statistic_kind(statistic)
    return SweepPointMetricEvidence(
        str(window), str(metric), statistic, kind, source,
        None if value is None else float(value), str(unit),
        formula_version, str(availability), None if reason is None else str(reason), *counts,
    )


def _statistic_kind(statistic: str) -> tuple[str, str]:
    for suffix in (
        "bootstrap_median_ci_lower", "bootstrap_median_ci_upper", "trimmed_mean_10pct",
        "median", "mean", "mad", "cv", "min", "max",
    ):
        if statistic.endswith(f"_{suffix}"):
            return suffix, statistic[: -(len(suffix) + 1)]
    return statistic, statistic


def _sample_count(value, metric: str) -> int | None:
    if value is None:
        return None
    number = float(value)
    if not number.is_integer():
        raise ValueError(f"non-integral Sweep Point sample count for metric {metric!r}")
    return int(number)


def _find_metric(
    metrics: tuple[SweepPointMetricEvidence, ...], name: str
) -> SweepPointMetricEvidence | None:
    return next((item for item in metrics if item.metric == name and item.statistic == "value"), None)


def _validate_sample_facts(metrics: tuple[SweepPointMetricEvidence, ...], point_id: str) -> None:
    facts = {
        item.metric: item
        for item in metrics
        if item.window == "overall" and item.statistic == "value"
    }
    values = [facts.get(name).value if facts.get(name) is not None else None for name in (
        "repetition_valid", "repetition_expected", "repetition_failed"
    )]
    if any(value is not None for value in values) and any(value is None for value in values):
        raise ValueError(f"Sweep Point {point_id!r} has incomplete point sample facts")
    if values[0] is not None and (values[0] < 0 or values[1] < 0 or values[2] < 0 or values[0] + values[2] != values[1]):
        raise ValueError(f"Sweep Point {point_id!r} has inconsistent point sample facts")


def _integer_fact(item: SweepPointMetricEvidence) -> int:
    if item.value is None or not item.value.is_integer():
        raise ValueError(f"Sweep Point fact {item.metric!r} is not an integer")
    return int(item.value)


def _boolean_fact(item: SweepPointMetricEvidence) -> bool:
    if item.value is None or item.value not in {0.0, 1.0}:
        raise ValueError(f"Sweep Point qualification fact {item.metric!r} is not boolean")
    return bool(item.value)
