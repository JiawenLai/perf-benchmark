from __future__ import annotations

import math
import json
import sqlite3
from collections.abc import Mapping as MappingABC
from dataclasses import replace
from typing import Mapping, NamedTuple

from perf_benchmark.core.models import CriteriaLogic, MetricName
from perf_benchmark.results.formulas import (
    FORMULA_VERSION,
    discrete_distribution,
    measurement_window_bounds,
    persisted_metric_values,
    workload_throughput_windows,
)
from perf_benchmark.results.metric_points import (
    complete_window_metric_shapes,
    insert_summary_metric_points,
    load_summary_from_metric_points,
)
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


_SESSION_WORKLOAD_KINDS = frozenset({"fixed-active-sessions", "session-request-rate"})


class TrialProjectionRequest(NamedTuple):
    trial_id: str
    duration_ns: int
    diagnostics: Mapping[str, object] | None = None
    persist_diagnostics: bool = True
    preserve_metric_samples: bool = False
    allow_incomplete: bool = False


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
        trial_id, duration_ns = request.trial_id, request.duration_ns
        diagnostics = request.diagnostics if request.diagnostics is not None else {}
        if not trial_id or duration_ns <= 0 or not isinstance(diagnostics, MappingABC):
            raise ValueError("projection trial identity, duration, and diagnostics must be valid")
        with self.database.connect() as connection:
            connection.execute("BEGIN")
            row = connection.execute(
                "SELECT status, projection_policy_json, workload_kind, workload_config_json, "
                "measured_start_ns, measured_end_ns "
                "FROM trials WHERE trial_id=?",
                (trial_id,),
            ).fetchone()
            if row is None:
                raise ValueError(f"unknown trial: {trial_id}")
            if row[0] not in {"running", "completed"} and not request.allow_incomplete:
                raise RuntimeError(
                    f"formal Trial Projection requires a completed Trial; status={row[0]}"
                )
            policy = json.loads(row[1])
            if not isinstance(policy, dict):
                raise ValueError("trial projection policy must be a JSON object")
            (
                goodput_criteria,
                sweep_guard_criteria,
                sweep_guard_logic,
                capacity_criteria,
                capacity_logic,
                threshold_tolerance_pct,
            ) = (
                _criteria(policy.get("goodput")),
                _criteria(policy.get("sweep_guard"), require_statistic=True),
                CriteriaLogic(policy.get("sweep_guard_logic", CriteriaLogic.ALL)),
                _criteria(policy.get("capacity"), require_statistic=True),
                CriteriaLogic(policy.get("capacity_logic", CriteriaLogic.ALL)),
                float(policy.get("threshold_tolerance_pct", 0)),
            )
            workload_kind, workload_config = row[2], json.loads(row[3])
            measured_bounds = (
                (int(row[4]), int(row[5]))
                if row[4] is not None and row[5] is not None
                else (0, max(1, duration_ns))
            )
            occupancy_result = occupancy.project(
                connection,
                trial_id,
                measured_bounds,
                workload_kind,
                workload_config,
                policy["steady"],
            )
            steady_bounds = occupancy_result["bounds_ns"]
            window_bounds = measurement_window_bounds(measured_bounds, steady_bounds)
            unavailable_window_reasons: dict[str, str] = {}
            if steady_bounds is None:
                occupancy_diagnostics = occupancy_result["diagnostics"]
                reason = (
                    str(occupancy_diagnostics.get("reason") or "steady_unavailable")
                    if isinstance(occupancy_diagnostics, Mapping)
                    else "steady_unavailable"
                )
                unavailable_window_reasons.update(steady=reason, steady_core=reason)
            elif window_bounds["steady_core"] is None:
                unavailable_window_reasons["steady_core"] = "steady_core_invalid"
            quality_qualified = occupancy_result["threshold"] is None or steady_bounds is not None
            client_healthy = bool((diagnostics.get("client_health") or {}).get("healthy", True))
            total, admitted, succeeded, cancelled, rejected, expired, attempts, retries = (
                connection.execute(
                    "SELECT COUNT(*), SUM(attempt_count > 0), SUM(outcome = 'success'), "
                    "SUM(outcome = 'cancelled'), "
                    "SUM(outcome = 'rejected'), "
                    "SUM(outcome = 'expired'), SUM(attempt_count), SUM(retry_count) "
                    "FROM logical_requests WHERE trial_id = ? AND phase != 'warmup' "
                    "AND outcome IS NOT NULL",
                    (trial_id,),
                ).fetchone()
            )
            succeeded, rejected, expired, admitted = (
                int(succeeded or 0),
                int(rejected or 0),
                int(expired or 0),
                int(admitted or 0),
            )
            cancelled = int(cancelled or 0)
            policy_cancelled = int(
                connection.execute(
                    "SELECT COUNT(*) FROM request_results WHERE trial_id=? "
                    "AND phase!='warmup' AND outcome='cancelled' "
                    "AND error_code='response-stream-policy'",
                    (trial_id,),
                ).fetchone()[0]
            )
            token_row = connection.execute(
                """
                SELECT AVG(attempts.prompt_tokens), AVG(attempts.completion_tokens),
                       SUM(attempts.completion_tokens), SUM(attempts.prompt_tokens),
                       SUM(attempts.completion_tokens), SUM(attempts.cached_tokens),
                       AVG(CASE WHEN attempts.completed_ns > attempts.started_ns
                                THEN attempts.completion_tokens /
                                     ((attempts.completed_ns-attempts.started_ns) / 1000000000.0)
                           END),
                       COUNT(attempts.cached_tokens),
                       SUM(CASE WHEN attempts.cached_tokens > 0 THEN 1 ELSE 0 END),
                       SUM(CASE WHEN attempts.cached_tokens IS NOT NULL
                                      AND attempts.prompt_tokens > 0
                                THEN attempts.cached_tokens ELSE 0 END),
                       SUM(CASE WHEN attempts.cached_tokens IS NOT NULL
                                      AND attempts.prompt_tokens > 0
                                THEN attempts.prompt_tokens ELSE 0 END)
                FROM request_results attempts
                JOIN logical_requests logical
                  ON logical.terminal_attempt_id = attempts.attempt_id
                 AND logical.trial_id = attempts.trial_id
                WHERE attempts.trial_id = ? AND logical.phase != 'warmup'
                  AND logical.outcome = 'success'
                """,
                (trial_id,),
            ).fetchone()
            duration_s = (measured_bounds[1] - measured_bounds[0]) / 1e9
            sessions_started, sessions_completed, sessions_failed = connection.execute(
                "SELECT COUNT(*), COALESCE(SUM(outcome = 'success'), 0), "
                "COALESCE(SUM(outcome = 'failed'), 0) FROM session_results "
                "WHERE trial_id = ? AND phase != 'warmup'",
                (trial_id,),
            ).fetchone()
            session_turns = connection.execute(
                "SELECT COALESCE(SUM(turns_completed), 0), "
                "COALESCE(SUM(turns_started), 0), "
                "COALESCE(SUM(outcome IS NOT 'success'), 0) FROM session_results "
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
                _session_turn_distribution(
                    connection, trial_id, first=True, bounds_ns=measured_bounds
                )
                if sessions_started
                else None
            )
            session_subsequent_ttft = (
                _session_turn_distribution(
                    connection, trial_id, first=False, bounds_ns=measured_bounds
                )
                if sessions_started
                else None
            )
            session_cache_by_turn = (
                _session_cache_by_turn(connection, trial_id) if sessions_started else None
            )
            distributions = {
                name: _distribution(connection, trial_id, name, measured_bounds)
                for name in MetricName
            }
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
                        int(item[0]),
                        int(item[1]),
                        None if item[2] is None else int(item[2]),
                        None if item[3] is None else int(item[3]),
                        None if item[4] is None else int(item[4]),
                    )
                    for item in connection.execute(
                        "SELECT attempt.started_ns, attempt.completed_ns, "
                        "attempt.prompt_tokens, attempt.completion_tokens, attempt.cached_tokens "
                        "FROM logical_requests logical JOIN request_results attempt "
                        "ON attempt.attempt_id=logical.terminal_attempt_id "
                        "WHERE logical.trial_id=? AND logical.phase!='warmup' "
                        "AND logical.outcome='success' ORDER BY attempt.completed_ns",
                        (trial_id,),
                    )
                ),
                window_bounds,
            )
            window_metrics = _window_metric_matrix(
                connection,
                trial_id,
                window_bounds,
                workload_windows,
                measured_bounds,
                goodput_criteria,
                workload_kind,
                workload_config,
            )
            overall_metrics = window_metrics["overall"]
            use_steady_quality = occupancy_result["threshold"] is not None
            quality_window = workload_windows.get("steady") if use_steady_quality else None
            quality_distributions = (
                steady_distributions if quality_window is not None else distributions
            )
            tpot_distribution = (quality_distributions or {}).get(
                MetricName.TPOT_MS, _empty_distribution()
            )
            decode_distribution = (quality_distributions or {}).get(
                MetricName.DECODE_THROUGHPUT, _empty_distribution()
            )
            quality_metric_window = window_metrics[
                "steady" if use_steady_quality and quality_window is not None else "overall"
            ]
            trial_values = {
                "request_throughput": (quality_window or workload_windows.get("overall") or {}).get(
                    "rps"
                ),
                "output_token_throughput": (
                    quality_window or workload_windows.get("overall") or {}
                ).get("completion"),
                **metric_distribution_values(
                    "ttft",
                    (quality_distributions or {}).get(MetricName.TTFT_MS, _empty_distribution()),
                ),
                **metric_distribution_values(
                    "e2e",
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
                "tpot.twm": quality_metric_window.get("tpot", {}).get("twm"),
                "decode_throughput.hm": quality_metric_window.get("decode_throughput", {}).get(
                    "hm"
                ),
                "decode_throughput.twm": quality_metric_window.get("decode_throughput", {}).get(
                    "twm"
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
                if not quality_qualified and capacity_quality.checks
                else capacity_quality
            )
            sweep_quality = (
                sweep_quality.__class__(False, sweep_quality.logic, sweep_quality.checks)
                if not quality_qualified and sweep_quality.checks
                else sweep_quality
            )
            summary = TrialSummary(
                total=total,
                succeeded=succeeded,
                failed=total - succeeded - cancelled - rejected - expired,
                cancelled=cancelled,
                cancellation_rate=cancelled / total if total else 0.0,
                policy_cancelled=policy_cancelled,
                policy_cancellation_rate=policy_cancelled / total if total else 0.0,
                request_throughput=(workload_windows.get("overall") or {}).get("rps"),
                session_arrival_rate=sessions_started / duration_s,
                output_token_throughput=(workload_windows.get("overall") or {}).get("completion"),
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
                total_cached_tokens=overall_metrics["total_cached_tokens"]["value"],
                total_new_prompt_tokens=overall_metrics["total_new_prompt_tokens"]["value"],
                input_token_throughput=(workload_windows.get("overall") or {}).get("prompt"),
                cached_prompt_throughput=(workload_windows.get("overall") or {}).get(
                    "cached_prompt"
                ),
                new_prompt_throughput=(workload_windows.get("overall") or {}).get("new_prompt"),
                mean_output_throughput=token_row[6],
                total_token_throughput=(workload_windows.get("overall") or {}).get("total"),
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
                window_metrics=window_metrics,
                window_metadata=_window_metadata(
                    window_bounds,
                    unavailable_window_reasons,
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
                    occupancy.concurrency(
                        connection, trial_id, measured_bounds, "requests", steady_bounds
                    )
                    if steady_bounds is not None
                    else None
                ),
                overall_actual_active_sessions=(
                    occupancy.concurrency(connection, trial_id, measured_bounds, "sessions")
                    if workload_kind in _SESSION_WORKLOAD_KINDS
                    else None
                ),
                steady_actual_active_sessions=(
                    occupancy.concurrency(
                        connection, trial_id, measured_bounds, "sessions", steady_bounds
                    )
                    if steady_bounds is not None and workload_kind in _SESSION_WORKLOAD_KINDS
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
            _insert_window_facts(
                connection,
                trial_id,
                window_bounds,
                unavailable_window_reasons,
            )
            summary = replace(
                summary,
                metric_point_metadata=load_summary_from_metric_points(connection, trial_id)[
                    "metric_point_metadata"
                ],
            )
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
                "UPDATE trials SET status=CASE WHEN ? THEN status ELSE 'completed' END, "
                "diagnostics_json=?, steady_duration_ns=?, "
                "projection_formula_version=?, "
                "completed_at=COALESCE(completed_at, CURRENT_TIMESTAMP) "
                "WHERE trial_id=?",
                (
                    int(request.allow_incomplete),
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
    values = (
        float(row[0])
        for row in connection.execute(f"SELECT value FROM ({query})", params)
        if row[0] is not None and math.isfinite(float(row[0]))
    )
    stats = discrete_distribution(values)
    return MetricDistribution(
        count=int(stats["n"]),
        mean=stats["am"],
        std=stats["std"],
        minimum=stats["min"],
        maximum=stats["max"],
        p1=stats["p1"],
        p5=stats["p5"],
        p10=stats["p10"],
        p50=stats["p50"],
        p90=stats["p90"],
        p95=stats["p95"],
        p99=stats["p99"],
        trimmed_mean_10pct=stats["tm"],
    )


def _window_metadata(
    bounds: Mapping[str, tuple[int, int] | None],
    unavailable_reasons: Mapping[str, str] | None = None,
) -> dict[str, dict[str, object]]:
    reasons = unavailable_reasons or {}
    metadata: dict[str, dict[str, object]] = {}
    for window, item in bounds.items():
        if item is None:
            metadata[window] = {
                "start_ns": None,
                "end_ns": None,
                "duration_ns": None,
                "available": False,
                "unavailable_reason": reasons.get(window, "window_unavailable"),
            }
            continue
        start_ns, end_ns = item
        metadata[window] = {
            "start_ns": start_ns,
            "end_ns": end_ns,
            "duration_ns": end_ns - start_ns,
            "available": end_ns > start_ns,
            "unavailable_reason": (
                None if end_ns > start_ns else reasons.get(window, "empty_window")
            ),
        }
    return metadata


def _window_metric_matrix(
    connection: sqlite3.Connection,
    trial_id: str,
    bounds: Mapping[str, tuple[int, int] | None],
    workload_windows: Mapping[str, Mapping[str, float | None] | None],
    measured_bounds: tuple[int, int],
    goodput_criteria: tuple[MetricCriterion, ...],
    workload_kind: str,
    workload_config: Mapping[str, object],
) -> dict[str, dict[str, dict[str, float | int | None]]]:
    matrix: dict[str, dict[str, dict[str, float | int | None]]] = {}
    for window, window_bounds in bounds.items():
        values: dict[str, dict[str, float | int | None]] = {}
        if window_bounds is None:
            matrix[window] = values
            continue
        sample_bounds = window_bounds
        for metric in MetricName:
            query, params = persisted_metric_values(metric, trial_id, bounds_ns=sample_bounds)
            samples = [
                float(row[0])
                for row in connection.execute(f"SELECT value FROM ({query})", params)
                if row[0] is not None and math.isfinite(float(row[0]))
            ]
            stats = discrete_distribution(samples)
            stats["eligible_n"] = (
                int(stats["n"])
                if metric is MetricName.ITL_MS
                else _eligible_sample_count(connection, trial_id, metric, sample_bounds)
            )
            if metric in {MetricName.PREFILL_THROUGHPUT, MetricName.DECODE_THROUGHPUT}:
                positive = [value for value in samples if value > 0]
                stats["hm"] = (
                    len(positive) / sum(1 / value for value in positive) if positive else None
                )
                stats["twm"] = None
            if metric is MetricName.TPOT_MS:
                stats["twm"] = None
            values[metric.value.removesuffix("_ms")] = stats
        for metric, samples, eligible in _extra_window_distributions(
            connection, trial_id, sample_bounds
        ):
            stats = discrete_distribution(samples)
            stats["eligible_n"] = eligible
            values[metric] = stats
        values["decode_throughput"]["twm"] = _decode_token_weighted_mean(
            connection, trial_id, sample_bounds
        )
        values["tpot"]["twm"] = _tpot_token_weighted_mean(connection, trial_id, window_bounds)
        values["prefill_throughput"]["twm"] = _prefill_token_weighted_mean(
            connection, trial_id, sample_bounds
        )
        values.update(
            {
                f"workload_{name}": {
                    "value": (
                        None
                        if workload_windows.get(window) is None
                        else workload_windows[window][name]
                    )
                }
                for name in ("rps", "prompt", "new_prompt", "cached_prompt", "completion", "total")
            }
        )
        values.update(_window_scalar_metrics(connection, trial_id, sample_bounds, window_bounds))
        values.update(
            _window_goodput_metrics(
                connection, trial_id, sample_bounds, window_bounds, goodput_criteria
            )
        )
        occupancy_bounds = None if window == "overall" else window_bounds
        values["successful_concurrency"] = {
            "value": occupancy.concurrency(
                connection, trial_id, measured_bounds, "successful_requests", occupancy_bounds
            )
        }
        values["actual_in_flight_concurrency"] = {
            "value": occupancy.concurrency(
                connection, trial_id, measured_bounds, "requests", occupancy_bounds
            )
        }
        if workload_kind in _SESSION_WORKLOAD_KINDS:
            values["actual_active_sessions"] = {
                "value": occupancy.concurrency(
                    connection, trial_id, measured_bounds, "sessions", occupancy_bounds
                )
            }
        if window == "overall":
            if workload_kind == "fixed-concurrency":
                values["target_concurrency"] = {"value": workload_config.get("concurrency")}
            if workload_kind == "fixed-active-sessions":
                values["target_active_sessions"] = {"value": workload_config.get("active_sessions")}
        matrix[window] = values
    return complete_window_metric_shapes(matrix, bounds)


def _extra_window_distributions(
    connection: sqlite3.Connection,
    trial_id: str,
    bounds: tuple[int, int] | None,
) -> list[tuple[str, list[float], int]]:
    request_boundary = " AND started_ns>=? AND completed_ns<=?" if bounds is not None else ""
    params: tuple[object, ...] = (trial_id, *(bounds or ()))
    request_base = (
        " FROM request_results WHERE trial_id=? AND phase!='warmup' AND outcome='success'"
        f"{request_boundary}"
    )
    request_eligible = int(
        connection.execute(
            "SELECT COUNT(*)" + request_base,
            params,
        ).fetchone()[0]
    )
    session_first_turn_eligible = int(
        connection.execute(
            "SELECT COUNT(*)"
            + request_base
            + " AND session_id IS NOT NULL AND turn_id LIKE '%-turn-0'",
            params,
        ).fetchone()[0]
    )
    session_subsequent_turn_eligible = int(
        connection.execute(
            "SELECT COUNT(*)"
            + request_base
            + " AND session_id IS NOT NULL AND turn_id NOT LIKE '%-turn-0'",
            params,
        ).fetchone()[0]
    )
    session_boundary = " AND started_ns>=? AND completed_ns<=?" if bounds is not None else ""
    session_base = (
        " FROM session_results WHERE trial_id=? AND phase!='warmup' AND outcome='success' "
        "AND completed_ns IS NOT NULL"
        f"{session_boundary}"
    )
    session_eligible = int(
        connection.execute(
            "SELECT COUNT(*)" + session_base,
            params,
        ).fetchone()[0]
    )

    def samples(select: str, tail: str = "") -> list[float]:
        return [
            float(row[0])
            for row in connection.execute(select + request_base + tail, params)
            if row[0] is not None and math.isfinite(float(row[0]))
        ]

    return [
        ("input_tokens", samples("SELECT prompt_tokens"), request_eligible),
        ("output_tokens", samples("SELECT completion_tokens"), request_eligible),
        (
            "session_turns",
            [
                float(row[0])
                for row in connection.execute("SELECT turns_completed" + session_base, params)
            ],
            session_eligible,
        ),
        (
            "session_first_turn_ttft",
            samples(
                "SELECT (first_output_ns-started_ns)/1000000.0",
                " AND session_id IS NOT NULL AND turn_id LIKE '%-turn-0' "
                "AND first_output_ns IS NOT NULL",
            ),
            session_first_turn_eligible,
        ),
        (
            "session_subsequent_turn_ttft",
            samples(
                "SELECT (first_output_ns-started_ns)/1000000.0",
                " AND session_id IS NOT NULL AND turn_id NOT LIKE '%-turn-0' "
                "AND first_output_ns IS NOT NULL",
            ),
            session_subsequent_turn_eligible,
        ),
    ]


def _eligible_sample_count(
    connection: sqlite3.Connection,
    trial_id: str,
    metric: MetricName,
    bounds: tuple[int, int] | None,
) -> int:
    table = "session_results" if metric is MetricName.SESSION_DURATION_MS else "request_results"
    outcome = " AND outcome='success'" if table == "request_results" else ""
    boundary = " AND started_ns>=? AND completed_ns<=?" if bounds is not None else ""
    params: tuple[object, ...] = (trial_id, *(bounds or ()))
    return int(
        connection.execute(
            f"SELECT COUNT(*) FROM {table} WHERE trial_id=? AND phase!='warmup' "
            f"{outcome}{boundary}",
            params,
        ).fetchone()[0]
    )


def _decode_token_weighted_mean(
    connection: sqlite3.Connection,
    trial_id: str,
    bounds: tuple[int, int] | None,
) -> float | None:
    boundary = " AND started_ns>=? AND completed_ns<=?" if bounds is not None else ""
    params: tuple[object, ...] = (trial_id, *(bounds or ()))
    value = connection.execute(
        "SELECT SUM((completion_tokens-1)*(completion_tokens-1)/"
        "((completed_ns-first_output_ns)/1000000000.0))/SUM(completion_tokens-1) "
        "FROM request_results WHERE trial_id=? AND phase!='warmup' AND outcome='success' "
        "AND first_output_ns IS NOT NULL AND completed_ns>first_output_ns "
        f"AND completion_tokens>1{boundary}",
        params,
    ).fetchone()[0]
    return float(value) if value is not None else None


def _tpot_token_weighted_mean(
    connection: sqlite3.Connection,
    trial_id: str,
    bounds: tuple[int, int],
) -> float | None:
    value = connection.execute(
        "SELECT SUM(completed_ns-first_output_ns)/1000000.0/SUM(completion_tokens-1) "
        "FROM request_results WHERE trial_id=? AND phase!='warmup' AND outcome='success' "
        "AND first_output_ns IS NOT NULL AND completed_ns>=first_output_ns "
        "AND completion_tokens>1 AND started_ns>=? AND completed_ns<=?",
        (trial_id, *bounds),
    ).fetchone()[0]
    return float(value) if value is not None else None


def _prefill_token_weighted_mean(
    connection: sqlite3.Connection,
    trial_id: str,
    bounds: tuple[int, int] | None,
) -> float | None:
    boundary = " AND started_ns>=? AND completed_ns<=?" if bounds is not None else ""
    params: tuple[object, ...] = (trial_id, *(bounds or ()))
    value = connection.execute(
        "SELECT SUM(prompt_tokens*prompt_tokens/"
        "((first_output_ns-started_ns)/1000000000.0))/SUM(prompt_tokens) "
        "FROM request_results WHERE trial_id=? AND phase!='warmup' AND outcome='success' "
        "AND prompt_tokens>0 AND first_output_ns IS NOT NULL AND first_output_ns>started_ns"
        f"{boundary}",
        params,
    ).fetchone()[0]
    return float(value) if value is not None else None


def _window_scalar_metrics(
    connection: sqlite3.Connection,
    trial_id: str,
    sample_bounds: tuple[int, int] | None,
    window_bounds: tuple[int, int],
) -> dict[str, dict[str, float | int | None]]:
    boundary = " AND offered_ns>=? AND completed_ns<=?" if sample_bounds is not None else ""
    params: tuple[object, ...] = (trial_id, *(sample_bounds or ()))
    offered, admitted, succeeded, cancelled, _failed, rejected, expired, attempts, retries = (
        connection.execute(
            "SELECT COUNT(*), COALESCE(SUM(attempt_count>0),0), "
            "COALESCE(SUM(outcome='success'),0), COALESCE(SUM(outcome='cancelled'),0), "
            "COALESCE(SUM(outcome='failed'),0), COALESCE(SUM(outcome='rejected'),0), "
            "COALESCE(SUM(outcome='expired'),0), "
            "COALESCE(SUM(attempt_count),0), COALESCE(SUM(retry_count),0) "
            f"FROM logical_requests WHERE trial_id=? AND phase!='warmup' AND outcome IS NOT NULL{boundary}",
            params,
        ).fetchone()
    )
    attempt_boundary = (
        " AND started_ns>=? AND completed_ns<=?" if sample_bounds is not None else ""
    )
    policy_cancelled = connection.execute(
        "SELECT COUNT(*) FROM request_results WHERE trial_id=? AND phase!='warmup' "
        "AND outcome='cancelled' AND error_code='response-stream-policy'"
        + attempt_boundary,
        (trial_id, *(sample_bounds or ())),
    ).fetchone()[0]
    failed = max(
        int(offered or 0) - int(succeeded or 0) - int(cancelled or 0)
        - int(rejected or 0) - int(expired or 0),
        0,
    )
    request_boundary = (
        " AND attempts.started_ns>=? AND attempts.completed_ns<=?"
        if sample_bounds is not None
        else ""
    )
    request_params: tuple[object, ...] = (trial_id, *(sample_bounds or ()))
    (
        cache_eligible,
        prompt_observable,
        prompt_total,
        completion_total,
        cached_total,
        observable,
        hits,
        observable_cached_total,
        observable_prompt_total,
    ) = connection.execute(
        "SELECT COUNT(*), COUNT(attempts.prompt_tokens), "
        "COALESCE(SUM(attempts.prompt_tokens),0), "
        "COALESCE(SUM(attempts.completion_tokens),0), "
        "COALESCE(SUM(attempts.cached_tokens),0), COUNT(attempts.cached_tokens), "
        "COALESCE(SUM(attempts.cached_tokens>0),0), "
        "COALESCE(SUM(CASE WHEN attempts.cached_tokens IS NOT NULL "
        "AND attempts.prompt_tokens>0 THEN attempts.cached_tokens ELSE 0 END),0), "
        "COALESCE(SUM(CASE WHEN attempts.cached_tokens IS NOT NULL "
        "AND attempts.prompt_tokens>0 THEN attempts.prompt_tokens ELSE 0 END),0) "
        "FROM request_results attempts JOIN logical_requests logical "
        "ON logical.terminal_attempt_id=attempts.attempt_id "
        "AND logical.trial_id=attempts.trial_id "
        "WHERE attempts.trial_id=? AND logical.phase!='warmup' "
        "AND logical.outcome='success'"
        f"{request_boundary}",
        request_params,
    ).fetchone()
    session_start_boundary = (
        " AND sessions.started_ns>=? AND sessions.started_ns<=?"
        if sample_bounds is not None
        else ""
    )
    session_params: tuple[object, ...] = (trial_id, *(sample_bounds or ()))
    sessions_started = int(
        connection.execute(
            "SELECT COUNT(*) FROM session_results sessions "
            "WHERE sessions.trial_id=? AND sessions.phase!='warmup'"
            f"{session_start_boundary}",
            session_params,
        ).fetchone()[0]
    )
    session_completion_boundary = (
        " AND sessions.completed_ns<=?" if sample_bounds is not None else ""
    )
    terminal_params: tuple[object, ...] = (
        trial_id,
        *(sample_bounds or ()),
        *((sample_bounds[1],) if sample_bounds is not None else ()),
    )
    sessions_completed, sessions_failed, completed_turns = connection.execute(
        "SELECT COALESCE(SUM(sessions.outcome='success'),0), "
        "COALESCE(SUM(sessions.outcome='failed'),0), "
        "COALESCE(SUM(sessions.turns_completed),0) FROM session_results sessions "
        "WHERE sessions.trial_id=? AND sessions.phase!='warmup' "
        "AND sessions.completed_ns IS NOT NULL"
        f"{session_start_boundary}{session_completion_boundary}",
        terminal_params,
    ).fetchone()
    expected_count, expected_turns = connection.execute(
        "SELECT COUNT(expected.value), COALESCE(SUM(expected.value),0) "
        "FROM session_results sessions LEFT JOIN metric_points expected "
        "ON expected.trial_id=sessions.trial_id AND expected.scope='session' "
        "AND expected.scope_id=sessions.session_id "
        "AND expected.metric='session_expected_turns' AND expected.statistic='value' "
        "AND expected.formula_version='event-v1' "
        "WHERE sessions.trial_id=? AND sessions.phase!='warmup'"
        f"{session_start_boundary}",
        session_params,
    ).fetchone()
    expected_turns_total = int(expected_turns) if expected_count == sessions_started else None
    cache_usage_observable = prompt_observable == cache_eligible and observable == cache_eligible
    duration_s = (window_bounds[1] - window_bounds[0]) / 1e9

    def point(value: float | int | None) -> dict[str, float | int | None]:
        return {"value": value}

    return {
        "offered": point(int(offered or 0)),
        "admitted": point(int(admitted or 0)),
        "succeeded": point(int(succeeded or 0)),
        "cancelled": point(int(cancelled or 0)),
        "cancellation_rate": point((cancelled or 0) / offered if offered else None),
        "policy_cancelled": point(int(policy_cancelled or 0)),
        "policy_cancellation_rate": point(
            (policy_cancelled or 0) / offered if offered else None
        ),
        "failed": point(int(failed or 0)),
        "rejected": point(int(rejected or 0)),
        "expired": point(int(expired or 0)),
        "attempts": point(int(attempts or 0)),
        "retries": point(int(retries or 0)),
        "success_rate": point((succeeded or 0) / offered if offered else None),
        "total_prompt_tokens": point(int(prompt_total or 0)),
        "total_completion_tokens": point(int(completion_total or 0)),
        "total_cached_tokens": point(int(cached_total or 0) if cache_usage_observable else None),
        "total_new_prompt_tokens": point(
            max(int(prompt_total or 0) - int(cached_total or 0), 0)
            if cache_usage_observable
            else None
        ),
        "mean_input_tokens": point(prompt_total / succeeded if succeeded else None),
        "mean_output_tokens": point(completion_total / succeeded if succeeded else None),
        "token_cache_observable_requests": point(int(observable or 0)),
        "token_cache_hit_requests": point(int(hits or 0)),
        "token_cache_observation_rate": point(
            observable / cache_eligible if cache_eligible else None
        ),
        "token_cache_request_hit_rate": point(hits / observable if observable else None),
        "token_cache_token_hit_rate": point(
            observable_cached_total / observable_prompt_total if observable_prompt_total else None
        ),
        "sessions_started": point(int(sessions_started or 0)),
        "sessions_completed": point(int(sessions_completed or 0)),
        "sessions_failed": point(int(sessions_failed or 0)),
        "session_success_rate": point(
            sessions_completed / sessions_started if sessions_started else None
        ),
        "session_arrival_rate": point(sessions_started / duration_s if duration_s > 0 else None),
        "session_completed_turns_total": point(int(completed_turns or 0)),
        "session_expected_turns_total": point(expected_turns_total),
        "session_incomplete_count": point(
            max(int(sessions_started or 0) - int(sessions_completed or 0), 0)
        ),
    }


def _window_goodput_metrics(
    connection: sqlite3.Connection,
    trial_id: str,
    bounds: tuple[int, int] | None,
    window_bounds: tuple[int, int],
    criteria: tuple[MetricCriterion, ...],
) -> dict[str, dict[str, float | int | None]]:
    boundary = " AND offered_ns>=? AND completed_ns<=?" if bounds is not None else ""
    boundary_params: tuple[object, ...] = tuple(bounds or ())
    succeeded = int(
        connection.execute(
            "SELECT COUNT(*) FROM logical_requests WHERE trial_id=? AND phase!='warmup' "
            "AND outcome='success'" + boundary,
            (trial_id, *boundary_params),
        ).fetchone()[0]
    )
    if not criteria:
        qualified = succeeded
    else:
        conditions = []
        parameters: list[object] = [trial_id]
        for criterion in criteria:
            conditions.append(f"(metric=? AND value {criterion.operator} ?)")
            parameters.extend((criterion.metric, criterion.threshold))
        parameters.extend((len(criteria), trial_id, *boundary_params))
        qualified = int(
            connection.execute(
                f"SELECT COUNT(*) FROM logical_requests logical JOIN ("
                f"SELECT request_id FROM metric_samples WHERE trial_id=? AND ({' OR '.join(conditions)}) "
                "GROUP BY request_id HAVING COUNT(DISTINCT metric)=?) accepted "
                "ON accepted.request_id=logical.terminal_attempt_id "
                "WHERE logical.trial_id=? AND logical.phase!='warmup' "
                "AND logical.outcome='success'" + boundary,
                parameters,
            ).fetchone()[0]
        )
    duration_s = (window_bounds[1] - window_bounds[0]) / 1e9
    return {
        "goodput_qualified": {"value": qualified},
        "goodput_rate": {"value": qualified / duration_s if duration_s > 0 else None},
        "goodput_percentage": {
            "value": qualified / succeeded if succeeded else None,
        },
    }


def _insert_window_facts(
    connection: sqlite3.Connection,
    trial_id: str,
    bounds: Mapping[str, tuple[int, int] | None],
    unavailable_reasons: Mapping[str, str] | None = None,
) -> None:
    reasons = unavailable_reasons or {}
    connection.execute(
        "DELETE FROM trial_windows WHERE trial_id=? AND formula_version=?",
        (trial_id, FORMULA_VERSION),
    )
    rows = []
    for window, item in bounds.items():
        if item is None:
            rows.append(
                (
                    trial_id,
                    window,
                    None,
                    None,
                    None,
                    0,
                    reasons.get(window, "window_unavailable"),
                    FORMULA_VERSION,
                )
            )
        else:
            start_ns, end_ns = item
            rows.append(
                (
                    trial_id,
                    window,
                    start_ns,
                    end_ns,
                    end_ns - start_ns,
                    int(end_ns > start_ns),
                    None if end_ns > start_ns else reasons.get(window, "empty_window"),
                    FORMULA_VERSION,
                )
            )
    connection.executemany(
        "INSERT INTO trial_windows(trial_id,window,start_ns,end_ns,duration_ns,available,unavailable_reason,formula_version) "
        "VALUES (?,?,?,?,?,?,?,?)",
        rows,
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
