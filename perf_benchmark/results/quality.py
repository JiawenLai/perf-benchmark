from __future__ import annotations

import math
import sqlite3
from dataclasses import dataclass
from typing import Mapping


OPERATORS = {
    "<=": lambda value, threshold: value <= threshold,
    ">=": lambda value, threshold: value >= threshold,
    "<": lambda value, threshold: value < threshold,
    ">": lambda value, threshold: value > threshold,
}


@dataclass(frozen=True, slots=True)
class MetricCriterion:
    metric: str
    operator: str
    threshold: float

    def __post_init__(self) -> None:
        if not self.metric:
            raise ValueError("criterion metric must not be empty")
        if self.operator not in OPERATORS:
            raise ValueError(f"unsupported criterion operator: {self.operator}")
        if not math.isfinite(self.threshold) or self.threshold < 0:
            raise ValueError("criterion threshold must be finite and non-negative")

    def accepts(self, value: float) -> bool:
        return OPERATORS[self.operator](value, self.threshold)


@dataclass(frozen=True, slots=True)
class GoodputSummary:
    qualified: int
    rate: float
    percentage: float


@dataclass(frozen=True, slots=True)
class CriterionCheck:
    metric: str
    observed: float | None
    operator: str
    threshold: float
    passed: bool


@dataclass(frozen=True, slots=True)
class SlaSummary:
    passed: bool
    logic: str
    checks: tuple[CriterionCheck, ...]


@dataclass(frozen=True, slots=True)
class AccPoint:
    concurrency: float
    goodput: float
    passed: bool


def interpolate_acc_crossing(
    lower: AccPoint,
    upper: AccPoint,
    *,
    target: float | None = None,
    tolerance: float = 1.0,
) -> float:
    """Estimate the SLO crossing between a passing and failing trial.

    Goodput is monotonic only locally, so callers must provide adjacent points
    with `lower.passed` true and `upper.passed` false.  Linear interpolation
    keeps the planner deterministic and avoids another request run when the
    boundary is already within the requested tolerance.
    """
    if not lower.passed or upper.passed:
        raise ValueError("ACC crossing requires pass then fail points")
    if lower.concurrency >= upper.concurrency:
        raise ValueError("ACC points must be ordered by increasing concurrency")
    if tolerance <= 0 or not math.isfinite(tolerance):
        raise ValueError("tolerance must be positive and finite")
    if upper.concurrency - lower.concurrency <= tolerance:
        return float(lower.concurrency)
    if target is None:
        target = (lower.goodput + upper.goodput) / 2
    denominator = upper.goodput - lower.goodput
    if denominator == 0 or not math.isfinite(denominator):
        return float((lower.concurrency + upper.concurrency) / 2)
    fraction = max(0.0, min(1.0, (target - lower.goodput) / denominator))
    return lower.concurrency + fraction * (upper.concurrency - lower.concurrency)


def calculate_goodput(
    connection: sqlite3.Connection,
    trial_id: str,
    *,
    duration_s: float,
    succeeded: int,
    criteria: tuple[MetricCriterion, ...],
) -> GoodputSummary:
    if not criteria:
        qualified = succeeded
    else:
        conditions = []
        parameters: list[object] = [trial_id]
        for criterion in criteria:
            conditions.append(f"(metric=? AND value {criterion.operator} ?)")
            parameters.extend((criterion.metric, criterion.threshold))
        parameters.extend((len(criteria), trial_id))
        qualified = connection.execute(
            f"""
            SELECT COUNT(*)
            FROM request_results r
            JOIN (
              SELECT request_id
              FROM metric_samples
              WHERE trial_id=? AND ({' OR '.join(conditions)})
              GROUP BY request_id
              HAVING COUNT(DISTINCT metric)=?
            ) accepted ON accepted.request_id=r.request_id
            WHERE r.trial_id=? AND r.outcome='success'
            """,
            parameters,
        ).fetchone()[0]
    return GoodputSummary(
        qualified=qualified,
        rate=qualified / duration_s,
        percentage=(qualified / succeeded * 100 if succeeded else 0),
    )


def evaluate_sla(
    values: Mapping[str, float | None],
    criteria: tuple[MetricCriterion, ...],
    logic: str,
) -> SlaSummary:
    if logic not in {"all", "any"}:
        raise ValueError("SLA logic must be all or any")
    checks = tuple(
        CriterionCheck(
            criterion.metric,
            values.get(criterion.metric),
            criterion.operator,
            criterion.threshold,
            (
                values.get(criterion.metric) is not None
                and criterion.accepts(values[criterion.metric])
            ),
        )
        for criterion in criteria
    )
    passed = (all if logic == "all" else any)(item.passed for item in checks)
    return SlaSummary(passed=passed if checks else True, logic=logic, checks=checks)
