"""Preserve empty successful populations, missing usage and observed zero usage.

These are typed fact replays through the production MetricsRuntime, not new HTTP
requests. Failed request usage remains a fact without entering successful means.
"""

import asyncio

import pytest

from perf_benchmark.core.models import (
    LifecycleMeasurements, RequestMeasurements, Run, Trial, Turn, TurnMeasurements,
)
from perf_benchmark.pipeline.context import MetricsContext
from perf_benchmark.pipeline.contracts.executor import AttemptResult
from perf_benchmark.pipeline.contracts.facts import (
    LoadProfile, RepetitionPlan, ResourceLimits, TrialFact, TrialSchedulingFact,
)
from perf_benchmark.pipeline.preparation.payloads import PayloadRef
from perf_benchmark.pipeline.results.measurement import ResponseTrace
from perf_benchmark.pipeline.results.metrics import MetricsRuntime
from perf_benchmark.plugins.metrics.standard import StandardMetrics
from perf_benchmark.runtime.cancellation import CancellationToken


@pytest.mark.asyncio
@pytest.mark.parametrize("failed_usage", [{}, {"prompt_tokens": 75, "completion_tokens": 30, "cached_tokens": 0}])
@pytest.mark.parametrize("success_usage", [
    None, {"prompt_tokens": 10, "completion_tokens": 2}, {"prompt_tokens": 0, "completion_tokens": 0}, {},
])
async def test_token_means_require_successful_observed_denominator(failed_usage, success_usage):
    run = Run(name="empty-success-real-failure-pattern")
    trial = Trial(id="trial", status="failed")
    batches = []
    runtime = await MetricsRuntime.create(
        StandardMetrics({}), MetricsContext(CancellationToken(), run_id=run.id),
        publish_results=batches.append, wait_for_results=lambda: asyncio.sleep(0),
    )
    collector = await runtime.open_trial(trial)
    cases = [("failed", failed_usage)]
    if success_usage is not None:
        cases.append(("succeeded", success_usage))
    try:
        for index, (status, usage) in enumerate(cases):
            start = (index + 1) * 1_000_000_000
            reasoning = status == "failed" and bool(usage)
            samples = tuple((start + 10_000_000 + n * 1_000_000, 1, 2) for n in range(30)) if reasoning else ()
            request = RequestMeasurements(
                attempts=1, response_mode="stream" if reasoning else "non_stream",
                offered_ns=start, admitted_ns=start, started_ns=start,
                first_output_ns=samples[0][0] if samples else None,
                last_output_ns=samples[-1][0] if samples else None,
                response_completed_ns=start + 50_000_000, output_event_count=len(samples),
                output_kind="non_text", http_status=400 if status == "failed" and not usage else 200,
                finish_reason="incomplete" if reasoning else None,
            )
            turn = Turn(
                PayloadRef(index, 1), id=f"turn-{index}", ordinal=index, status=status, usage=dict(usage),
                session_id=f"session-{index}",
                error="IncompleteResponse" if reasoning else "HTTP 400: upstream request rejected" if status == "failed" else None,
                measurements=TurnMeasurements(
                    lifecycle=LifecycleMeasurements(started_ns=start, completed_ns=start + 50_000_000),
                    request=request,
                ),
            )
            trace = ResponseTrace(turn.id, samples)
            collector.record_attempt(turn, AttemptResult(
                turn.id, 1, status=status, request=request, usage=dict(usage), trace=trace,
                error=turn.error, error_origin="protocol" if reasoning else "service" if status == "failed" else None,
            ))
            collector.record_turn(turn, trace)
            collector.record_occupancy("in_flight", start, 1)
            collector.record_occupancy("in_flight", start + 50_000_000, 0)
        fact = TrialFact(
            trial.id, trial.status, LoadProfile("test", target_concurrency=1, max_concurrency=1),
            ResourceLimits(1, 1, 1), None, RepetitionPlan(), TrialSchedulingFact(),
        )
        report = await collector.finalize(trial, fact)
    finally:
        await collector.close()
        await runtime.finalize(run)
        await runtime.close()
    points = {(point.metric, point.statistic): point for point in report.points if point.window == "overall"}
    for name, key in (("mean_input_tokens", "prompt_tokens"), ("mean_output_tokens", "completion_tokens")):
        point = points[name, "value"]
        if success_usage is None:
            assert point.value is None
            assert point.availability == "unavailable"
            assert point.unavailable_reason == "no_samples"
            assert point.source is None
        elif key not in success_usage:
            assert point.value is None
            assert point.availability == "unavailable"
            assert point.unavailable_reason == "usage_not_reported"
            assert point.source is None
        else:
            assert point.value == success_usage[key]
            assert point.availability == "available"
            assert point.unavailable_reason is None
            assert point.source == "server_usage"
    failed_attempt = next(record for batch in batches for record in batch.attempts if record.turn_id == "turn-0")
    failed_turn = next(record for batch in batches for record in batch.turns if record.id == "turn-0")
    assert dict(failed_attempt.usage) == failed_usage
    assert dict(failed_turn.usage) == failed_usage
    assert points["failed", "value"].value == 1
    assert points["succeeded", "value"].value == (success_usage is not None)
    if success_usage is None:
        assert points["total_prompt_tokens", "value"].value == 0
        assert points["total_completion_tokens", "value"].value == 0
