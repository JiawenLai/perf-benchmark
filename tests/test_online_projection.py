from datetime import datetime, timezone

import pytest

from perf_benchmark.core.events import EventEnvelope, RunPhase, SessionCompleted, SessionStarted
from perf_benchmark.results.reducer import OnlineProjection


def _event(event_id: str, sequence: int, payload) -> EventEnvelope:
    return EventEnvelope(
        event_id,
        sequence,
        1,
        "run",
        "trial",
        RunPhase.STEADY,
        datetime.now(timezone.utc),
        sequence,
        payload,
    )


def test_online_projection_requires_durable_acceptance_and_deduplicates() -> None:
    started = _event("start", 0, SessionStarted("session", "unit"))
    completed = _event("complete", 1, SessionCompleted("session", 1))
    projection = OnlineProjection()

    with pytest.raises(ValueError, match="durably accepted"):
        projection.apply(started)
    assert projection.apply(started, durable=True)
    assert not projection.apply(started, durable=True)
    assert projection.apply(completed, durable=True)
    assert projection.snapshot()["sessions"]["completed"] == 1


def test_online_final_snapshot_converges_with_replay() -> None:
    events = (
        _event("start", 0, SessionStarted("session", "unit")),
        _event("complete", 1, SessionCompleted("session", 1)),
    )
    online = OnlineProjection()
    for event in events:
        online.apply(event, durable=True)
    final = online.finalize()

    assert final == OnlineProjection.replay(events)
    with pytest.raises(RuntimeError, match="finalized"):
        online.apply(_event("late", 2, SessionStarted("late", "unit")), durable=True)


def test_snapshot_is_a_copy() -> None:
    projection = OnlineProjection()
    projection.apply(_event("start", 0, SessionStarted("session", "unit")), durable=True)
    snapshot = projection.snapshot()
    snapshot["sessions"]["started"] = 999
    assert projection.snapshot()["sessions"]["started"] == 1
