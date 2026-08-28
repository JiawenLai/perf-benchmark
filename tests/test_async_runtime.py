import asyncio
import threading

import pytest

from perf_benchmark.application.run.async_runtime import run_blocking


@pytest.mark.asyncio
async def test_run_blocking_waits_for_work_before_propagating_cancellation() -> None:
    started = threading.Event()
    release = threading.Event()

    def blocking_work() -> None:
        started.set()
        assert release.wait(timeout=2)

    task = asyncio.create_task(run_blocking(blocking_work))
    assert await asyncio.to_thread(started.wait, 2)

    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    release.set()

    with pytest.raises(asyncio.CancelledError):
        await task
