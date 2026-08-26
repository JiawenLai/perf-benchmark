from __future__ import annotations

from datetime import datetime, timezone

from perf_benchmark.core.events import (
    EventEnvelope,
    PermitUnmet,
    RequestRetried,
    RunPhase,
    SessionStarted,
)
from perf_benchmark.results.fact_acceptance import (
    ArrivalFactCommand,
    RequestFactCommand,
    SessionFactCommand,
    classify_fact_batch,
)


def _event(event_id: str, payload: object, sequence: int) -> EventEnvelope:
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


def test_classification_builds_payload_specific_fact_commands() -> None:
    batch = classify_fact_batch(
        [
            _event("arrival", PermitUnmet(100, "late"), 1),
            _event("request", RequestRetried("request-1", "attempt-1"), 2),
            _event("session", SessionStarted("session-1", "unit-1"), 3),
        ]
    )

    arrival = batch.arrivals[0]
    request = batch.requests[0]
    session = batch.sessions[0]
    assert isinstance(arrival, ArrivalFactCommand)
    assert isinstance(request, RequestFactCommand)
    assert isinstance(session, SessionFactCommand)
    assert not isinstance(arrival, EventEnvelope)
    assert not isinstance(request, EventEnvelope)
    assert not isinstance(session, EventEnvelope)
    assert (arrival.event_id, arrival.trial_id, arrival.payload) == (
        "arrival",
        "trial",
        PermitUnmet(100, "late"),
    )
    assert (request.event_id, request.payload) == (
        "request",
        RequestRetried("request-1", "attempt-1"),
    )
    assert (session.event_id, session.payload) == (
        "session",
        SessionStarted("session-1", "unit-1"),
    )
