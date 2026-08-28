from __future__ import annotations

import asyncio

import pytest

from perf_benchmark.application.run.run_events import RunEventHub


@pytest.mark.asyncio
async def test_run_event_hub_replays_and_publishes_ordered_events() -> None:
    hub = RunEventHub()
    first = hub.publish("run-1", "started")
    second = hub.publish("run-1", "progress", {"completed": 1})
    stream = hub.subscribe(after_event_id=first.event_id, run_id="run-1")

    received = await stream.__anext__()
    assert received == second
    await stream.aclose()


@pytest.mark.asyncio
async def test_run_event_hub_drops_slow_subscriber_instead_of_growing_unbounded() -> None:
    hub = RunEventHub(queue_size=1)
    stream = hub.subscribe(run_id="run-1")
    task = asyncio.create_task(stream.__anext__())
    await asyncio.sleep(0)
    hub.publish("run-1", "one")
    hub.publish("run-1", "two")

    assert (await task).kind == "one"
    await stream.aclose()

