"""Bounded, FIFO resource scheduling for independent Runs."""

from __future__ import annotations

import asyncio
import os
from collections import deque
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class ResourceRequest:
    """Resources reserved for one Run for its complete execution lifetime."""

    cpu: int = 1
    gpu_ids: frozenset[int] = frozenset()
    ports: frozenset[int] = frozenset()
    target_concurrency: int = 1
    workers: int = 1

    def __post_init__(self) -> None:
        if self.cpu < 1 or self.target_concurrency < 1 or self.workers < 1:
            raise ValueError("cpu, target_concurrency, and workers must be positive")
        if any(gpu < 0 for gpu in self.gpu_ids):
            raise ValueError("gpu_ids must be non-negative")
        if any(port < 1 or port > 65535 for port in self.ports):
            raise ValueError("ports must be in the range 1..65535")


@dataclass(frozen=True, slots=True)
class ResourceCapacity:
    cpu: int = field(default_factory=lambda: os.cpu_count() or 1)
    gpu_ids: frozenset[int] = frozenset()
    ports: frozenset[int] = frozenset()
    target_concurrency: int = 2**31 - 1
    workers: int = field(default_factory=lambda: os.cpu_count() or 1)

    def __post_init__(self) -> None:
        if self.cpu < 1 or self.target_concurrency < 1 or self.workers < 1:
            raise ValueError("capacity values must be positive")
        if any(gpu < 0 for gpu in self.gpu_ids):
            raise ValueError("gpu_ids must be non-negative")
        if any(port < 1 or port > 65535 for port in self.ports):
            raise ValueError("ports must be in the range 1..65535")


@dataclass(slots=True)
class ResourceLease:
    run_id: str
    request: ResourceRequest
    _scheduler: "ResourceScheduler"
    _released: bool = False

    def release(self) -> None:
        if not self._released:
            self._released = True
            self._scheduler._release(self)


class ResourceScheduler:
    """FIFO scheduler with exclusive GPU/port allocation and bounded counters."""

    def __init__(self, capacity: ResourceCapacity | None = None) -> None:
        self.capacity = capacity or ResourceCapacity()
        self._condition = asyncio.Condition()
        self._waiters: deque[tuple[str, ResourceRequest, asyncio.Future[ResourceLease]]] = deque()
        self._active: dict[str, ResourceLease] = {}
        self._used_cpu = 0
        self._used_target_concurrency = 0
        self._used_workers = 0
        self._used_gpu_ids: set[int] = set()
        self._used_ports: set[int] = set()

    @property
    def active_run_ids(self) -> tuple[str, ...]:
        return tuple(self._active)

    async def acquire(self, run_id: str, request: ResourceRequest) -> ResourceLease:
        if not run_id:
            raise ValueError("run_id must not be empty")
        self._validate_fits_capacity(request)
        loop = asyncio.get_running_loop()
        future: asyncio.Future[ResourceLease] = loop.create_future()
        async with self._condition:
            if run_id in self._active or any(item[0] == run_id for item in self._waiters):
                raise ValueError(f"resources already requested for Run {run_id!r}")
            self._waiters.append((run_id, request, future))
            self._wake_waiters_locked()
        try:
            return await future
        except asyncio.CancelledError:
            async with self._condition:
                self._waiters = deque(item for item in self._waiters if item[2] is not future)
                self._wake_waiters_locked()
            raise

    def _validate_fits_capacity(self, request: ResourceRequest) -> None:
        capacity = self.capacity
        if (
            request.cpu > capacity.cpu
            or request.target_concurrency > capacity.target_concurrency
            or request.workers > capacity.workers
            or not request.gpu_ids.issubset(capacity.gpu_ids)
            or not request.ports.issubset(capacity.ports)
        ):
            raise ValueError("Run resource request exceeds scheduler capacity")

    def _available(self, request: ResourceRequest) -> bool:
        capacity = self.capacity
        return (
            self._used_cpu + request.cpu <= capacity.cpu
            and self._used_target_concurrency + request.target_concurrency
            <= capacity.target_concurrency
            and self._used_workers + request.workers <= capacity.workers
            and not self._used_gpu_ids.intersection(request.gpu_ids)
            and not self._used_ports.intersection(request.ports)
        )

    def _wake_waiters_locked(self) -> None:
        while self._waiters and self._available(self._waiters[0][1]):
            run_id, request, future = self._waiters.popleft()
            lease = ResourceLease(run_id, request, self)
            self._active[run_id] = lease
            self._used_cpu += request.cpu
            self._used_target_concurrency += request.target_concurrency
            self._used_workers += request.workers
            self._used_gpu_ids.update(request.gpu_ids)
            self._used_ports.update(request.ports)
            if not future.done():
                future.set_result(lease)

    def _release(self, lease: ResourceLease) -> None:
        active = self._active.pop(lease.run_id, None)
        if active is not lease:
            raise RuntimeError(f"unknown resource lease for Run {lease.run_id!r}")
        request = lease.request
        self._used_cpu -= request.cpu
        self._used_target_concurrency -= request.target_concurrency
        self._used_workers -= request.workers
        self._used_gpu_ids.difference_update(request.gpu_ids)
        self._used_ports.difference_update(request.ports)
        async def wake() -> None:
            async with self._condition:
                self._wake_waiters_locked()
                self._condition.notify_all()
        asyncio.create_task(wake())

