from __future__ import annotations

import sys

import pytest

from perf_benchmark.application.run.worker import (
    RunWorkerSupervisor,
    WorkerStatus,
)


@pytest.mark.asyncio
async def test_worker_supervisor_isolates_run_process_lifecycle() -> None:
    supervisor = RunWorkerSupervisor()
    handle = await supervisor.start(
        "run-1", [sys.executable, "-c", "import time; time.sleep(30)"]
    )
    assert handle.status is WorkerStatus.RUNNING
    assert handle.pid > 0
    assert len(supervisor.handles()) == 1

    returncode = await supervisor.cancel("run-1", grace_s=0.1)

    assert returncode is not None
    assert supervisor.handles()[0].status is WorkerStatus.CANCELLED
    supervisor.remove("run-1")
    assert supervisor.handles() == ()


@pytest.mark.asyncio
async def test_worker_supervisor_records_natural_exit() -> None:
    supervisor = RunWorkerSupervisor()
    await supervisor.start("run-2", [sys.executable, "-c", "raise SystemExit(7)"])

    assert await supervisor.wait("run-2") == 7
    assert supervisor.handles()[0].status is WorkerStatus.EXITED


@pytest.mark.asyncio
async def test_worker_descriptor_survives_host_restart_and_reattaches_observation(tmp_path) -> None:
    first = RunWorkerSupervisor(descriptor_dir=tmp_path)
    await first.start(
        "run-3", [sys.executable, "-c", "import time; time.sleep(30)"],
    )
    descriptor = first.descriptor("run-3")
    assert descriptor == first.load_descriptors()[0]

    restarted = RunWorkerSupervisor(descriptor_dir=tmp_path)
    attached = restarted.attach(descriptor)

    assert attached.attached is True
    assert attached.status is WorkerStatus.RUNNING
    with pytest.raises(RuntimeError, match="local process handle"):
        await restarted.cancel("run-3")
    await first.cancel("run-3")
