from __future__ import annotations

import asyncio
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from perf_benchmark.application.run.resource_scheduler import ResourceRequest, ResourceScheduler
from perf_benchmark.core.errors import BenchmarkError, ConfigurationError, ProtocolError
from perf_benchmark.application.run.worker import WorkerCrashedError

_CONFIGURATION_FAILURE = "configuration_failure"
_TARGET_FAILURE = "target_failure"
_TOOL_CRASH = "tool_crash"
_CONFIGURATION_STAGES = frozenset(("configuration", "preparation"))
_TARGET_STAGES = frozenset(("protocol", "target"))


class RunControlState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TOOL_CRASHED = "tool_crashed"
    TARGET_FAILED = "target_failed"
    CONFIGURATION_FAILED = "configuration_failed"


@dataclass(frozen=True, slots=True)
class RunControlRecord:
    run_id: str
    state: RunControlState
    result: Any = None
    error: str | None = None
    failure_kind: str | None = None


class RunControlService:
    def __init__(
        self,
        run_service: Any,
        scheduler: ResourceScheduler | None = None,
    ) -> None:
        self._run_service = run_service
        self._scheduler = scheduler or ResourceScheduler()
        self._records, self._tasks = {}, {}

    def list(self) -> tuple[RunControlRecord, ...]:
        return tuple(self._records.values())

    def get(self, run_id: str) -> RunControlRecord:
        try:
            return self._records[run_id]
        except KeyError as error:
            raise KeyError(f"unknown Run {run_id!r}") from error

    async def create(
        self,
        run_id: str,
        request: Any,
        *,
        resources: ResourceRequest | None = None,
    ) -> RunControlRecord:
        if run_id in self._records:
            raise ValueError(f"Run {run_id!r} already exists")
        self._records[run_id] = RunControlRecord(run_id, RunControlState.QUEUED)
        task = asyncio.create_task(
            self._execute(run_id, request, resources or getattr(request, "resources", ResourceRequest()))
        )
        self._tasks[run_id] = task
        await asyncio.sleep(0)
        return self.get(run_id)

    def restore(
        self,
        run_id: str,
        state: RunControlState,
        *,
        result: Any = None,
        error: str | None = None,
        failure_kind: str | None = None,
    ) -> RunControlRecord:
        if run_id in self._records:
            raise ValueError(f"Run {run_id!r} already exists")
        record = RunControlRecord(run_id, state, result, error, failure_kind)
        self._records[run_id] = record
        return record

    async def cancel(self, run_id: str) -> RunControlRecord:
        record = self.get(run_id)
        task = self._tasks.get(run_id)
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            self._records[run_id] = RunControlRecord(run_id, RunControlState.CANCELLED)
        elif record.state in {RunControlState.QUEUED, RunControlState.RUNNING}:
            self._records[run_id] = RunControlRecord(run_id, RunControlState.CANCELLED)
        return self.get(run_id)

    async def wait(self, run_id: str) -> RunControlRecord:
        task = self._tasks.get(run_id)
        if task is not None:
            await asyncio.gather(task, return_exceptions=True)
        return self.get(run_id)

    async def _execute(
        self, run_id: str, request: Any, resources: ResourceRequest
    ) -> None:
        try:
            lease = await self._scheduler.acquire(run_id, resources)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            state, message, kind = failure_record(error)
            self._records[run_id] = RunControlRecord(
                run_id, state, error=message, failure_kind=kind
            )
            return
        self._records[run_id] = RunControlRecord(run_id, RunControlState.RUNNING)
        try:
            result = await self._run_service.execute(request)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            state, message, kind = failure_record(error)
            self._records[run_id] = RunControlRecord(
                run_id,
                state,
                error=message,
                failure_kind=kind,
            )
        else:
            self._records[run_id] = RunControlRecord(
                run_id, RunControlState.COMPLETED, result=result
            )
        finally:
            lease.release()


def failure_record(error: BaseException) -> tuple[RunControlState, str, str]:
    if isinstance(error, WorkerCrashedError):
        return RunControlState.TOOL_CRASHED, str(error), "tool_crash"
    if isinstance(error, ConfigurationError) or (
        isinstance(error, BenchmarkError) and error.stage in _CONFIGURATION_STAGES
    ):
        return RunControlState.CONFIGURATION_FAILED, str(error), _CONFIGURATION_FAILURE
    if isinstance(error, ProtocolError) or (
        isinstance(error, BenchmarkError) and error.stage in _TARGET_STAGES
    ):
        return RunControlState.TARGET_FAILED, str(error), _TARGET_FAILURE
    return RunControlState.FAILED, str(error), _TOOL_CRASH
