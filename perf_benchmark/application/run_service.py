"""Presentation-independent Run service boundaries."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from perf_benchmark.application import ApplicationResult, run_benchmark
from perf_benchmark.application.resource_scheduler import ResourceRequest
from perf_benchmark.config import EffectiveConfig


@dataclass(frozen=True, slots=True)
class HeadlessRunRequest:
    config: EffectiveConfig
    resources: ResourceRequest = ResourceRequest()


class HeadlessRunService:
    """One-shot Run entrypoint shared by headless and future Web workers."""

    def __init__(
        self,
        runner: Callable[[EffectiveConfig], Awaitable[ApplicationResult]] = run_benchmark,
    ) -> None:
        self._runner = runner

    async def execute(self, request: HeadlessRunRequest) -> ApplicationResult:
        return await self._runner(request.config)
