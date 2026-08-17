"""Independent Run worker supervision, separate from Run execution semantics."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from enum import StrEnum
from os import PathLike
from typing import Mapping, Sequence


class WorkerStatus(StrEnum):
    STARTING = "starting"
    RUNNING = "running"
    EXITED = "exited"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class WorkerHandle:
    run_id: str
    process: asyncio.subprocess.Process
    status: WorkerStatus

    @property
    def pid(self) -> int:
        return self.process.pid


class RunWorkerSupervisor:
    """Own worker process lifecycle without resolving or mutating a Run graph."""

    def __init__(self) -> None:
        self._workers: dict[str, WorkerHandle] = {}

    def handles(self) -> tuple[WorkerHandle, ...]:
        return tuple(self._workers.values())

    async def start(
        self,
        run_id: str,
        command: Sequence[str | PathLike[str]],
        *,
        cwd: str | PathLike[str] | None = None,
        env: Mapping[str, str] | None = None,
    ) -> WorkerHandle:
        if not run_id:
            raise ValueError("worker run_id must not be empty")
        if not command:
            raise ValueError("worker command must not be empty")
        if run_id in self._workers:
            raise ValueError(f"worker already exists for Run {run_id!r}")
        process = await asyncio.create_subprocess_exec(
            *(str(item) for item in command), cwd=cwd, env=dict(env) if env is not None else None
        )
        handle = WorkerHandle(run_id, process, WorkerStatus.RUNNING)
        self._workers[run_id] = handle
        return handle

    async def wait(self, run_id: str) -> int:
        handle = self._require(run_id)
        returncode = await handle.process.wait()
        self._workers[run_id] = WorkerHandle(run_id, handle.process, WorkerStatus.EXITED)
        return returncode

    async def cancel(self, run_id: str, *, grace_s: float = 5.0) -> int:
        if grace_s < 0:
            raise ValueError("worker cancellation grace must not be negative")
        handle = self._require(run_id)
        if handle.process.returncode is None:
            handle.process.terminate()
            try:
                returncode = await asyncio.wait_for(handle.process.wait(), grace_s)
            except asyncio.TimeoutError:
                handle.process.kill()
                returncode = await handle.process.wait()
        else:
            returncode = handle.process.returncode
        self._workers[run_id] = WorkerHandle(run_id, handle.process, WorkerStatus.CANCELLED)
        return returncode

    def remove(self, run_id: str) -> None:
        self._workers.pop(run_id, None)

    def _require(self, run_id: str) -> WorkerHandle:
        try:
            return self._workers[run_id]
        except KeyError as error:
            raise KeyError(f"unknown Run worker {run_id!r}") from error

