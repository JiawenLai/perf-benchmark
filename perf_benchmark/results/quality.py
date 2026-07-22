from __future__ import annotations

import math
import sqlite3
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping
from perf_benchmark.core.models import CriteriaLogic
from perf_benchmark.results.models import (
    CriterionCheck as CriterionCheck,
    GoodputSummary as GoodputSummary,
    SlaSummary as SlaSummary,
)


OPERATORS = MappingProxyType(
    {
        "<=": lambda value, threshold: value <= threshold,
        ">=": lambda value, threshold: value >= threshold,
        "<": lambda value, threshold: value < threshold,
        ">": lambda value, threshold: value > threshold,
    }
)


def criterion_accepts(operator: str, value: float, threshold: float) -> bool:
    return OPERATORS[operator](value, threshold)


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
        return criterion_accepts(self.operator, value, self.threshold)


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
              WHERE trial_id=? AND ({" OR ".join(conditions)})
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
    logic: CriteriaLogic,
) -> SlaSummary:
    logic = CriteriaLogic(logic)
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
    passed = (all if logic is CriteriaLogic.ALL else any)(item.passed for item in checks)
    return SlaSummary(passed=passed if checks else True, logic=logic, checks=checks)
