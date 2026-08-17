from __future__ import annotations

import asyncio

import pytest

from perf_benchmark.application.run_control import RunControlService, RunControlState
from perf_benchmark.application.run_service import HeadlessRunRequest, HeadlessRunService


@pytest.mark.asyncio
async def test_run_control_creates_queries_and_completes_runs() -> None:
    async def runner(config):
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
    async def runner(_config):
        await asyncio.sleep(30)

    service = RunControlService(HeadlessRunService(runner))
    await service.create("run-1", HeadlessRunRequest("config"))

    cancelled = await service.cancel("run-1")

    assert cancelled.state is RunControlState.CANCELLED

