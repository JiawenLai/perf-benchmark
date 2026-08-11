from __future__ import annotations

import math
import sqlite3
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping
from perf_benchmark.core.models import CriteriaLogic
from perf_benchmark.results.models import (
    CriteriaSummary as CriteriaSummary,
    CriterionCheck as CriterionCheck,
    GoodputSummary as GoodputSummary,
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
    statistic: str | None = None

    def __post_init__(self) -> None:
        if not self.metric:
            raise ValueError("criterion metric must not be empty")
        if self.operator not in OPERATORS:
            raise ValueError(f"unsupported criterion operator: {self.operator}")
        if not math.isfinite(self.threshold) or self.threshold < 0:
            raise ValueError("criterion threshold must be finite and non-negative")

    def accepts(self, value: float) -> bool:
        return criterion_accepts(self.operator, value, self.threshold)

    @property
    def key(self) -> str:
        return self.metric if self.statistic is None else f"{self.metric}.{self.statistic}"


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
            FROM logical_requests logical
            JOIN (
              SELECT request_id
              FROM metric_samples
              WHERE trial_id=? AND ({" OR ".join(conditions)})
              GROUP BY request_id
              HAVING COUNT(DISTINCT metric)=?
            ) accepted ON accepted.request_id=logical.terminal_attempt_id
            WHERE logical.trial_id=? AND logical.phase!='warmup'
              AND logical.outcome='success'
            """,
            parameters,
        ).fetchone()[0]
    return GoodputSummary(
        qualified=qualified,
        rate=qualified / duration_s,
        percentage=(qualified / succeeded * 100 if succeeded else 0),
    )


def adjusted_threshold(operator: str, threshold: float, tolerance_pct: float) -> float:
    if tolerance_pct < 0 or tolerance_pct > 100:
        raise ValueError("threshold tolerance must be between 0 and 100 percent")
    direction = 1 if operator in {"<", "<="} else -1
    return threshold * (1 + direction * tolerance_pct / 100)


def evaluate_criteria(
    values: Mapping[str, float | None],
    criteria: tuple[MetricCriterion, ...],
    logic: CriteriaLogic,
    *,
    threshold_tolerance_pct: float = 0,
) -> CriteriaSummary:
    logic = CriteriaLogic(logic)
    checks = []
    for criterion in criteria:
        observed = values.get(criterion.key)
        threshold = adjusted_threshold(
            criterion.operator,
            criterion.threshold,
            threshold_tolerance_pct,
        )
        checks.append(
            CriterionCheck(
                criterion.metric,
                observed,
                criterion.operator,
                threshold,
                observed is not None
                and criterion_accepts(criterion.operator, observed, threshold),
                statistic=criterion.statistic,
            )
        )
    checks = tuple(checks)
    passed = (all if logic is CriteriaLogic.ALL else any)(item.passed for item in checks)
    return CriteriaSummary(passed=passed if checks else True, logic=logic, checks=checks)
