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
