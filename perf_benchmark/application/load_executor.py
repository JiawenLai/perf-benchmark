"""Async boundary for request traffic and durable Run completion."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Awaitable, Callable

from perf_benchmark.application.preparation_execution import PreparationSuccessRef
from perf_benchmark.application.workload_preparer import ExecutionPlan
from perf_benchmark.config import RemoteSyncConfig


@dataclass(frozen=True, slots=True)
class LoadExecutionIntent:
    plan: ExecutionPlan
    preparation_execution: PreparationSuccessRef
    target_api_key: str = ""
    mysql_runtime: RemoteSyncConfig | None = None


class LoadExecutor:
    def __init__(self, execute_prepared: Callable[..., Awaitable[object]]) -> None:
        self._execute_prepared = execute_prepared

    async def execute(self, intent: LoadExecutionIntent):
        plan = intent.plan
        return await self._execute_prepared(
            plan.config,
            plan.run_id,
            plan.prepared,
            plan.component_graph,
            plan.trial_run,
            plan.diagnostics_probe,
            preparation_execution=intent.preparation_execution,
            target_api_key=intent.target_api_key,
            mysql_runtime=intent.mysql_runtime,
        )


__all__ = ["LoadExecutionIntent", "LoadExecutor"]
