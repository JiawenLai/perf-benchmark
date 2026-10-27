"""Effective vs Active time-weighted rates on a synthetic timeline."""

import asyncio

import pytest

from perf_benchmark.core.models import (
    LifecycleMeasurements,
    RequestMeasurements,
    Run,
    Trial,
    Turn,
    TurnMeasurements,
)
from perf_benchmark.pipeline.contracts.facts import (
    LoadProfile,
    RepetitionPlan,
    ResourceLimits,
    TrialFact,
    TrialSchedulingFact,
)
from perf_benchmark.pipeline.preparation.payloads import PayloadRef
from perf_benchmark.pipeline.results.metrics import MetricsRuntime
from perf_benchmark.plugins.metrics.standard import StandardMetrics
from perf_benchmark.plugins.metrics.standard.distribution_calculations import FORMULA_VERSION
from perf_benchmark.plugins.metrics.standard.phase_rates import (
    PhaseSeries,
    classify_phases,
    integrate_intervals,
    phase_rates,
    total_rates,
)


def _fact(trial: Trial) -> TrialFact:
    return TrialFact(
        trial.id,
        trial.status,
        LoadProfile("test", target_concurrency=1, max_concurrency=1, max_active_sessions=1),
        ResourceLimits(1, 1, 1),
        None,
        RepetitionPlan(),
        TrialSchedulingFact(),
    )


def test_sparse_prefill_active_is_much_larger_than_effective():
    # Two 100 ms prefills of 1,000 tokens, separated by seconds of idle.
    start, end = 0, 10_000_000_000
    intervals = (
        (0, 100_000_000, 10_000.0),
        (5_000_000_000, 5_100_000_000, 10_000.0),
    )
    tokens, active_ns = integrate_intervals(intervals, start, end)
    assert tokens == pytest.approx(2000)
    assert active_ns == 200_000_000
    effective, active, reason = phase_rates(
        PhaseSeries(intervals, 2, 0), start, end, "no_samples"
    )
    assert reason is None
    assert effective == pytest.approx(200)
    assert active == pytest.approx(10_000)
    assert active / effective == pytest.approx(50)


def test_overlapping_prefill_uses_the_union_of_clocks():
    # Same burst twice. Active duration is 100 ms, not 200 ms.
    start, end = 0, 10_000_000_000
    intervals = (
        (0, 100_000_000, 10_000.0),
        (0, 100_000_000, 10_000.0),
    )
    tokens, active_ns = integrate_intervals(intervals, start, end)
    assert tokens == pytest.approx(2000)
    assert active_ns == 100_000_000
    effective, active, reason = phase_rates(
        PhaseSeries(intervals, 2, 0), start, end, "no_samples"
    )
    assert reason is None
    assert effective == pytest.approx(200)
    assert active == pytest.approx(20_000)
    # The record arithmetic mean of the two 10,000 tok/s rates stays 10,000.
    assert active == pytest.approx(20_000)


def test_clipped_phase_keeps_only_the_in_window_token_fraction():
    tokens, active_ns = integrate_intervals(
        ((0, 100_000_000, 10_000.0),), 50_000_000, 10_000_000_000
    )
    assert tokens == pytest.approx(500)
    assert active_ns == 50_000_000
    effective, active, reason = phase_rates(
        PhaseSeries(((0, 100_000_000, 10_000.0),), 1, 0),
        50_000_000,
        10_000_000_000,
        "no_samples",
    )
    assert reason is None
    assert active == pytest.approx(10_000)
    assert effective == pytest.approx(500 / 9.95)


def test_active_total_uses_the_union_of_prefill_and_decode():
    start, end = 0, 10_000_000_000
    prefill = PhaseSeries(((0, 1_000_000_000, 100.0),), 1, 0)
    decode = PhaseSeries(((1_000_000_000, 3_000_000_000, 50.0),), 1, 0)
    effective, active, reason = total_rates(prefill, decode, start, end, None, None)
    assert reason is None
    assert effective == pytest.approx(20)
    assert active == pytest.approx(200 / 3)


def test_missing_phase_usage_does_not_publish_a_partial_rate():
    rows = [("stream", "text", 0, 100, 200, None, 2, None, 10.0)]
    prefill, decode = classify_phases(rows, 0, 1_000)
    assert (prefill.known, prefill.missing) == (0, 1)
    assert decode.known == 1
    effective, active, reason = phase_rates(prefill, 0, 1_000, "no_samples")
    assert (effective, active, reason) == (None, None, "usage_not_reported")
    total_effective, _, total_reason = total_rates(
        prefill, decode, 0, 1_000, "usage_not_reported", "no_samples"
    )
    assert total_effective is None
    assert total_reason == "usage_not_reported"


def _turn(turn_id, offered, request, first, last, completed, prompt, completion, *, mode="stream"):
    return Turn(
        id=turn_id,
        request_payload_ref=PayloadRef(0, 1),
        status="succeeded",
        usage={"prompt_tokens": prompt, "completion_tokens": completion},
        measurements=TurnMeasurements(
            lifecycle=LifecycleMeasurements(started_ns=request),
            request=RequestMeasurements(
                attempts=1,
                response_mode=mode,
                offered_ns=offered,
                started_ns=request,
                first_output_ns=first,
                last_output_ns=last,
                response_completed_ns=completed,
                output_event_count=2 if first is not None and last is not None and last > first else 0,
            ),
        ),
    )


async def _finalize(stage_context, turns):
    run = Run(name="phase-rates")
    ctx = stage_context("metrics", run=run)
    trial = Trial(id="trial", status="succeeded")
    runtime = await MetricsRuntime.create(
        StandardMetrics({}), ctx, publish_results=lambda batch: None, wait_for_results=lambda: asyncio.sleep(0)
    )
    collector = await runtime.open_trial(trial)
    for turn in turns:
        collector.record_turn(turn)
    points = (await collector.finalize(trial, _fact(trial))).points
    await collector.close()
    await runtime.finalize(run)
    await runtime.close()
    return trial, points


def _overall(points, name, statistic="value"):
    found = [
        point for point in points
        if point.window == "overall" and point.metric == name and point.statistic == statistic
    ]
    assert len(found) == 1
    return found[0]


async def test_client_phase_occupancy_includes_failed_and_cancelled_turns(stage_context):
    second = 1_000_000_000
    turns = [
        _turn("success", 0, 0, second, 4 * second, 4 * second, 10, 2),
        _turn("failed", second, second, 2 * second, 5 * second, 5 * second, 10, 2),
        _turn("cancelled", 2 * second, 2 * second, None, None, 3 * second, 10, 0),
    ]
    turns[1].status = "failed"
    turns[2].status = "cancelled"
    for turn in turns:
        turn.measurements.request.admitted_ns = turn.measurements.request.started_ns
    _, points = await _finalize(stage_context, turns)
    duration = (5 * second + 1) / second
    assert _overall(points, "pre_output_concurrency").value == pytest.approx(3 / duration)
    assert _overall(points, "output_concurrency").value == pytest.approx(6 / duration)
    for name in ("offered_rps", "admitted_rps", "completed_rps"):
        assert _overall(points, name).value == pytest.approx(3 / duration)
    assert _overall(points, "workload_rps").value == pytest.approx(1 / duration)


@pytest.mark.parametrize("mode,first", [("non_stream", 1), ("stream", -1)])
async def test_client_phase_occupancy_rejects_partial_or_invalid_timing(stage_context, mode, first):
    turn = _turn("unknown", 0, 0, first, 2, 3, 10, 2, mode=mode)
    _, points = await _finalize(stage_context, [turn])
    for name in ("pre_output_concurrency", "output_concurrency"):
        point = _overall(points, name)
        assert point.value is None
        assert point.unavailable_reason == "partial_phase_timing"


async def test_backend_locks_sparse_overlap_and_credit_gap(stage_context):
    # A and C share one prefill/decode burst. B repeats it after a long idle gap.
    # Each offer is 50 ms before send, so effective_latency includes that wait.
    gap = 50_000_000
    turns = []
    for turn_id, request in (("a", 0), ("c", 0), ("b", 5_000_000_000)):
        turns.append(_turn(
            turn_id, request - gap, request, request + 100_000_000, request + 200_000_000,
            request + 200_000_000, 1000, 2,
        ))
    trial, points = await _finalize(stage_context, turns)
    window = next(item for item in trial.measurements.metric_windows if item.window == "overall")
    assert window.start_ns == -gap
    assert window.end_ns == 5_200_000_000 + 1

    prefill = (
        (0, 100_000_000, 10_000.0),
        (0, 100_000_000, 10_000.0),
        (5_000_000_000, 5_100_000_000, 10_000.0),
    )
    decode = (
        (100_000_000, 200_000_000, 10.0),
        (100_000_000, 200_000_000, 10.0),
        (5_100_000_000, 5_200_000_000, 10.0),
    )
    prefill_effective, prefill_active, reason = phase_rates(
        PhaseSeries(prefill, 3, 0), window.start_ns, window.end_ns, "no_samples"
    )
    decode_effective, decode_active, decode_reason = phase_rates(
        PhaseSeries(decode, 3, 0), window.start_ns, window.end_ns, "no_samples"
    )
    total_effective, total_active, total_reason = total_rates(
        PhaseSeries(prefill, 3, 0), PhaseSeries(decode, 3, 0),
        window.start_ns, window.end_ns, None, None,
    )
    assert reason is None and decode_reason is None and total_reason is None
    assert prefill_active == pytest.approx(15_000)
    assert prefill_active > prefill_effective * 10

    published = {
        "effective_prefill_throughput": prefill_effective,
        "active_prefill_throughput": prefill_active,
        "effective_decode_throughput": decode_effective,
        "active_decode_throughput": decode_active,
        "effective_total_throughput": total_effective,
        "active_total_throughput": total_active,
    }
    for name, expected in published.items():
        point = _overall(points, name)
        assert point.availability == "available"
        assert point.unit == "tok/s"
        assert point.source == "time_weighted_phase"
        assert point.formula_version == FORMULA_VERSION
        assert point.value == pytest.approx(expected)

    # Record means stay the per-request average. Overlap makes Active larger.
    assert _overall(points, "prefill_throughput", "am").value == pytest.approx(10_000)
    assert _overall(points, "decode_throughput", "am").value == pytest.approx(10)
    assert _overall(points, "active_prefill_throughput").value != pytest.approx(
        _overall(points, "prefill_throughput", "am").value
    )
    assert _overall(points, "effective_latency", "p50").value == pytest.approx(0.25)
    assert _overall(points, "e2e", "p50").value == pytest.approx(0.2)


@pytest.mark.parametrize(
    ("prompt", "expected", "reason"),
    [
        pytest.param(100, (25, 50, 30, 30), None, id="positive-and-zero"),
        pytest.param(0, (0, 0, 5, 5), None, id="all-zero"),
        pytest.param(None, (None, None, None, None), "partial_usage", id="missing-and-zero"),
    ],
)
async def test_zero_prompt_usage_preserves_phase_active_time(stage_context, prompt, expected, reason):
    # Both prefills occupy one second, including the one with zero prompt tokens.
    # Two ten-token decodes occupy the remaining two seconds of the four-second run.
    _, points = await _finalize(stage_context, [
        _turn("first", 0, 0, 1_000_000_000, 2_000_000_000, 2_000_000_000, prompt, 11),
        _turn("zero", 2_000_000_000, 2_000_000_000, 3_000_000_000,
              4_000_000_000, 4_000_000_000, 0, 11),
    ])
    for name, value in zip((
        "effective_prefill_throughput",
        "active_prefill_throughput",
        "effective_total_throughput",
        "active_total_throughput",
    ), expected):
        point = _overall(points, name)
        assert point.unavailable_reason == reason
        if value is None:
            assert point.availability == "unavailable"
            assert point.value is None
        else:
            assert point.availability == "available"
            assert point.value == pytest.approx(value)


async def test_non_streaming_phase_rates_stay_unavailable_and_credit_latency_remains(stage_context):
    trial, points = await _finalize(stage_context, [
        _turn("plain", 0, 10_000_000, None, None, 110_000_000, 4, 3, mode="non_stream"),
    ])
    for name in (
        "effective_prefill_throughput",
        "active_prefill_throughput",
        "effective_decode_throughput",
        "active_decode_throughput",
        "effective_total_throughput",
        "active_total_throughput",
    ):
        point = _overall(points, name)
        assert point.availability == "unavailable"
        assert point.unavailable_reason == "non_streaming_response"
        assert point.value is None
    latency = _overall(points, "effective_latency", "p50")
    assert latency.value == pytest.approx(0.11)
    assert _overall(points, "e2e", "p50").value == pytest.approx(0.1)
    assert trial.measurements.metric_windows


async def test_effective_latency_without_offer_clock_is_unavailable(stage_context):
    turn = _turn("late", None, 0, 100_000_000, 200_000_000, 200_000_000, 1000, 2)
    _, points = await _finalize(stage_context, [turn])
    latency = _overall(points, "effective_latency", "am")
    assert latency.availability == "unavailable"
    assert latency.unavailable_reason == "credit_clock_not_observed"
    assert _overall(points, "e2e", "p50").availability == "available"
    assert _overall(points, "active_prefill_throughput").availability == "available"
