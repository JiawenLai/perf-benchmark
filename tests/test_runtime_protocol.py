from __future__ import annotations

import pytest

from perf_benchmark.core.runtime_protocol import (
    RuntimeCommand,
    RuntimeCommandKind,
    RuntimeEvent,
    RuntimeEventKind,
    validate_runtime_event,
)


def test_runtime_commands_and_events_have_stable_transport_shape() -> None:
    command = RuntimeCommand(
        RuntimeCommandKind.EXECUTE,
        "run-1",
        "trial-1",
        "attempt-1",
        {"request_id": "request-1"},
    )
    event = RuntimeEvent(
        RuntimeEventKind.DELTA,
        "run-1",
        3,
        "trial-1",
        "attempt-1",
        {"text": "ok"},
    )

    assert command.as_dict()["kind"] == "execute"
    assert event.as_dict()["kind"] == "delta"
    assert event.as_dict()["payload"] == {"text": "ok"}
    validate_runtime_event(event)


def test_runtime_event_validation_rejects_unordered_or_unexplained_failures() -> None:
    with pytest.raises(ValueError, match="sequence"):
        validate_runtime_event(RuntimeEvent(RuntimeEventKind.READY, "run-1", -1))
    with pytest.raises(ValueError, match="error_code"):
        validate_runtime_event(RuntimeEvent(RuntimeEventKind.FAILED, "run-1", 0))
