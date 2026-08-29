from __future__ import annotations

import hashlib
import json
import random
from collections import defaultdict
from statistics import fmean, median, pstdev, quantiles

from perf_benchmark.results.schema import ResultDatabase
from perf_benchmark.results.formulas import FORMULA_VERSION
from perf_benchmark.results.evidence import MAX_SWEEP_POINT_METRICS


_CRITERION_UNITS = {
    "request_throughput": "req/s",
    "output_token_throughput": "tokens/s",
    "decode_throughput": "tokens/s",
    "ttft": "ms",
    "e2e": "ms",
    "tpot": "ms/token",
    "itl": "ms",
}


def aggregate_repetitions(
    database: ResultDatabase,
    run_id: str,
    *,
    expected_repetitions: int,
    seed: int = 2024,
) -> None:
    if expected_repetitions <= 0:
        raise ValueError("expected_repetitions must be positive")
    with database.connect() as connection:
        rows = connection.execute(
            "SELECT trial_id, status, projection_policy_json FROM trials "
            "WHERE run_id=? ORDER BY trial_id",
            (run_id,),
        ).fetchall()
        groups: dict[str, list[tuple[str, str, int]]] = defaultdict(list)
        for trial_id, status, policy_json in rows:
            policy = json.loads(policy_json or "{}")
            point_id = policy.get("sweep_point_id")
            repetition = policy.get("repetition_index")
            if point_id is not None and isinstance(repetition, int):
                groups[str(point_id)].append((trial_id, status, repetition))
        for point_id, trials in groups.items():
            _aggregate_point(
                connection,
                point_id,
                trials,
                run_id=run_id,
                expected_repetitions=expected_repetitions,
                seed=seed,
            )


def _aggregate_point(connection, point_id, trials, *, run_id, expected_repetitions, seed):
    repetition_indexes = tuple(item[2] for item in trials)
    if (
        len(set(repetition_indexes)) != len(repetition_indexes)
        or any(index < 1 or index > expected_repetitions for index in repetition_indexes)
    ):
        raise ValueError(f"invalid repetition indexes for Sweep Point {point_id!r}")
    trials = sorted(trials, key=lambda item: item[2])
    trial_ids = tuple(item[0] for item in trials)
    placeholders = ",".join("?" for _ in trial_ids)
    qualified = {
        row[0] for row in connection.execute(
        f"SELECT trial_id FROM metric_points WHERE metric IN "
        f"('capacity_qualified', 'sweep_qualified') AND statistic='value' "
        f"AND value=1 AND trial_id IN ({placeholders}) GROUP BY trial_id "
        "HAVING COUNT(DISTINCT metric)=2", trial_ids,
        )
    }
    valid = [
        trial_id
        for trial_id, status, _ in trials
        if status == "completed" and trial_id in qualified
    ]
    anchor = min(trial_ids)
    connection.execute(
        "DELETE FROM metric_points WHERE trial_id=? AND scope='sweep-point' AND scope_id=?",
        (anchor, point_id),
    )
    values: dict[tuple[str, str, str, str], list[float]] = defaultdict(list)
    identities: set[tuple[str, str, str, str]] = set()
    required = _required_metrics(connection, trial_ids[0])
    for trial_id in trial_ids:
        for window, metric, statistic, value, unit in connection.execute(
            "SELECT window, metric, statistic, value, unit FROM metric_points "
            "WHERE trial_id=? AND scope='trial' AND formula_version=?",
            (trial_id, FORMULA_VERSION),
        ):
            identity = (window, metric, statistic, unit)
            identities.add(identity)
            if trial_id in valid and value is not None:
                values[identity].append(float(value))
    identities.update(
        ("overall", metric, statistic, unit)
        for (metric, statistic), unit in required.items()
    )
    output = []
    available_metrics = set()
    for window, metric, statistic, unit in sorted(identities):
        samples = values[(window, metric, statistic, unit)]
        counts = (len(samples), expected_repetitions, expected_repetitions - len(samples))
        if len(samples) < expected_repetitions:
            output.append(
                (
                    anchor, "sweep-point", point_id, window, metric,
                    f"{statistic}_median", None, unit, "repetition-v2", "unavailable",
                    "insufficient_metric_samples", *counts,
                )
            )
            continue
        available_metrics.add((metric, statistic))
        identity = f"{run_id}:{point_id}:{metric}:{statistic}:{seed}:{FORMULA_VERSION}"
        for name, value in _summary(samples, identity).items():
            output.append((
                anchor, "sweep-point", point_id, window, metric, f"{statistic}_{name}",
                value, unit, "repetition-v2", "available", None, *counts,
            ))
    valid_count = len(valid)
    missing_required = sorted(set(required).difference(available_metrics))
    qualified = valid_count == expected_repetitions and not missing_required
    reason = _point_unavailable_reason(
        connection,
        trial_ids,
        valid_count=valid_count,
        expected_repetitions=expected_repetitions,
        missing_required=bool(missing_required),
    )
    output.extend(
        (
            _fact(anchor, point_id, "repetition_valid", valid_count, "repetitions"),
            _fact(anchor, point_id, "repetition_expected", expected_repetitions, "repetitions"),
            _fact(
                anchor,
                point_id,
                "repetition_failed",
                expected_repetitions - valid_count,
                "repetitions",
            ),
            _fact(anchor, point_id, "repetition_qualified", qualified, "boolean", reason),
        )
    )
    if len(output) > MAX_SWEEP_POINT_METRICS:
        raise ValueError(
            f"Sweep Point {point_id!r} exceeds the supported metric fact bound "
            f"of {MAX_SWEEP_POINT_METRICS}"
        )
    connection.executemany(
        "INSERT INTO metric_points("
        "trial_id, scope, scope_id, window, metric, statistic, value, unit, formula_version, "
        "availability, unavailable_reason, valid_sample_count, expected_sample_count, missing_sample_count"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        output,
    )


def _fact(anchor, point_id, metric, value, unit, reason=None):
    return (
        anchor, "sweep-point", point_id, "overall", metric, "value",
        float(value), unit, "repetition-v2", "available", reason, None, None, None,
    )


def _required_metrics(connection, trial_id: str) -> dict[tuple[str, str], str]:
    policy = json.loads(connection.execute(
        "SELECT projection_policy_json FROM trials WHERE trial_id=?", (trial_id,)
    ).fetchone()[0] or "{}")
    return {
        _criterion_identity(criterion): _criterion_unit(criterion)
        for criterion in policy.get("slo") or ()
    }


def _criterion_identity(criterion: dict[str, object]) -> tuple[str, str]:
    name = str(criterion.get("metric", ""))
    statistic = criterion.get("statistic")
    if not isinstance(statistic, str) or not statistic:
        raise ValueError("trial metric criterion requires a canonical statistic")
    return name, statistic


def _criterion_unit(criterion: dict[str, object]) -> str:
    if unit := criterion.get("unit"):
        return str(unit)
    metric, _ = _criterion_identity(criterion)
    try:
        return _CRITERION_UNITS[metric]
    except KeyError as error:
        raise ValueError(f"unsupported required Sweep Point metric {metric!r}") from error


def _point_unavailable_reason(
    connection, trial_ids, *, valid_count, expected_repetitions, missing_required
):
    if valid_count == expected_repetitions:
        return "missing_required_metric" if missing_required else None
    placeholders = ",".join("?" for _ in trial_ids)
    unavailable = dict.fromkeys(
        row[0] for row in connection.execute(
            f"SELECT metric FROM metric_points WHERE trial_id IN ({placeholders}) AND "
            "scope='trial' AND statistic='value' AND value=0 AND "
            "metric IN ('steady_state_available', 'client_healthy')", trial_ids,
        )
    )
    return next((reason for metric, reason in (
        ("steady_state_available", "unavailable_steady_window"),
        ("client_healthy", "client_unhealthy"),
    ) if metric in unavailable), "insufficient_valid_repetitions")


def _summary(samples: list[float], point_id: str) -> dict[str, float]:
    ordered = sorted(samples)
    center = median(ordered)
    mean = fmean(ordered)
    result = {
        "median": center,
        "mean": mean,
        "mad": median(abs(value - center) for value in ordered),
        "cv": pstdev(ordered) / abs(mean) if mean else 0.0,
        "min": ordered[0],
        "max": ordered[-1],
        "trimmed_mean_10pct": fmean(
            ordered[(cut := int(len(ordered) * 0.1)):len(ordered) - cut] or ordered
        ),
    }
    rng = random.Random(hashlib.sha256(point_id.encode()).digest())
    estimates = sorted(median(rng.choice(ordered) for _ in ordered) for _ in range(2000))
    confidence = quantiles(estimates, n=40, method="inclusive")
    result.update(
        bootstrap_median_ci_lower=confidence[0],
        bootstrap_median_ci_upper=confidence[-1],
    )
    return result
