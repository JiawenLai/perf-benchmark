import pytest

from perf_benchmark.core.models import Run, Turn
from perf_benchmark.pipeline.measurement import MeasurementFact
from perf_benchmark.plugins.builtin.metrics.standard import StandardMetrics


async def test_metrics_collects_online_facts_and_finalizes_with_duckdb(stage_context) -> None:
    run = Run(name="metrics")
    ctx = stage_context("metrics", run=run)
    collector = await StandardMetrics().bind(run, ctx)
    turn = Turn(
        id="turn", request_messages=[], status="succeeded",
        estimated_input_tokens=20,
        usage={"prompt_tokens": 20, "completion_tokens": 5, "cached_tokens": 2},
        measurements={
            "request_started_ns": 1_000_000_000,
            "first_output_ns": 1_100_000_000,
            "request_finished_ns": 1_300_000_000,
            "attempts": 1,
        },
    )
    await collector.record(MeasurementFact(
        "stream.chunk", 1_100_000_000, run.id, turn_id=turn.id
    ))
    await collector.record(MeasurementFact(
        "stream.chunk", 1_120_000_000, run.id, turn_id=turn.id
    ))
    await collector.complete_turn(turn)
    await collector.record(MeasurementFact(
        "session.completed", 1_300_000_000, run.id,
        data={"status": "succeeded", "duration_ms": 300.0, "turns": 1},
    ))
    await collector.finalize(run)
    await collector.close()

    assert run.metrics["ttft"]["statistics"]["p50"] == 100.0
    assert run.metrics["tpot"]["statistics"]["p50"] == 50.0
    assert run.metrics["itl"]["statistics"]["p50"] == 20.0
    assert run.metrics["workload_rps"]["statistics"]["value"] == pytest.approx(10 / 3)
    assert run.metrics["tpot"]["statistics"]["twm"] == 50.0
    assert run.metrics["actual_in_flight_concurrency"]["statistics"]["value"] == 0.0
    assert run.metrics["goodput_rate"]["unavailable_reason"] == "slo_not_configured"
