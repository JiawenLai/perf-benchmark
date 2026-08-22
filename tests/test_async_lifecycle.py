from __future__ import annotations

import asyncio

import pytest

from perf_benchmark.async_lifecycle import AsyncLifecycleGate


@pytest.mark.asyncio
async def test_close_cancellation_reopens_gate_after_active_tasks_exit() -> None:
    gate = AsyncLifecycleGate()
    entered = asyncio.Event()
    release = asyncio.Event()

    async def active() -> None:
        async with gate.admitted():
            entered.set()
            await release.wait()

    task = asyncio.create_task(active())
    await entered.wait()

    closing = asyncio.create_task(gate.begin_close())
    await asyncio.sleep(0)
    closing.cancel()
    with pytest.raises(asyncio.CancelledError):
        await closing

    release.set()
    await task

    async def reenter() -> str:
        async with gate.admitted():
            return "entered"

    assert await asyncio.wait_for(reenter(), timeout=0.1) == "entered"
