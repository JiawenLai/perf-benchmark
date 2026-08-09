from __future__ import annotations

import math
import json
import sqlite3
from collections.abc import Mapping as MappingABC
from typing import Mapping, NamedTuple

from perf_benchmark.core.models import CriteriaLogic, MetricName
from perf_benchmark.results.formulas import (
    FORMULA_VERSION,
    persisted_metric_values,
    workload_throughput_windows,
)
from perf_benchmark.results.metric_points import insert_summary_metric_points
from perf_benchmark.results import occupancy
from perf_benchmark.results.models import (
    MetricDistribution,
    TrialSummary,
    metric_distribution_values,
)
from perf_benchmark.results.quality import MetricCriterion, calculate_goodput, evaluate_criteria
from perf_benchmark.results.metric_catalog import MetricCriterionSpec
from perf_benchmark.results.trial_criteria import evaluate_persisted_criteria
from perf_benchmark.results.schema import (
    ResultDatabase,
    canonical_json,
)


class TrialProjectionRequest(NamedTuple):
    trial_id: str
    duration_ns: int
    diagnostics: Mapping[str, object] | None = None
    persist_diagnostics: bool = True
    preserve_metric_samples: bool = False


def _criteria(values: object, *, require_statistic: bool = False) -> tuple[MetricCriterion, ...]:
    if values is None:
        return ()
    if not isinstance(values, (tuple, list)):
        raise TypeError("projection criteria must be an array")
    criteria: list[MetricCriterion] = []
    for item in values:
        if isinstance(item, MetricCriterion):
            criteria.append(item)
            continue
        if not isinstance(item, MappingABC):
            raise TypeError("projection criterion must be an object")
        if "statistic" in item:
            spec = MetricCriterionSpec.parse(
                metric=str(item["metric"]),
                statistic=str(item["statistic"]),
                operator=str(item["operator"]),
                threshold=item["threshold"],
            )
            criteria.append(
                MetricCriterion(spec.metric, spec.operator, spec.threshold, spec.statistic)
            )
        else:
            if require_statistic:
                raise ValueError("trial metric criterion requires a canonical statistic")
            criteria.append(
                MetricCriterion(
                    str(item["metric"]), str(item["operator"]), float(item["threshold"])
                )
            )
    return tuple(criteria)


class TrialProjection:
    def __init__(self, database: ResultDatabase) -> None:
        self.database = database

    def project(self, request: TrialProjectionRequest) -> TrialSummary:
        if not isinstance(request, TrialProjectionRequest):
            raise TypeError("projection requires a TrialProjectionRequest")
        trial_id = request.trial_id
        duration_ns = request.duration_ns
        diagnostics = request.diagnostics if request.diagnostics is not None else {}
        if not trial_id or duration_ns <= 0 or not isinstance(diagnostics, MappingABC):
            raise ValueError("projection trial identity, duration, and diagnostics must be valid")
        with self.database.connect() as connection:
            connection.execute("BEGIN")
            row = connection.execute(
                "SELECT projection_policy_json, workload_kind, workload_config_json, "
                "measured_start_ns, measured_end_ns "
                "FROM trials WHERE trial_id=?", (trial_id,)
            ).fetchone()
            if row is None:
                raise ValueError(f"unknown trial: {trial_id}")
            policy = json.loads(row[0])
            if not isinstance(policy, dict):
                raise ValueError("trial projection policy must be a JSON object")
            goodput_criteria, sweep_guard_criteria, sweep_guard_logic, capacity_criteria, capacity_logic, threshold_tolerance_pct = (
                _criteria(policy.get("goodput")),
                _criteria(policy.get("sweep_guard"), require_statistic=True),
                CriteriaLogic(policy.get("sweep_guard_logic", CriteriaLogic.ALL)),
                _criteria(policy.get("capacity"), require_statistic=True),
                CriteriaLogic(policy.get("capacity_logic", CriteriaLogic.ALL)),
                float(policy.get("threshold_tolerance_pct", 0)),
            )
            workload_kind, workload_config = row[1], json.loads(row[2])
            measured_bounds = (
                (int(row[3]), int(row[4]))
                if row[3] is not None and row[4] is not None
                else (0, max(1, duration_ns))
            )
            measured_start_ns, measured_end_ns = measured_bounds
            duration_ns = measured_end_ns - measured_start_ns
            steady_policy = policy.get("steady") or {
                "kind": "occupancy_v1",
                "min_occupancy_ratio": 0.9,
                "min_duration_s": 1.0,
                "fallback": "unavailable",
            }
            occupancy_result = occupancy.project(
                connection,
                trial_id,
                measured_bounds,
                workload_kind,
                workload_config,
                steady_policy,
            )
            steady_bounds = occupancy_result["bounds_ns"]
            quality_qualified = (
                occupancy_result["threshold"] is None or steady_bounds is not None
            )
            client_healthy = bool(
                (diagnostics.get("client_health") or {}).get("healthy", True)
            )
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
                           END),
                       COUNT(cached_tokens),
                       SUM(CASE WHEN cached_tokens > 0 THEN 1 ELSE 0 END),
                       SUM(CASE WHEN cached_tokens IS NOT NULL AND prompt_tokens > 0
                                THEN cached_tokens ELSE 0 END),
                       SUM(CASE WHEN cached_tokens IS NOT NULL AND prompt_tokens > 0
                                THEN prompt_tokens ELSE 0 END),
                       SUM(CASE WHEN completion_tokens > 1 AND first_output_ns IS NOT NULL
                                      AND completed_ns > first_output_ns
                                THEN completion_tokens - 1 ELSE 0 END),
                       SUM(CASE WHEN completion_tokens > 1 AND first_output_ns IS NOT NULL
                                      AND completed_ns > first_output_ns
                                THEN (completion_tokens - 1) * (completion_tokens - 1)
                                     / ((completed_ns-first_output_ns) / 1000000000.0)
                                ELSE 0 END)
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
            session_turns = connection.execute(
                "SELECT COALESCE(SUM(turns_completed), 0), "
                "COALESCE(SUM(turns_started), 0), "
                "COALESCE(SUM(outcome != 'success'), 0) FROM session_results "
                "WHERE trial_id=? AND phase != 'warmup'",
                (trial_id,),
            ).fetchone()
            expected_turns = connection.execute(
                "SELECT COUNT(*), COALESCE(SUM(value), 0) FROM metric_points "
                "WHERE trial_id=? AND scope='session' AND metric='session_expected_turns' "
                "AND statistic='value' AND formula_version='event-v1'",
                (trial_id,),
            ).fetchone()
            session_first_ttft = (
                _session_turn_distribution(connection, trial_id, first=True, bounds_ns=None)
                if sessions_started
                else None
            )
            session_subsequent_ttft = (
                _session_turn_distribution(connection, trial_id, first=False, bounds_ns=None)
                if sessions_started
                else None
            )
            session_cache_by_turn = (
                _session_cache_by_turn(connection, trial_id) if sessions_started else None
            )
            distributions = {name: _distribution(connection, trial_id, name) for name in MetricName}
            steady_distributions = (
                {
                    name: _distribution(connection, trial_id, name, steady_bounds)
                    for name in MetricName
                }
                if steady_bounds is not None
                else None
            )
            workload_windows = workload_throughput_windows(
                (
                    (
                        int(item[0]) - measured_start_ns,
                        int(item[1] or 0),
                        int(item[2] or 0),
                        int(item[3] or 0),
                    )
                    for item in connection.execute(
                        "SELECT completed_ns, prompt_tokens, completion_tokens, cached_tokens "
                        "FROM request_results WHERE trial_id=? AND phase != 'warmup' "
                        "AND outcome='success' AND prompt_tokens IS NOT NULL "
                        "AND completion_tokens IS NOT NULL ORDER BY completed_ns",
                        (trial_id,),
                    )
                    if row[3] is None or int(item[0]) <= measured_end_ns
                ),
                duration_ns,
                (
                    None
                    if steady_bounds is None
                    else (
                        steady_bounds[0] - measured_start_ns,
                        steady_bounds[1] - measured_start_ns,
                    )
                ),
            )
            use_steady_quality = occupancy_result["threshold"] is not None
            quality_window = workload_windows.get("steady") if use_steady_quality else None
            quality_distributions = steady_distributions if quality_window is not None else distributions
            steady_values = quality_window or workload_windows.get("overall", {})
            tpot_distribution = (quality_distributions or {}).get(
                MetricName.TPOT_MS, _empty_distribution()
            )
            decode_distribution = (quality_distributions or {}).get(
                MetricName.DECODE_THROUGHPUT, _empty_distribution()
            )
            token_weighted_tpot = connection.execute(
                "SELECT SUM((completed_ns-first_output_ns)/1000000.0) / "
                "SUM(completion_tokens-1) FROM request_results "
                "WHERE trial_id=? AND phase!='warmup' AND outcome='success' "
                "AND first_output_ns IS NOT NULL AND completed_ns>first_output_ns "
                "AND completion_tokens>1",
                (trial_id,),
            ).fetchone()[0]
            trial_values = {
                "request_throughput": steady_values.get("rps"),
                "output_token_throughput": steady_values.get("completion"),
                **metric_distribution_values(
                    "ttft",
                    (quality_distributions or {}).get(MetricName.TTFT_MS, _empty_distribution()),
                ),
                **metric_distribution_values(
                    "e2el",
                    (quality_distributions or {}).get(MetricName.E2E_MS, _empty_distribution()),
                ),
                **metric_distribution_values(
                    "itl",
                    (quality_distributions or {}).get(MetricName.ITL_MS, _empty_distribution()),
                ),
                **metric_distribution_values(
                    "tpot",
                    tpot_distribution,
                ),
                **metric_distribution_values(
                    MetricName.DECODE_THROUGHPUT.value,
                    decode_distribution,
                    descending=True,
                ),
                "tpot.twm": token_weighted_tpot,
                "decode_throughput.hm": (
                    1000 / tpot_distribution.mean if tpot_distribution.mean else None
                ),
                "decode_throughput.twm": (
                    token_row[12] / token_row[11]
                    if token_row[11] and token_row[12] is not None
                    else None
                ),
            }
            capacity_quality = evaluate_criteria(
                trial_values,
                capacity_criteria,
                capacity_logic,
                threshold_tolerance_pct=threshold_tolerance_pct,
            )
            sweep_quality = evaluate_criteria(
                trial_values,
                sweep_guard_criteria,
                sweep_guard_logic,
                threshold_tolerance_pct=threshold_tolerance_pct,
            )
            capacity_quality = (
                capacity_quality.__class__(False, capacity_quality.logic, capacity_quality.checks)
                if not quality_qualified and capacity_quality.checks else capacity_quality
            )
            sweep_quality = (
                sweep_quality.__class__(False, sweep_quality.logic, sweep_quality.checks)
                if not quality_qualified and sweep_quality.checks else sweep_quality
            )
            summary = TrialSummary(
                total=total,
                succeeded=succeeded,
                failed=total - succeeded - rejected - expired,
                request_throughput=workload_windows.get("overall", {}).get("rps", 0.0),
                session_arrival_rate=sessions_started / duration_s,
                output_token_throughput=workload_windows.get("overall", {}).get(
                    "completion", 0.0
                ),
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
                sweep_guard=sweep_quality,
                capacity=capacity_quality,
                total_prompt_tokens=token_row[3],
                total_completion_tokens=token_row[4],
                total_cached_tokens=token_row[5],
                total_new_prompt_tokens=max((token_row[3] or 0) - (token_row[5] or 0), 0),
                input_token_throughput=workload_windows.get("overall", {}).get("prompt", 0.0),
                cached_prompt_throughput=workload_windows.get("overall", {}).get(
                    "cached_prompt", 0.0
                ),
                new_prompt_throughput=workload_windows.get("overall", {}).get(
                    "new_prompt", 0.0
                ),
                mean_output_throughput=token_row[6],
                total_token_throughput=workload_windows.get("overall", {}).get("total", 0.0),
                decode_throughput_harmonic_mean=(
                    1000 / distributions[MetricName.TPOT_MS].mean
                    if distributions[MetricName.TPOT_MS].mean
                    else None
                ),
                decode_throughput_token_weighted_mean=(
                    token_row[12] / token_row[11]
                    if token_row[11] and token_row[12] is not None
                    else None
                ),
                token_cache_observable_requests=int(token_row[7] or 0),
                token_cache_hit_requests=int(token_row[8] or 0),
                token_cache_observation_rate=(
                    (token_row[7] or 0) / succeeded if succeeded else None
                ),
                token_cache_request_hit_rate=(
                    (token_row[8] or 0) / token_row[7] if token_row[7] else None
                ),
                token_cache_token_hit_rate=(
                    token_row[9] / token_row[10] if token_row[10] else None
                ),
                session_first_turn_ttft=session_first_ttft,
                session_subsequent_turn_ttft=session_subsequent_ttft,
                session_completed_turns_total=int(session_turns[0]),
                session_expected_turns_total=(
                    int(expected_turns[1])
                    if sessions_started and expected_turns[0] == sessions_started
                    else None
                ),
                session_incomplete_count=int(session_turns[2]),
                session_cache_by_turn=session_cache_by_turn,
                avg_decoded_tokens_per_iter=None,
                approx_spec_acceptance_rate=None,
                workload_windows=workload_windows,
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
                target_concurrency=occupancy_result["target_concurrency"],
                target_active_sessions=occupancy_result["target_active_sessions"],
                overall_successful_concurrency=occupancy.concurrency(
                    connection, trial_id, measured_bounds, "successful_requests"
                ),
                steady_successful_concurrency=(
                    occupancy.concurrency(
                        connection, trial_id, measured_bounds, "successful_requests", steady_bounds
                    )
                    if steady_bounds is not None
                    else None
                ),
                overall_actual_in_flight_concurrency=occupancy.concurrency(
                    connection, trial_id, measured_bounds, "requests"
                ),
                steady_actual_in_flight_concurrency=(
                    occupancy.concurrency(connection, trial_id, measured_bounds, "requests", steady_bounds)
                    if steady_bounds is not None
                    else None
                ),
                overall_actual_active_sessions=occupancy.concurrency(
                    connection, trial_id, measured_bounds, "sessions"
                ),
                steady_actual_active_sessions=(
                    occupancy.concurrency(connection, trial_id, measured_bounds, "sessions", steady_bounds)
                    if steady_bounds is not None
                    else None
                ),
                max_observed_occupancy=occupancy_result["maximum"],
                steady_occupancy_threshold=occupancy_result["threshold"],
                steady_state_available=steady_bounds is not None,
                capacity_qualified=quality_qualified and client_healthy,
                sweep_qualified=quality_qualified and client_healthy,
                steady_duration_s=(
                    (steady_bounds[1] - steady_bounds[0]) / 1e9
                    if steady_bounds is not None
                    else None
                ),
                underfill_duration_s=occupancy_result["underfill_ns"] / 1e9,
                client_healthy=client_healthy,
            )
            insert_summary_metric_points(connection, trial_id, summary)
            _insert_aggregate_metric_aliases(connection, trial_id, summary)
            slo_eval = evaluate_persisted_criteria(
                connection,
                trial_id,
                policy.get("slo") or (),
            )
            stop_eval = evaluate_persisted_criteria(
                connection,
                trial_id,
                policy.get("stop") or (),
            )
            hard_failures = _hard_failure_reasons(
                diagnostics,
                client_healthy=client_healthy,
                expired=expired,
                workload_config=workload_config,
            )
            _insert_qualification_facts(
                connection,
                trial_id,
                slo_passed=slo_eval.passed if policy.get("slo") else True,
                slo_qualified=slo_eval.qualified,
                stop_passed=stop_eval.passed if policy.get("stop") else False,
                stop_qualified=stop_eval.qualified,
                trial_qualified=(
                    quality_qualified
                    and client_healthy
                    and slo_eval.qualified
                    and not hard_failures
                ),
                hard_failures=hard_failures,
            )
            if not request.preserve_metric_samples:
                connection.execute(
                    "DELETE FROM metric_samples WHERE trial_id=? AND formula_version=?",
                    (trial_id, FORMULA_VERSION),
                )
            persisted_diagnostics = (
                canonical_json(
                    dict(diagnostics) | {"steady_window": occupancy_result["diagnostics"]}
                )
                if request.persist_diagnostics
                else connection.execute(
                    "SELECT diagnostics_json FROM trials WHERE trial_id=?", (trial_id,)
                ).fetchone()[0]
            )
            connection.execute(
                "UPDATE trials SET status='completed', diagnostics_json=?, steady_duration_ns=?, "
                "projection_formula_version=?, "
                "completed_at=COALESCE(completed_at, CURRENT_TIMESTAMP) "
                "WHERE trial_id=?",
                (
                    persisted_diagnostics,
                    (steady_bounds[1] - steady_bounds[0]) if steady_bounds is not None else None,
                    FORMULA_VERSION,
                    trial_id,
                ),
            )
            return summary


def _empty_distribution() -> MetricDistribution:
    return MetricDistribution(0, *(None,) * 12)


def _hard_failure_reasons(
    diagnostics: Mapping[str, object],
    *,
    client_healthy: bool,
    expired: int,
    workload_config: Mapping[str, object],
) -> tuple[str, ...]:
    reasons: list[str] = []
    if not client_healthy:
        reasons.append("client_health")
    if diagnostics.get("max_duration_reached") or (
        workload_config.get("duration_s") is not None and expired > 0
    ):
        reasons.append("max_duration")
    if any(
        diagnostics.get(name)
        for name in ("pool_shortfall", "pool_exhaustion", "allocation_pool_shortfall")
    ):
        reasons.append("pool_exhaustion")
    return tuple(dict.fromkeys(reasons))


def _insert_qualification_facts(
    connection: sqlite3.Connection,
    trial_id: str,
    *,
    slo_passed: bool,
    slo_qualified: bool,
    stop_passed: bool,
    stop_qualified: bool,
    trial_qualified: bool,
    hard_failures: tuple[str, ...],
) -> None:
    facts = [
        ("slo_passed", slo_passed),
        ("slo_qualified", slo_qualified),
        ("stop_passed", stop_passed),
        ("stop_qualified", stop_qualified),
        ("trial_qualified", trial_qualified),
        ("hard_failure", bool(hard_failures)),
    ]
    facts.extend((f"hard_failure_{reason}", True) for reason in hard_failures)
    connection.executemany(
        "INSERT INTO metric_points("
        "trial_id, scope, scope_id, window, metric, statistic, value, unit, formula_version"
        ") VALUES (?, 'trial', '', 'overall', ?, 'value', ?, 'boolean', ?)",
        ((trial_id, metric, float(value), FORMULA_VERSION) for metric, value in facts),
    )


def _insert_aggregate_metric_aliases(
    connection: sqlite3.Connection, trial_id: str, summary: TrialSummary
) -> None:
    aliases = (
        ("decode_throughput", "hm", summary.decode_throughput_harmonic_mean),
        ("decode_throughput", "twm", summary.decode_throughput_token_weighted_mean),
    )
    token_weighted_tpot = connection.execute(
        "SELECT SUM((completed_ns-first_output_ns)/1000000.0) / "
        "SUM(completion_tokens-1) FROM request_results "
        "WHERE trial_id=? AND phase!='warmup' AND outcome='success' "
        "AND first_output_ns IS NOT NULL AND completed_ns>first_output_ns "
        "AND completion_tokens>1",
        (trial_id,),
    ).fetchone()[0]
    aliases += (("tpot", "twm", token_weighted_tpot),)
    connection.executemany(
        "INSERT INTO metric_points("
        "trial_id, scope, scope_id, window, metric, statistic, value, unit, formula_version"
        ") VALUES (?, 'trial', '', 'overall', ?, ?, ?, ?, ?)",
        (
            (
                trial_id,
                metric,
                statistic,
                value,
                "ms/token" if metric == "tpot" else "tokens/s",
                FORMULA_VERSION,
            )
            for metric, statistic, value in aliases
            if value is not None
        ),
    )


def _distribution(
    connection: sqlite3.Connection,
    trial_id: str,
    metric: MetricName,
    bounds_ns: tuple[int, int] | None = None,
) -> MetricDistribution:
    query, params = persisted_metric_values(metric, trial_id, bounds_ns=bounds_ns)
    return _distribution_query(connection, query, params)


def _distribution_query(
    connection: sqlite3.Connection, query: str, params: tuple[object, ...]
) -> MetricDistribution:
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


def _session_turn_distribution(
    connection: sqlite3.Connection,
    trial_id: str,
    *,
    first: bool,
    bounds_ns: tuple[int, int] | None,
) -> MetricDistribution:
    turn_filter = "%-turn-0" if first else "%"
    query = (
        "SELECT (first_output_ns-started_ns)/1000000.0 AS value FROM request_results "
        "WHERE trial_id=? AND phase != 'warmup' AND outcome='success' "
        "AND session_id IS NOT NULL AND first_output_ns IS NOT NULL "
        "AND turn_id LIKE ?"
    )
    params: tuple[object, ...] = (trial_id, turn_filter)
    if not first:
        query += " AND turn_id NOT LIKE ?"
        params += ("%-turn-0",)
    if bounds_ns is not None:
        query += " AND started_ns>=? AND completed_ns<=?"
        params += bounds_ns
    return _distribution_query(connection, query, params)


def _session_cache_by_turn(
    connection: sqlite3.Connection, trial_id: str
) -> dict[str, dict[str, float | int | None]] | None:
    buckets: dict[str, list[int]] = {}
    for turn_id, cached_tokens, prompt_tokens in connection.execute(
        "SELECT turn_id, cached_tokens, prompt_tokens FROM request_results "
        "WHERE trial_id=? AND phase != 'warmup' AND outcome='success' "
        "AND session_id IS NOT NULL AND turn_id IS NOT NULL",
        (trial_id,),
    ):
        ordinal = str(turn_id).rsplit("-turn-", 1)[-1]
        bucket = buckets.setdefault(ordinal, [0, 0, 0, 0])
        if cached_tokens is not None:
            bucket[0] += 1
            bucket[1] += int(cached_tokens > 0)
            bucket[2] += int(cached_tokens)
            bucket[3] += int(prompt_tokens or 0)
    if not buckets:
        return None
    return {
        turn: {
            "observable_requests": values[0],
            "hit_requests": values[1],
            "request_hit_rate": values[1] / values[0] if values[0] else None,
            "cached_tokens": values[2],
            "prompt_tokens": values[3],
            "token_hit_rate": values[2] / values[3] if values[3] else None,
        }
        for turn, values in sorted(
            buckets.items(),
            key=lambda item: (0, int(item[0])) if item[0].isdigit() else (1, item[0]),
        )
    }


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
