from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from perf_benchmark.core.models import Run, Session, Turn
from perf_benchmark.pipeline.context import RunContext, StageContext


class ExecutorRuntime(Protocol):
    async def prepare(self, run: Run, ctx: RunContext) -> None: ...
    async def execute_turn(self, session: Session, turn: Turn, ctx: RunContext) -> dict: ...
    async def close(self) -> None: ...


ExecutorFactory = Callable[[], ExecutorRuntime]


class LoaderPlugin(Protocol):
    async def load(self, run: Run, ctx: StageContext) -> Run: ...


class NormalizationPlugin(Protocol):
    async def normalize(self, run: Run, ctx: StageContext) -> Run: ...


class SelectorPlugin(Protocol):
    async def select(self, run: Run, ctx: StageContext) -> Run: ...


class ExecutorPlugin(Protocol):
    async def bind(self, run: Run, ctx: StageContext) -> ExecutorFactory: ...


class SchedulerPlugin(Protocol):
    async def schedule(self, run: Run, ctx: StageContext) -> Run: ...


class MetricsPlugin(Protocol):
    async def calculate(self, run: Run, ctx: StageContext) -> Run: ...


class SaverPlugin(Protocol):
    async def save(self, run: Run, ctx: StageContext) -> Run: ...


class ExporterPlugin(Protocol):
    async def export(self, run: Run, ctx: StageContext) -> Run: ...
