from __future__ import annotations

from datetime import datetime, timezone

from perf_benchmark.application.observability.unofficial_live_series import UnofficialLiveSeries
from perf_benchmark.core.events import EventEnvelope, RequestCompleted, RequestFailed, RunPhase
from perf_benchmark.core.models import ChatInput, Message
from perf_benchmark.core.runtime import RequestOutcome, RequestResult, RequestSpec


def _spec(request_id: str) -> RequestSpec:
    return RequestSpec(
        run_id="run",
        trial_id="trial",
        request_id=request_id,
        attempt_id=f"{request_id}-a",
        source_request_id=request_id,
        session_id=None,
        turn_id=None,
        input=ChatInput(messages=(Message("user", "x"),)),
        max_output_tokens=8,
    )


def _envelope(payload, *, phase=RunPhase.STEADY, sequence=1) -> EventEnvelope:
    return EventEnvelope(
        f"e{sequence}",
        sequence,
        1,
        "run",
        "trial",
        phase,
        datetime.now(timezone.utc),
        sequence,
        payload,
    )


def _success(
    request_id: str,
    *,
    started: int,
    first: int,
    completed: int,
    completion: int = 5,
    prompt: int = 10,
) -> RequestResult:
    return RequestResult(
        spec=_spec(request_id),
        outcome=RequestOutcome.SUCCESS,
        scheduled_offset_ns=started,
        started_offset_ns=started,
        first_output_offset_ns=first,
        completed_offset_ns=completed,
        prompt_tokens=prompt,
        completion_tokens=completion,
    )


def test_snapshot_is_arithmetic_means_not_percentiles() -> None:
    series = UnofficialLiveSeries()
    series.offer(
        _envelope(
            RequestCompleted("r1", _success("r1", started=0, first=1_000_000, completed=3_000_000)),
            sequence=1,
        )
    )
    series.offer(
        _envelope(
            RequestCompleted("r2", _success("r2", started=0, first=3_000_000, completed=5_000_000)),
            sequence=2,
        )
    )
    snap = series.snapshot()
    assert snap["ttft"] == (1.0, 2.0)
    assert "tpot" in snap and "decode_throughput" in snap
    assert "p50" not in snap and "p99" not in snap


def test_warmup_and_failures_are_ignored() -> None:
    series = UnofficialLiveSeries()
    series.offer(
        _envelope(
            RequestCompleted("w", _success("w", started=0, first=1_000_000, completed=2_000_000)),
            phase=RunPhase.WARMUP,
        )
    )
    series.offer(
        _envelope(
            RequestFailed(
                "f",
                RequestResult(
                    spec=_spec("f"),
                    outcome=RequestOutcome.CLIENT_ERROR,
                    scheduled_offset_ns=0,
                    started_offset_ns=0,
                    first_output_offset_ns=None,
                    completed_offset_ns=1,
                ),
            )
        )
    )
    assert series.snapshot() == {}


def test_discard_empties_the_ring() -> None:
    series = UnofficialLiveSeries()
    series.activate()
    series.offer(
        _envelope(RequestCompleted("r1", _success("r1", started=0, first=1_000_000, completed=3_000_000)))
    )
    assert UnofficialLiveSeries.active() is series
    assert series.snapshot()
    series.discard()
    assert series.snapshot() == {}
    assert UnofficialLiveSeries.active() is None
