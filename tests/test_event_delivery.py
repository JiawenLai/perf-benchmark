from __future__ import annotations

import logging

import pytest

from perf_benchmark.core.events import RequestScheduled, SessionCompleted, SessionStarted
from perf_benchmark.engine.support.events import BestEffortSubscriber, EventPublisher
from perf_benchmark.results.reducer import OnlineMetricsReducer


@pytest.mark.asyncio
async def test_critical_sinks_run_in_order_and_propagate_failure() -> None:
    calls = []

    async def first(_event):
        calls.append("first")

    def failed(_event):
        calls.append("failed")
        raise RuntimeError("critical failure")

    publisher = EventPublisher(first, critical_sinks=(failed,))

    with pytest.raises(RuntimeError, match="critical failure"):
        await publisher.publish("run", "trial", RequestScheduled("id", "source"))
    assert calls == ["first", "failed"]


@pytest.mark.asyncio
async def test_best_effort_failures_are_bounded_by_subscriber_name() -> None:
    delivered = []

    def failed(_event):
        raise ValueError("progress unavailable")

    publisher = EventPublisher(
        lambda event: delivered.append(event),
        best_effort=(BestEffortSubscriber("progress", "1", failed),),
    )
    for index in range(3):
        await publisher.publish("run", "trial", RequestScheduled(str(index), f"source-{index}"))

    assert len(delivered) == 3
    assert publisher.subscriber_failures["progress"].count == 3
    assert publisher.subscriber_failures["progress"].error_type == "ValueError"
    assert len(publisher.subscriber_failures) == 1


@pytest.mark.asyncio
async def test_best_effort_offer_must_be_synchronous() -> None:
    async def invalid(_event):
        pass

    publisher = EventPublisher(
        lambda _event: None,
        best_effort=(BestEffortSubscriber("async-progress", "1", invalid),),
    )

    await publisher.publish("run", "trial", RequestScheduled("id", "source"))

    failure = publisher.subscriber_failures["async-progress"]
    assert failure.error_type == "TypeError"
    assert failure.message == "TypeError (details redacted)"


def test_best_effort_subscriber_names_must_be_unique() -> None:
    subscriber = BestEffortSubscriber("progress", "1", lambda _event: None)

    with pytest.raises(ValueError, match="unique"):
        EventPublisher(lambda _event: None, best_effort=(subscriber, subscriber))


@pytest.mark.asyncio
async def test_debug_event_log_contains_safe_correlation_fields(caplog) -> None:
    caplog.set_level(logging.DEBUG, logger="perf_benchmark.engine.support.events")
    publisher = EventPublisher(lambda _event: None)

    await publisher.publish("run", "trial", RequestScheduled("request-1", "private-source"))

    message = caplog.messages[-1]
    assert "event=RequestScheduled" in message
    assert "run=run trial=trial request=request-1" in message
    assert "private-source" not in message


@pytest.mark.asyncio
async def test_metrics_reducer_failure_prevents_later_persistence_delivery() -> None:
    persisted = []
    publisher = EventPublisher(OnlineMetricsReducer().feed, critical_sinks=(persisted.append,))

    with pytest.raises(RuntimeError, match="terminal event has no start"):
        await publisher.publish("run", "trial", SessionCompleted("missing", 0))
    assert persisted == []

    await publisher.publish("run", "trial", SessionStarted("session", "source"))
    with pytest.raises(RuntimeError, match="session already started"):
        await publisher.publish("run", "trial", SessionStarted("session", "source"))
    assert len(persisted) == 1
