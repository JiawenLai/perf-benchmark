import pytest

from perf_benchmark.core.models import Run, Session, Trial, Turn
from perf_benchmark.plugins.builtin.metrics.standard import StandardMetrics


def _measured_run() -> Run:
    turn = Turn(
        id="turn-metrics",
        request={"messages": [{"role": "user", "content": "hello"}]},
        status="succeeded",
        measurements={
            "started_ns": 1_000_000_000,
            "request_sent_ns": 1_000_000_000,
            "first_output_ns": 1_100_000_000,
            "output_chunk_offsets_ns": [
                1_100_000_000,
                1_120_000_000,
                1_150_000_000,
            ],
            "completed_ns": 1_300_000_000,
            "prompt_tokens": 20,
            "completion_tokens": 5,
            "cached_tokens": 2,
            "attempts": 1,
            "http_status": 200,
        },
    )
    session = Session(
        id="session-metrics",
        turns=[turn],
        status="succeeded",
        measurements={
            "started_ns": 1_000_000_000,
            "completed_ns": 1_300_000_000,
        },
    )
    trial = Trial(
        id="trial-metrics",
        sessions=[session],
        status="succeeded",
        measurements={
            "started_ns": 1_000_000_000,
            "completed_ns": 1_300_000_000,
            "target_concurrency": 1,
            "in_flight_timeline": [
                (1_000_000_000, 0),
                (1_000_000_000, 1),
                (1_300_000_000, 0),
            ],
            "active_sessions_timeline": [
                (1_000_000_000, 0),
                (1_000_000_000, 1),
                (1_300_000_000, 0),
            ],
        },
    )
    run = Run(
        id="run-metrics",
        name="metrics",
        trials=[trial],
        status="succeeded",
    )
    run.link()
    return run


async def test_metrics_calculates_catalog_from_mock_measurements(stage_context) -> None:
    run = _measured_run()

    result = await StandardMetrics().calculate(
        run,
        stage_context("metrics", run=run),
    )

    assert result is run
    assert run.metrics["ttft"]["statistics"]["p50"] == 100.0
    assert run.metrics["tpot"]["statistics"]["p50"] == 50.0
    assert run.metrics["itl"]["source"] == "sse_chunk"
    assert run.metrics["workload_rps"]["statistics"]["value"] == pytest.approx(
        10 / 3
    )
    assert run.metrics["goodput_rate"]["unavailable_reason"] == "slo_not_configured"
    assert run.metrics["token_cache_token_hit_rate"]["statistics"]["value"] == 0.1
    assert run.events[-1]["name"] == "metrics.calculated"
