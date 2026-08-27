from __future__ import annotations

import pytest

from perf_benchmark.core.runtime_loopback import FakeRuntimePeer, RuntimeLoopbackSession
from perf_benchmark.core.runtime_protocol import (
    RuntimeCommand,
    RuntimeCommandKind,
    RuntimeEvent,
    RuntimeEventKind,
    parse_runtime_command,
    parse_runtime_event,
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
    assert command.as_dict()["protocol_version"] == 1
    assert event.as_dict()["kind"] == "delta"
    assert event.as_dict()["payload"] == {"text": "ok"}
    validate_runtime_event(event)


def test_runtime_event_validation_rejects_unordered_or_unexplained_failures() -> None:
    with pytest.raises(ValueError, match="sequence"):
        validate_runtime_event(RuntimeEvent(RuntimeEventKind.READY, "run-1", -1))
    with pytest.raises(ValueError, match="error_code"):
        validate_runtime_event(RuntimeEvent(RuntimeEventKind.FAILED, "run-1", 0))


def test_parse_runtime_messages_reject_unknown_kind_and_version() -> None:
    with pytest.raises(ValueError, match="unknown Runtime command kind"):
        parse_runtime_command({"kind": "explode", "run_id": "run-1"})
    with pytest.raises(ValueError, match="unsupported protocol_version"):
        parse_runtime_event(
            {
                "protocol_version": 99,
                "kind": "ready",
                "run_id": "run-1",
                "sequence": 0,
            }
        )
    with pytest.raises(ValueError, match="error_code"):
        parse_runtime_event(
            {"kind": "failed", "run_id": "run-1", "sequence": 0}
        )


@pytest.mark.asyncio
async def test_runtime_loopback_runs_start_health_execute_stop_lifecycle() -> None:
    events = await RuntimeLoopbackSession().run_lifecycle(
        (
            RuntimeCommand(RuntimeCommandKind.START, "run-1"),
            RuntimeCommand(RuntimeCommandKind.HEALTH, "run-1"),
            RuntimeCommand(
                RuntimeCommandKind.EXECUTE,
                "run-1",
                "trial-1",
                "attempt-1",
                {"text": "hello"},
            ),
            RuntimeCommand(RuntimeCommandKind.STOP, "run-1"),
        )
    )

    assert [event.kind for event in events] == [
        RuntimeEventKind.READY,
        RuntimeEventKind.HEALTH,
        RuntimeEventKind.STARTED,
        RuntimeEventKind.DELTA,
        RuntimeEventKind.COMPLETED,
        RuntimeEventKind.EXITED,
    ]
    assert events[3].payload == {"text": "hello"}


@pytest.mark.asyncio
async def test_runtime_loopback_cancel_mid_execute_then_stop() -> None:
    session = RuntimeLoopbackSession(FakeRuntimePeer(hold_execute=True))
    async with session:
        await session.send(RuntimeCommand(RuntimeCommandKind.START, "run-1"))
        assert (await session.recv()).kind is RuntimeEventKind.READY
        await session.send(
            RuntimeCommand(
                RuntimeCommandKind.EXECUTE,
                "run-1",
                "trial-1",
                "attempt-1",
            )
        )
        assert (await session.recv()).kind is RuntimeEventKind.STARTED
        assert (await session.recv()).kind is RuntimeEventKind.DELTA
        await session.send(
            RuntimeCommand(
                RuntimeCommandKind.CANCEL,
                "run-1",
                "trial-1",
                "attempt-1",
            )
        )
        assert (await session.recv()).kind is RuntimeEventKind.CANCELLED
        await session.send(RuntimeCommand(RuntimeCommandKind.STOP, "run-1"))
        assert (await session.recv()).kind is RuntimeEventKind.EXITED
