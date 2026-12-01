"""AgentX v1.0.7 formulas over the explicit profiling Trial.

The scheduler assigns each request to a phase in its execution plan. The Host
persists that classification, including requests completed across the warmup
barrier or during drain. No request-start or completion-time filter is applied.
Warmup remains in the reliable facts and the ordinary metrics; this separate
AgentX view selects only requests assigned to profiling.

Reference: SemiAnalysisAI/agentx-harness at
0f885254c30522e58b601848ca70d5bed1662694. RequestLatencyMetric ends at the last
content response, not HTTP completion. The duration-coverage check, in contrast,
uses request completion for requests with an observable ITL. These formulas use
this client's existing output-event clocks and server completion usage; they do
not certify equivalent protocol output qualification or an official submission.
"""

from __future__ import annotations

from perf_benchmark.core.models import MetricWindowMeasurement
from perf_benchmark.pipeline.contracts.facts import TrialFact
from perf_benchmark.pipeline.contracts.results import MetricPoint
from perf_benchmark.plugins.metrics.standard.catalog import MetricDefinition


WINDOW = "agentx_profiling"
FORMULA_VERSION = "agentx-v1.0.7-derived-v2"
METRICS = (
    MetricDefinition("agentx_request_itl", "ms", ("n", "eligible_n", "am")),
    MetricDefinition("agentx_output_token_throughput", "tok/s", ("value",)),
    MetricDefinition("agentx_ttft_duration_coverage", "ratio", ("value",)),
    MetricDefinition("agentx_itl_duration_coverage", "ratio", ("value",)),
)
_DEFINITIONS = {metric.name: metric for metric in METRICS}
_REQUIRED_COVERAGE = 0.95


def profiling_report(db, fact: TrialFact):
    """Derive formal metrics and explicitly partial scenario checks at finalize."""
    replay = fact.scheduling.agentx
    if replay is None:
        return (), (), {}
    if fact.load_profile.mode != "agentx-replay":
        raise ValueError("AgentX profiling facts require the agentx-replay load profile")

    row = db.execute(
        """
        WITH cohort AS (
            SELECT *, CASE
                WHEN status='succeeded' AND response_mode='stream'
                  AND output_kind='text' AND ttft IS NOT NULL
                  AND completion>1 AND first_ns>=request_ns AND last_ns>=first_ns
                THEN (last_ns-first_ns)/1000000.0/(completion-1)
            END AS agentx_itl
            FROM turns WHERE trial_id=? AND phase='profiling'
        )
        SELECT count(*) FILTER (status='succeeded'),
               count(*) FILTER (status='failed'),
               count(*) FILTER (status='cancelled'),
               count(completion) FILTER (status='succeeded' AND completion>=0),
               sum(completion) FILTER (status='succeeded' AND completion>=0),
               count(agentx_itl), avg(agentx_itl),
               count(*) FILTER (status='succeeded' AND ttft IS NOT NULL AND first_ns>=request_ns),
               max(first_ns) FILTER (status='succeeded' AND ttft IS NOT NULL AND first_ns>=request_ns),
               count(response_completed_ns) FILTER (agentx_itl IS NOT NULL),
               max(response_completed_ns) FILTER (agentx_itl IS NOT NULL)
        FROM cohort
        """,
        [fact.trial_id],
    ).fetchone()
    succeeded, failed, cancelled, usage_n, total_output, itl_n, itl_mean, ttft_n, last_first, end_n, last_end = row
    start, end = replay.profiling_started_ns, replay.profiling_finished_ns
    observed_duration_s = (end - start) / 1e9
    expected_duration_ns = replay.profiling_duration_s * 1e9

    def coverage(timestamp):
        # The reference explicitly returns zero when no required signal exists.
        return min(1.0, max(0.0, (timestamp - start) / expected_duration_ns)) if timestamp is not None else 0.0

    ttft_coverage, itl_coverage = coverage(last_first), coverage(last_end)
    throughput = total_output / observed_duration_s if succeeded and usage_n == succeeded else None
    points = []

    def point(name, statistic, value, count, *, reason=None, source):
        points.append(MetricPoint(
            "trial", fact.trial_id, WINDOW, name, statistic, value,
            "samples" if statistic in {"n", "eligible_n"} else _DEFINITIONS[name].unit, FORMULA_VERSION,
            "available" if value is not None else "unavailable",
            None if value is not None else reason,
            source if value is not None else None,
            count, succeeded, max(0, succeeded-count),
        ))

    for statistic, value in (("n", itl_n), ("eligible_n", succeeded), ("am", itl_mean)):
        point("agentx_request_itl", statistic, value, itl_n,
              reason="no_eligible_samples", source="protocol_output_event+server_usage")
    point("agentx_output_token_throughput", "value", throughput, usage_n,
          reason="no_successful_requests" if not succeeded else "incomplete_completion_usage",
          source="server_usage+profiling_clock")
    point("agentx_ttft_duration_coverage", "value", ttft_coverage, ttft_n,
          source="protocol_output_event+profiling_clock")
    point("agentx_itl_duration_coverage", "value", itl_coverage, end_n,
          source="client_clock+profiling_clock")

    invalid_reasons = []
    if fact.status != "succeeded":
        invalid_reasons.append("profiling_not_completed")
    if not replay.warmup_completed:
        invalid_reasons.append("warmup_not_completed")
    if min(ttft_coverage, itl_coverage) < _REQUIRED_COVERAGE:
        invalid_reasons.append("profile_metric_duration_coverage_insufficient")
    unknown_reasons = [
        "scenario_rule_lock_not_verified",
        "context_overflow_not_classified",
        "protocol_output_qualification_not_verified",
    ]
    if replay.cache_isolation != "verified":
        unknown_reasons.append("cache_isolation_not_verified")
    diagnostics = {
        "reference_version": replay.reference_version,
        "formula_version": FORMULA_VERSION,
        "cohort": "profiling_credit_requests_including_drain",
        "latency_sample_status": "succeeded",
        "request_itl_endpoint": "last_output_event",
        "token_count_source": "server_completion_tokens",
        "profiling_duration_s": replay.profiling_duration_s,
        "observation_duration_s": observed_duration_s,
        "succeeded": succeeded,
        "failed": failed,
        "cancelled": cancelled,
        "completion_usage_observed": usage_n,
        "warmup_completed": replay.warmup_completed,
        "cache_isolation": replay.cache_isolation,
        "latency_coverage": {
            "required_ratio": _REQUIRED_COVERAGE,
            "ttft_ratio": ttft_coverage,
            "itl_ratio": itl_coverage,
            "passed": min(ttft_coverage, itl_coverage) >= _REQUIRED_COVERAGE,
        },
        "submission_valid": False if invalid_reasons else None,
        "submission_status": "fail" if invalid_reasons else "unknown",
        "submission_invalid_reasons": invalid_reasons,
        "submission_unknown_reasons": unknown_reasons,
    }
    window = MetricWindowMeasurement(
        window=WINDOW, start_ns=start, end_ns=end, duration_s=observed_duration_s,
        availability="available", unavailable_reason=None,
    )
    return tuple(points), (window,), {"agentx": diagnostics}
