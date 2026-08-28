from __future__ import annotations

import asyncio

import pytest

from perf_benchmark.application.run.run_control import RunControlService, RunControlState
from perf_benchmark.application.run.resource_scheduler import (
    ResourceCapacity,
    ResourceRequest,
    ResourceScheduler,
)
from perf_benchmark.application.run.run_service import HeadlessRunRequest, HeadlessRunService


@pytest.mark.asyncio
async def test_run_control_creates_queries_and_completes_runs() -> None:
    async def runner(config, run_id=None):
        await asyncio.sleep(0)
        return {"config": config}

    service = RunControlService(HeadlessRunService(runner))
    queued = await service.create("run-1", HeadlessRunRequest("config"))
    completed = await service.wait("run-1")

    assert queued.state is RunControlState.RUNNING
    assert completed.state is RunControlState.COMPLETED
    assert completed.result == {"config": "config"}
    assert service.list() == (completed,)


@pytest.mark.asyncio
async def test_run_control_cancels_a_running_run() -> None:
    async def runner(_config, run_id=None):
        await asyncio.sleep(30)

    service = RunControlService(HeadlessRunService(runner))
    await service.create("run-1", HeadlessRunRequest("config"))

    cancelled = await service.cancel("run-1")

    assert cancelled.state is RunControlState.CANCELLED


@pytest.mark.asyncio
async def test_scheduler_queues_runs_and_releases_all_resources() -> None:
    scheduler = ResourceScheduler(
        ResourceCapacity(cpu=1, gpu_ids=frozenset({0}), ports=frozenset({9000}), workers=1)
    )
    first = await scheduler.acquire(
        "run-1", ResourceRequest(gpu_ids=frozenset({0}), ports=frozenset({9000}))
    )
    waiting = asyncio.create_task(
        scheduler.acquire(
            "run-2", ResourceRequest(gpu_ids=frozenset({0}), ports=frozenset({9000}))
        )
    )
    await asyncio.sleep(0)
    assert not waiting.done()
    first.release()
    second = await asyncio.wait_for(waiting, timeout=1)
    assert scheduler.active_run_ids == ("run-2",)
    second.release()
    await asyncio.sleep(0)
    assert scheduler.active_run_ids == ()


@pytest.mark.asyncio
async def test_run_control_queued_cancel_does_not_consume_resources() -> None:
    async def runner(_config, run_id=None):
        await asyncio.sleep(30)

    scheduler = ResourceScheduler(ResourceCapacity(cpu=1, workers=1))
    service = RunControlService(HeadlessRunService(runner), scheduler)
    await service.create("run-1", HeadlessRunRequest("config"))
    await service.create("run-2", HeadlessRunRequest("config"))
    await asyncio.sleep(0)
    assert service.get("run-2").state is RunControlState.QUEUED
    assert (await service.cancel("run-2")).state is RunControlState.CANCELLED
    await service.cancel("run-1")
    assert scheduler.active_run_ids == ()


@pytest.mark.asyncio
async def test_run_control_releases_resources_after_failure() -> None:
    async def runner(_config, run_id=None):
        raise RuntimeError("boom")

    scheduler = ResourceScheduler(ResourceCapacity(cpu=1, workers=1))
    service = RunControlService(HeadlessRunService(runner), scheduler)
    await service.create("run-1", HeadlessRunRequest("config"))
    result = await service.wait("run-1")
    assert result.state is RunControlState.FAILED
    assert scheduler.active_run_ids == ()
