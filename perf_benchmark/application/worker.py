"""Independent Run worker supervision, separate from Run execution semantics."""

from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass
from enum import StrEnum
from os import PathLike
from pathlib import Path
from typing import Mapping, Sequence

_TOOL_CRASH = "tool_crash"


class WorkerStatus(StrEnum):
    STARTING = "starting"
    RUNNING = "running"
    EXITED = "exited"
    CANCELLED = "cancelled"
    CRASHED = "crashed"


class WorkerCrashedError(RuntimeError):
    """The Run worker exited unexpectedly and its active Trial is incomplete."""

    def __init__(self, returncode: int) -> None:
        self.returncode = returncode
        super().__init__(f"Run worker crashed with exit code {returncode}")


@dataclass(frozen=True, slots=True)
class WorkerHandle:
    run_id: str
    process: asyncio.subprocess.Process | None
    status: WorkerStatus
    command: tuple[str, ...] = ()
    attached: bool = False

    @property
    def failure_kind(self) -> str | None:
        """Classify a completed worker without changing lifecycle state semantics."""
        if self.status is WorkerStatus.EXITED and self.process is not None:
            return None if self.process.returncode == 0 else _TOOL_CRASH
        return None

    @property
    def pid(self) -> int:
        if self.process is None:
            raise RuntimeError("attached worker has no local process handle")
        return self.process.pid


@dataclass(frozen=True, slots=True)
class WorkerDescriptor:
    run_id: str
    pid: int
    command: tuple[str, ...]
    status: WorkerStatus

    def as_dict(self) -> dict[str, object]:
        return {
            "run_id": self.run_id,
            "pid": self.pid,
            "command": list(self.command),
            "status": self.status.value,
        }


class RunWorkerSupervisor:
    """Own worker process lifecycle without resolving or mutating a Run graph."""

    def __init__(self, *, descriptor_dir: str | PathLike[str] | None = None) -> None:
        self._workers: dict[str, WorkerHandle] = {}
        self._descriptor_dir = None if descriptor_dir is None else Path(descriptor_dir)
        if self._descriptor_dir is not None:
            self._descriptor_dir.mkdir(parents=True, exist_ok=True)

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
        handle = WorkerHandle(
            run_id, process, WorkerStatus.RUNNING, tuple(str(item) for item in command)
        )
        self._workers[run_id] = handle
        self._persist(handle)
        return handle

    async def wait(self, run_id: str) -> int:
        handle = self._require(run_id)
        returncode = await handle.process.wait()
        self._workers[run_id] = WorkerHandle(
            run_id, handle.process, WorkerStatus.EXITED, handle.command, handle.attached
        )
        self._persist(self._workers[run_id])
        return returncode

    async def cancel(self, run_id: str, *, grace_s: float = 5.0) -> int:
        if grace_s < 0:
            raise ValueError("worker cancellation grace must not be negative")
        handle = self._require(run_id)
        if handle.process is None:
            raise RuntimeError("cannot control an attached worker without its local process handle")
        if handle.process.returncode is None:
            handle.process.terminate()
            try:
                returncode = await asyncio.wait_for(handle.process.wait(), grace_s)
            except asyncio.TimeoutError:
                handle.process.kill()
                returncode = await handle.process.wait()
        else:
            returncode = handle.process.returncode
        self._workers[run_id] = WorkerHandle(
            run_id, handle.process, WorkerStatus.CANCELLED, handle.command, handle.attached
        )
        self._persist(self._workers[run_id])
        return returncode

    def descriptor(self, run_id: str) -> WorkerDescriptor:
        handle = self._require(run_id)
        return WorkerDescriptor(run_id, handle.pid, handle.command, handle.status)

    def attach(self, descriptor: WorkerDescriptor) -> WorkerHandle:
        if descriptor.run_id in self._workers:
            raise ValueError(f"worker already exists for Run {descriptor.run_id!r}")
        try:
            os.kill(descriptor.pid, 0)
        except OSError as error:
            raise RuntimeError(f"worker process {descriptor.pid} is no longer alive") from error
        handle = WorkerHandle(
            descriptor.run_id,
            None,
            WorkerStatus.RUNNING,
            descriptor.command,
            attached=True,
        )
        self._workers[descriptor.run_id] = handle
        return handle

    def load_descriptors(self) -> tuple[WorkerDescriptor, ...]:
        if self._descriptor_dir is None:
            return ()
        descriptors = []
        for path in sorted(self._descriptor_dir.glob("*.json")):
            value = json.loads(path.read_text())
            descriptors.append(
                WorkerDescriptor(
                    str(value["run_id"]),
                    int(value["pid"]),
                    tuple(str(item) for item in value["command"]),
                    WorkerStatus(str(value["status"])),
                )
            )
        return tuple(descriptors)

    def remove(self, run_id: str) -> None:
        self._workers.pop(run_id, None)

    def _require(self, run_id: str) -> WorkerHandle:
        try:
            return self._workers[run_id]
        except KeyError as error:
            raise KeyError(f"unknown Run worker {run_id!r}") from error

    def _persist(self, handle: WorkerHandle) -> None:
        if self._descriptor_dir is None or handle.process is None:
            return
        descriptor = self.descriptor(handle.run_id)
        path = self._descriptor_dir / f"{handle.run_id}.json"
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(descriptor.as_dict(), sort_keys=True))
        temporary.replace(path)
