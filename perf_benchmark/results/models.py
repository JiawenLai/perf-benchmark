from __future__ import annotations

from dataclasses import dataclass
from perf_benchmark.core.models import CriteriaLogic, MetricName

DEFAULT_REPORT_FILENAME, REPORT_POST_PROCESS_KIND, MYSQL_POST_PROCESS_KIND = (
    "perf_report.html",
    "report",
    "mysql",
)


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
    statistic: str | None = None


@dataclass(frozen=True, slots=True)
class CriteriaSummary:
    passed: bool
    logic: CriteriaLogic
    checks: tuple[CriterionCheck, ...]


@dataclass(frozen=True, slots=True)
class MetricDistribution:
    count: int
    mean: float | None
    std: float | None
    minimum: float | None
    maximum: float | None
    p1: float | None
    p5: float | None
    p10: float | None
    p50: float | None
    p90: float | None
    p95: float | None
    p99: float | None
    # Mean after removing the lowest and highest 10% of samples. This is
    # distinct from warm-up/request filtering.
    trimmed_mean_10pct: float | None = None


@dataclass(frozen=True, slots=True)
class TrialSummary:
    total: int
    succeeded: int
    failed: int
    request_throughput: float
    session_arrival_rate: float
    output_token_throughput: float
    mean_input_tokens: float | None
    mean_output_tokens: float | None
    ttft: MetricDistribution
    e2e: MetricDistribution
    tpot: MetricDistribution
    itl: MetricDistribution
    prefill_throughput: MetricDistribution
    decode_throughput: MetricDistribution
    sessions_started: int
    sessions_completed: int
    sessions_failed: int
    session_success_rate: float
    session_duration: MetricDistribution
    goodput: GoodputSummary
    sweep_guard: CriteriaSummary
    capacity: CriteriaSummary
    total_prompt_tokens: int | None = None
    total_completion_tokens: int | None = None
    total_cached_tokens: int | None = None
    total_new_prompt_tokens: int | None = None
    input_token_throughput: float | None = None
    cached_prompt_throughput: float | None = None
    new_prompt_throughput: float | None = None
    mean_output_throughput: float | None = None
    total_token_throughput: float | None = None
    # Decode throughput has two useful, but different, aggregate meanings:
    # arithmetic mean of per-request throughput and the reciprocal of mean
    # TPOT (the requested harmonic-style aggregate).
    decode_throughput_harmonic_mean: float | None = None
    # Weighted by output tokens after the first token, matching the TPOT
    # denominator used by the per-request decode formula.
    decode_throughput_token_weighted_mean: float | None = None
    token_cache_observable_requests: int = 0
    token_cache_hit_requests: int = 0
    token_cache_observation_rate: float | None = None
    token_cache_request_hit_rate: float | None = None
    token_cache_token_hit_rate: float | None = None
    session_first_turn_ttft: MetricDistribution | None = None
    session_subsequent_turn_ttft: MetricDistribution | None = None
    session_completed_turns_total: int = 0
    session_expected_turns_total: int | None = None
    session_incomplete_count: int = 0
    session_cache_by_turn: dict[str, dict[str, float | int | None]] | None = None
    avg_decoded_tokens_per_iter: float | None = None
    approx_spec_acceptance_rate: float | None = None
    workload_windows: dict[str, dict[str, float]] | None = None
    duration_s: float | None = None
    rejected: int = 0
    expired: int = 0
    attempts: int = 0
    retries: int = 0
    offered: int = 0
    admitted: int = 0
    unmet_permits: int = 0
    target_concurrency: int | None = None
    target_active_sessions: int | None = None
    overall_successful_concurrency: float | None = None
    steady_successful_concurrency: float | None = None
    overall_actual_in_flight_concurrency: float | None = None
    steady_actual_in_flight_concurrency: float | None = None
    overall_actual_active_sessions: float | None = None
    steady_actual_active_sessions: float | None = None
    max_observed_occupancy: int | None = None
    steady_occupancy_threshold: int | None = None
    steady_state_available: bool = False
    capacity_qualified: bool = True
    sweep_qualified: bool = True
    steady_duration_s: float | None = None
    underfill_duration_s: float | None = None
    client_healthy: bool = True


def metric_distribution_values(
    prefix: str, distribution: MetricDistribution, *, descending: bool = False
) -> dict[str, float | None]:
    tail = (
        (distribution.p10, distribution.p5, distribution.p1)
        if descending
        else (distribution.p90, distribution.p95, distribution.p99)
    )
    mean_statistic = "am" if prefix in {"tpot", MetricName.DECODE_THROUGHPUT.value} else "mean"
    values = {
        f"{prefix}.{mean_statistic}": distribution.mean,
        f"{prefix}.median": distribution.p50,
        f"{prefix}.min": distribution.minimum,
        f"{prefix}.max": distribution.maximum,
        f"{prefix}.p90": tail[0],
        f"{prefix}.p95": tail[1],
        f"{prefix}.p99": tail[2],
    }
    if prefix in {"tpot", MetricName.DECODE_THROUGHPUT.value}:
        values[f"{prefix}.tm"] = distribution.trimmed_mean_10pct
    return values


def trial_metric_values(summary: TrialSummary) -> dict[str, float]:
    values = {
        "request_throughput": summary.request_throughput,
        "output_token_throughput": summary.output_token_throughput,
        **metric_distribution_values("ttft", summary.ttft),
        **metric_distribution_values("e2el", summary.e2e),
        **metric_distribution_values("tpot", summary.tpot),
        **metric_distribution_values(
            MetricName.PREFILL_THROUGHPUT.value, summary.prefill_throughput
        ),
        **metric_distribution_values(
            MetricName.DECODE_THROUGHPUT.value,
            summary.decode_throughput,
            descending=True,
        ),
    }
    return {name: value for name, value in values.items() if value is not None}
