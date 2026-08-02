from __future__ import annotations

import math
import json
import sqlite3
from collections.abc import Mapping as MappingABC
from typing import Mapping, NamedTuple

from perf_benchmark.core.models import CriteriaLogic, MetricName
from perf_benchmark.results.formulas import persisted_metric_values, workload_throughput_windows
from perf_benchmark.results.metric_points import insert_summary_metric_points
from perf_benchmark.results.models import (
    MetricDistribution,
    TrialSummary,
    metric_distribution_values,
)
from perf_benchmark.results.quality import MetricCriterion, calculate_goodput, evaluate_criteria
from perf_benchmark.results.schema import (
    ResultDatabase,
    canonical_json,
)


class TrialProjectionRequest(NamedTuple):
    trial_id: str
    duration_ns: int
    diagnostics: Mapping[str, object] | None = None


def _criteria(values: object) -> tuple[MetricCriterion, ...]:
    if values is None:
        return ()
    if not isinstance(values, (tuple, list)):
        raise TypeError("projection criteria must be an array")
    return tuple(
        item
        if isinstance(item, MetricCriterion)
        else MetricCriterion(str(item["metric"]), str(item["operator"]), float(item["threshold"]))
        for item in values
    )


class TrialProjection:
    def __init__(self, database: ResultDatabase) -> None:
        self.database = database

    def project(
        self,
        request: TrialProjectionRequest | str,
        **legacy: object,
    ) -> TrialSummary:
        legacy_policy = None
        if isinstance(request, str):
            legacy_policy = {
                key.removesuffix("_criteria"): value
                for key, value in legacy.items()
                if key not in {"duration_ns", "diagnostics"}
            }
            request = TrialProjectionRequest(
                request, legacy["duration_ns"], legacy.get("diagnostics", {})
            )
        trial_id = request.trial_id
        duration_ns = request.duration_ns
        diagnostics = request.diagnostics or {}
        if not trial_id or duration_ns <= 0 or not isinstance(diagnostics, MappingABC):
            raise ValueError("projection trial identity, duration, and diagnostics must be valid")
        with self.database.connect() as connection:
            connection.execute("BEGIN")
            row = connection.execute(
                "SELECT projection_policy_json FROM trials WHERE trial_id=?", (trial_id,)
            ).fetchone()
            policy = legacy_policy or (json.loads(row[0]) if row else {})
            if not isinstance(policy, dict):
                raise ValueError("trial projection policy must be a JSON object")
            goodput_criteria = _criteria(policy.get("goodput"))
            sweep_guard_criteria = _criteria(policy.get("sweep_guard"))
            sweep_guard_logic = CriteriaLogic(policy.get("sweep_guard_logic", CriteriaLogic.ALL))
            capacity_criteria = _criteria(policy.get("capacity"))
            capacity_logic = CriteriaLogic(policy.get("capacity_logic", CriteriaLogic.ALL))
            threshold_tolerance_pct = float(policy.get("threshold_tolerance_pct", 0))
            connection.execute(
                "UPDATE trials SET diagnostics_json=? WHERE trial_id=?",
                (diagnostics_json := canonical_json(diagnostics or {}), trial_id),
            )
            persisted_diagnostics = connection.execute(
                "SELECT diagnostics_json FROM trials WHERE trial_id=?", (trial_id,)
            ).fetchone()
            total, admitted, succeeded, rejected, expired, attempts, retries = connection.execute(
                "SELECT COUNT(*), SUM(attempt_count > 0), SUM(outcome = 'success'), "
                "SUM(outcome = 'rejected'), "
                "SUM(outcome = 'expired'), SUM(attempt_count), SUM(retry_count) "
                "FROM logical_requests WHERE trial_id = ? AND phase != 'warmup' "
                "AND outcome IS NOT NULL",
                (trial_id,),
            ).fetchone()
            succeeded, rejected, expired, admitted = (
                int(succeeded or 0),
                int(rejected or 0),
                int(expired or 0),
                int(admitted or 0),
            )
            token_row = connection.execute(
                """
                SELECT AVG(prompt_tokens), AVG(completion_tokens), SUM(completion_tokens),
                       SUM(prompt_tokens), SUM(completion_tokens), SUM(cached_tokens),
                       AVG(CASE WHEN completed_ns > started_ns
                                THEN completion_tokens / ((completed_ns-started_ns) / 1000000000.0)
                           END)
                FROM request_results
                WHERE trial_id = ? AND phase != 'warmup' AND outcome = 'success'
                """,
                (trial_id,),
            ).fetchone()
            duration_s = duration_ns / 1e9
            sessions_started, sessions_completed, sessions_failed = connection.execute(
                "SELECT COUNT(*), COALESCE(SUM(outcome = 'success'), 0), "
                "COALESCE(SUM(outcome = 'failed'), 0) FROM session_results "
                "WHERE trial_id = ? AND phase != 'warmup'",
                (trial_id,),
            ).fetchone()
            distributions = {name: _distribution(connection, trial_id, name) for name in MetricName}
            trial_values = {
                "request_throughput": succeeded / duration_s,
                "output_token_throughput": (token_row[2] or 0) / duration_s,
                **metric_distribution_values("ttft", distributions[MetricName.TTFT_MS]),
                **metric_distribution_values("e2e", distributions[MetricName.E2E_MS]),
                **metric_distribution_values("tpot", distributions[MetricName.TPOT_MS]),
                **metric_distribution_values(
                    MetricName.DECODE_THROUGHPUT.value,
                    distributions[MetricName.DECODE_THROUGHPUT],
                    descending=True,
                ),
            }
            summary = TrialSummary(
                total=total,
                succeeded=succeeded,
                failed=total - succeeded - rejected - expired,
                request_throughput=succeeded / duration_s,
                session_arrival_rate=sessions_started / duration_s,
                output_token_throughput=(token_row[2] or 0) / duration_s,
                mean_input_tokens=token_row[0],
                mean_output_tokens=token_row[1],
                ttft=distributions[MetricName.TTFT_MS],
                e2e=distributions[MetricName.E2E_MS],
                tpot=distributions[MetricName.TPOT_MS],
                itl=distributions[MetricName.ITL_MS],
                decode_throughput=distributions[MetricName.DECODE_THROUGHPUT],
                prefill_throughput=distributions[MetricName.PREFILL_THROUGHPUT],
                sessions_started=sessions_started,
                sessions_completed=sessions_completed,
                sessions_failed=sessions_failed,
                session_success_rate=(
                    sessions_completed / sessions_started if sessions_started else 0.0
                ),
                session_duration=distributions[MetricName.SESSION_DURATION_MS],
                goodput=calculate_goodput(
                    connection,
                    trial_id,
                    duration_s=duration_s,
                    succeeded=succeeded,
                    criteria=goodput_criteria,
                ),
                sweep_guard=evaluate_criteria(
                    trial_values,
                    sweep_guard_criteria,
                    sweep_guard_logic,
                    threshold_tolerance_pct=threshold_tolerance_pct,
                ),
                capacity=evaluate_criteria(
                    trial_values,
                    capacity_criteria,
                    capacity_logic,
                    threshold_tolerance_pct=threshold_tolerance_pct,
                ),
                total_prompt_tokens=token_row[3],
                total_completion_tokens=token_row[4],
                total_cached_tokens=token_row[5],
                total_new_prompt_tokens=max((token_row[3] or 0) - (token_row[5] or 0), 0),
                input_token_throughput=(token_row[3] or 0) / duration_s,
                cached_prompt_throughput=(token_row[5] or 0) / duration_s,
                new_prompt_throughput=max((token_row[3] or 0) - (token_row[5] or 0), 0)
                / duration_s,
                mean_output_throughput=token_row[6],
                total_token_throughput=((token_row[3] or 0) + (token_row[4] or 0)) / duration_s,
                decode_throughput_harmonic_mean=(
                    1000 / distributions[MetricName.TPOT_MS].mean
                    if distributions[MetricName.TPOT_MS].mean
                    else None
                ),
                avg_decoded_tokens_per_iter=None,
                approx_spec_acceptance_rate=None,
                workload_windows=workload_throughput_windows(
                    (
                        (int(row[0]), int(row[1] or 0), int(row[2] or 0), int(row[3] or 0))
                        for row in connection.execute(
                            "SELECT completed_ns, prompt_tokens, completion_tokens, cached_tokens "
                            "FROM request_results WHERE trial_id=? AND phase != 'warmup' "
                            "AND outcome='success' "
                            "AND prompt_tokens IS NOT NULL AND completion_tokens IS NOT NULL "
                            "ORDER BY completed_ns",
                            (trial_id,),
                        )
                    ),
                    duration_ns,
                ),
                duration_s=duration_s,
                rejected=rejected,
                expired=expired,
                attempts=int(attempts or 0),
                retries=int(retries or 0),
                offered=total,
                admitted=admitted,
                unmet_permits=connection.execute(
                    "SELECT COUNT(*) FROM arrival_facts "
                    "WHERE trial_id=? AND phase != 'warmup' AND kind='unmet_permit'",
                    (trial_id,),
                ).fetchone()[0],
            )
            insert_summary_metric_points(connection, trial_id, summary)
            connection.execute("DELETE FROM metric_samples WHERE trial_id=?", (trial_id,))
            connection.execute(
                "UPDATE trials SET status='completed', diagnostics_json=?, steady_duration_ns=?, "
                "completed_at=CURRENT_TIMESTAMP "
                "WHERE trial_id=?",
                ((persisted_diagnostics or (diagnostics_json,))[0], duration_ns, trial_id),
            )
            return summary


def _distribution(
    connection: sqlite3.Connection, trial_id: str, metric: MetricName
) -> MetricDistribution:
    query, params = persisted_metric_values(metric, trial_id)
    count, mean, square_mean, minimum, maximum = connection.execute(
        f"SELECT COUNT(*), AVG(value), AVG(value*value), MIN(value), MAX(value) FROM ({query})",
        params,
    ).fetchone()
    return MetricDistribution(
        count=count,
        mean=mean,
        std=math.sqrt(max(0.0, square_mean - mean * mean)) if count and mean is not None else None,
        minimum=minimum,
        maximum=maximum,
        p1=_percentile(connection, query, params, count, 1),
        p5=_percentile(connection, query, params, count, 5),
        p10=_percentile(connection, query, params, count, 10),
        p50=_percentile(connection, query, params, count, 50),
        p90=_percentile(connection, query, params, count, 90),
        p95=_percentile(connection, query, params, count, 95),
        p99=_percentile(connection, query, params, count, 99),
        trimmed_mean_10pct=(
            connection.execute(
                f"SELECT AVG(value) FROM (SELECT value FROM ({query}) ORDER BY value LIMIT ? OFFSET ?)",
                (
                    *params,
                    count - 2 * math.floor(count * 0.1),
                    math.floor(count * 0.1),
                ),
            ).fetchone()[0]
            if count
            else None
        ),
    )


def _percentile(
    connection: sqlite3.Connection,
    query: str,
    params: tuple[object, ...],
    count: int,
    percentile: float,
) -> float | None:
    if count == 0:
        return None
    lower, upper = math.floor(position := (count - 1) * percentile / 100), math.ceil(position)

    def value(offset: int) -> float:
        return connection.execute(
            f"SELECT value FROM ({query}) ORDER BY value LIMIT 1 OFFSET ?",
            (*params, offset),
        ).fetchone()[0]

    lower_value = value(lower)
    return (
        lower_value
        if upper == lower
        else lower_value + (value(upper) - lower_value) * (position - lower)
    )
