import pytest

from perf_benchmark.core.models import (
    LifecycleMeasurements,
    RequestMeasurements,
    Run,
    Session,
    SessionMeasurements,
    Turn,
    TurnMeasurements,
)
from perf_benchmark.pipeline.measurement import StreamSample, StreamTrace
from perf_benchmark.pipeline.payloads import PayloadRef
from perf_benchmark.plugins.metrics.standard import StandardMetrics
from perf_benchmark.plugins.metrics.standard.catalog import METRIC_CATALOG
from perf_benchmark.plugins.metrics.standard.distributions import (
    repetition_statistics,
)
from perf_benchmark.plugins.metrics.standard.windows import (
    WINDOW_ORDER,
    measurement_windows,
)


async def test_standard_metrics_builds_complete_five_window_matrix(
    stage_context,
) -> None:
    run = Run(name="metrics")
    ctx = stage_context(
        "metrics",
        {"steady": {"min_ratio": 0.9, "min_duration_s": 0.01}},
        run,
    )
    trial = ctx.run.trial
    trial.parameters["concurrency"] = 1
    trial.status = "succeeded"
    runtime = await StandardMetrics().bind(run, ctx)
    collector = await runtime.open_trial(trial)
    turn = Turn(
        id="turn",
        request_payload_ref=PayloadRef(
            0, 1
        ),
        status="succeeded",
        estimated_input_tokens=20,
        usage={
            "prompt_tokens": 20,
            "completion_tokens": 5,
            "cached_tokens": 2,
        },
        measurements=TurnMeasurements(
            lifecycle=LifecycleMeasurements(started_ns=1_000_000_000),
            request=RequestMeasurements(
                attempts=1,
                started_ns=1_000_000_000,
                first_output_ns=1_100_000_000,
                last_output_ns=1_300_000_000,
                stream_finished_ns=1_300_000_000,
            ),
        ),
    )
    collector.record_occupancy("in_flight", 1_000_000_000, 1)
    collector.attach_stream(StreamTrace(turn.id, (
        StreamSample(1, 1_100_000_000, 1),
        StreamSample(2, 1_120_000_000, 1),
    )))
    collector.record_turn(turn)
    collector.record_occupancy("in_flight", 1_300_000_000, 0)
    collector.record_session(Session(
        id="session",
        trial_id=trial.id,
        turns=[turn],
        status="succeeded",
        measurements=SessionMeasurements(
            lifecycle=LifecycleMeasurements(
                started_ns=1_000_000_000,
                completed_ns=1_300_000_000,
            ),
        ),
    ))
    points = await collector.finalize(trial)
    batches = [batch async for batch in collector.iter_turn_results(trial.id)]
    await collector.release_trial(trial.id)
    await collector.close()
    assert await runtime.finalize(run) == ()
    await runtime.close()

    assert tuple(
        item.window for item in trial.measurements.metric_windows
    ) == WINDOW_ORDER
    assert len(batches) == 1
    computed_turn = batches[0][0]
    assert computed_turn.metrics["ttft"].statistics["value"] == 100.0
    assert computed_turn.metrics["tpot"].statistics["value"] == 50.0
    assert len(points) == sum(
        len(definition.statistics) for definition in METRIC_CATALOG.values()
    ) * len(WINDOW_ORDER)
    overall = {
        (point.metric, point.statistic): point
        for point in points
        if point.window == "overall"
    }
    assert overall[("ttft", "p50")].value == 100.0
    assert overall[("tpot", "p50")].value == 50.0
    assert overall[("tpot", "twm")].value == 50.0
    assert overall[("itl", "p50")].value == 20.0
    assert overall[("prefill_throughput", "hm")].value == 200.0
    assert overall[("ttft", "tm")].value == 100.0
    assert overall[("workload_rps", "value")].value == pytest.approx(10 / 3)
    assert (
        overall[("goodput_rate", "value")].unavailable_reason
        == "slo_not_configured"
    )


async def test_standard_metrics_streams_turn_results_in_bounded_batches(
    stage_context,
) -> None:
    run = Run(name="metrics-batches")
    ctx = stage_context("metrics", run=run)
    trial = ctx.run.trial
    trial.parameters["concurrency"] = 1
    trial.status = "succeeded"
    runtime = await StandardMetrics().bind(run, ctx)
    collector = await runtime.open_trial(trial)
    for index in range(257):
        collector.record_turn(Turn(
            id=f"turn-{index:03d}",
            session_id="session",
            request_payload_ref=PayloadRef(
                f"request:{index}:1", 1
            ),
            status="succeeded",
            measurements=TurnMeasurements(
                lifecycle=LifecycleMeasurements(started_ns=index + 1),
                request=RequestMeasurements(
                    started_ns=index + 1,
                    first_output_ns=index + 2,
                    last_output_ns=index + 2,
                    stream_finished_ns=index + 2,
                ),
            ),
        ))
    await collector.finalize(trial)
    batches = [batch async for batch in collector.iter_turn_results(trial.id)]
    await collector.release_trial(trial.id)
    await collector.close()
    await runtime.finalize(run)
    await runtime.close()

    assert [len(batch) for batch in batches] == [256, 1]
    assert len({turn.id for batch in batches for turn in batch}) == 257


async def test_standard_metrics_rejects_orphan_stream_trace(stage_context) -> None:
    run = Run(name="metrics-orphan")
    ctx = stage_context("metrics", run=run)
    trial = ctx.run.trial
    trial.parameters["concurrency"] = 1
    runtime = await StandardMetrics().bind(run, ctx)
    collector = await runtime.open_trial(trial)
    collector.attach_stream(StreamTrace(
        "missing-turn",
        (StreamSample(1, 1, 1),),
    ))

    try:
        with pytest.raises(RuntimeError, match="orphan stream traces"):
            await collector.finalize(trial)
    finally:
        collector.record_turn(Turn(
            id="missing-turn",
            request_payload_ref=PayloadRef(0, 1),
        ))
        await collector.close()
        await runtime.close()


def test_measurement_windows_are_time_windows() -> None:
    windows, diagnostics = measurement_windows(
        (0, 100_000_000_000),
        [
            (0, 0),
            (10_000_000_000, 4),
            (80_000_000_000, 0),
        ],
        4,
        min_ratio=0.9,
        min_duration_s=1.0,
    )
    by_name = {window.name: window for window in windows}
    assert by_name["last30s"].start_ns == 70_000_000_000
    assert by_name["drop_first_20pct"].start_ns == 20_000_000_000
    assert by_name["steady_occupancy"].start_ns == 10_000_000_000
    assert by_name["steady_occupancy"].end_ns == 80_000_000_000
    assert by_name["steady_strip_10pct"].start_ns == 17_000_000_000
    assert by_name["steady_strip_10pct"].end_ns == 73_000_000_000
    assert diagnostics["steady_occupancy_threshold"] == 4


def test_repetition_statistics_cover_all_nine_summaries() -> None:
    summary = repetition_statistics([1.0, 2.0, 3.0], "point")
    assert set(summary) == {
        "median",
        "mean",
        "mad",
        "cv",
        "min",
        "max",
        "trimmed_mean_10pct",
        "bootstrap_median_ci_lower",
        "bootstrap_median_ci_upper",
    }
    assert summary["median"] == 2.0
    assert summary["trimmed_mean_10pct"] == 2.0
