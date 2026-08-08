from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Mapping, Sequence

from perf_benchmark.results.quality import criterion_accepts
from perf_benchmark.results.metric_catalog import MetricCriterionSpec


_METRIC_NAMES = {"e2el": "e2e"}
_DISTRIBUTION_STATISTICS = {
    "am": "mean",
    "mean": "mean",
    "median": "p50",
    "min": "minimum",
    "max": "maximum",
    "p90": "p90",
    "p95": "p95",
    "p99": "p99",
    "tm": "trimmed_mean_10pct",
}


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
    if metric == "tpot" and statistic in {"am", "twm"}:
        return _metric_point(connection, trial_id, metric, statistic, relation)
    if metric == "decode_throughput" and statistic in {"am", "hm", "twm"}:
        return _metric_point(connection, trial_id, metric, statistic, relation)
    projected_metric = _METRIC_NAMES.get(metric, metric)
    try:
        projected_statistic = _DISTRIBUTION_STATISTICS[statistic]
    except KeyError as error:
        raise ValueError(f"unsupported metric statistic: {metric}.{statistic}") from error
    return _metric_point(
        connection,
        trial_id,
        projected_metric,
        projected_statistic,
        relation,
    )


def _metric_point(
    connection: sqlite3.Connection,
    trial_id: str,
    metric: str,
    statistic: str,
    relation: str,
) -> float | None:
    availability = " AND availability='available'" if relation == "projected_metric_points" else ""
    row = connection.execute(
        f"SELECT value FROM {relation} "
        "WHERE trial_id=? AND scope='trial' AND scope_id='' AND window='overall' "
        f"AND metric=? AND statistic=?{availability}",
        (trial_id, metric, statistic),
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
