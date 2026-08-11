from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Mapping, Sequence

from perf_benchmark.results.quality import criterion_accepts
from perf_benchmark.results.formulas import FORMULA_VERSION
from perf_benchmark.results.metric_catalog import MetricCriterionSpec


@dataclass(frozen=True, slots=True)
class ProjectedCriteriaEvaluation:
    passed: bool
    qualified: bool
    values: Mapping[str, float]


def evaluate_projected_criteria(
    connection: sqlite3.Connection,
    trial_id: str,
    criteria: Sequence[Mapping[str, object]],
) -> ProjectedCriteriaEvaluation:
    return _evaluate_criteria(connection, trial_id, criteria, "projected_metric_points")


def evaluate_persisted_criteria(
    connection: sqlite3.Connection,
    trial_id: str,
    criteria: Sequence[Mapping[str, object]],
) -> ProjectedCriteriaEvaluation:
    """Evaluate canonical points while the formal projection is being published."""
    return _evaluate_criteria(connection, trial_id, criteria, "metric_points")


def _evaluate_criteria(
    connection: sqlite3.Connection,
    trial_id: str,
    criteria: Sequence[Mapping[str, object]],
    relation: str,
) -> ProjectedCriteriaEvaluation:
    values: dict[str, float] = {}
    checks: list[bool] = []
    qualified = True
    for criterion in criteria:
        metric = str(criterion["metric"])
        observed = _projected_value(
            connection,
            trial_id,
            metric,
            str(criterion["statistic"]),
            relation,
        )
        if observed is None:
            qualified = False
            checks.append(False)
            continue
        values[f"{metric}.{criterion['statistic']}"] = observed
        checks.append(
            criterion_accepts(
                str(criterion["operator"]),
                observed,
                _threshold(criterion),
            )
        )
    return ProjectedCriteriaEvaluation(all(checks), qualified, values)


def _projected_value(
    connection: sqlite3.Connection,
    trial_id: str,
    metric: str,
    statistic: str,
    relation: str,
) -> float | None:
    return _metric_point(
        connection,
        trial_id,
        metric,
        statistic,
        relation,
    )


def _metric_point(
    connection: sqlite3.Connection,
    trial_id: str,
    metric: str,
    statistic: str,
    relation: str,
) -> float | None:
    row = connection.execute(
        f"SELECT value FROM {relation} "
        "WHERE trial_id=? AND scope='trial' AND scope_id='' AND window='overall' "
        "AND metric=? AND statistic=? AND formula_version=? "
        "AND availability='available'",
        (trial_id, metric, statistic, FORMULA_VERSION),
    ).fetchone()
    return None if row is None or row[0] is None else float(row[0])


def _threshold(criterion: Mapping[str, object]) -> float:
    value = criterion["threshold"]
    if isinstance(value, str):
        return MetricCriterionSpec.parse(
            metric=str(criterion["metric"]),
            statistic=str(criterion["statistic"]),
            operator=str(criterion["operator"]),
            threshold=value,
        ).threshold
    return float(value)


__all__ = [
    "ProjectedCriteriaEvaluation",
    "evaluate_persisted_criteria",
    "evaluate_projected_criteria",
]
