from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Protocol

import pyarrow as pa

from perf_benchmark.core.models import Run, Session, Trial
from perf_benchmark.pipeline.context import StageContext, TrialContext
from perf_benchmark.pipeline.contracts.results import MetricsBackend, ResultReader, ResultSink

ArrowBatchStream = AsyncIterator[pa.RecordBatch]
SessionStream = AsyncIterator[Session]


class DatasetSource(Protocol):
    @property
    def schema(self) -> pa.Schema: ...
    def batches(self) -> ArrowBatchStream: ...
    async def close(self) -> None: ...


class ExecutorRuntime(Protocol):
    async def prepare(self, run: Run, ctx: TrialContext) -> None: ...
    async def prepare_attempt(self, session, turn, history, ctx, attempt) -> Any: ...
    async def execute_attempt(self, session, turn, prepared, ctx, attempt, signal): ...
    async def release(self, prepared) -> None: ...
    async def close_session(self, session: Session) -> None: ...
    async def close(self) -> None: ...


class LoaderPlugin(ABC):
    @abstractmethod
    async def open(self, run: Run, ctx: StageContext) -> DatasetSource: ...


class NormalizationPlugin(ABC):
    @abstractmethod
    def transform(
        self,
        source: DatasetSource,
        run: Run,
        ctx: StageContext,
    ) -> ArrowBatchStream: ...


class SelectorPlugin(ABC):
    @abstractmethod
    def select(
        self,
        source: ArrowBatchStream,
        run: Run,
        ctx: StageContext,
    ) -> ArrowBatchStream: ...


class ExecutorPlugin(ABC):
    @abstractmethod
    async def create_runtime(self, trial: Trial, ctx: StageContext) -> ExecutorRuntime: ...


class SessionRunner(Protocol):
    async def run(self, session: Session) -> None: ...
    async def cancel(self, session: Session, reason: str) -> None: ...


@dataclass(frozen=True, slots=True)
class TrialSpec:
    name: str
    parameters: Mapping[str, Any]
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))


@dataclass(slots=True)
class TrialExecution:
    trial: Trial
    sessions: SessionStream
    runner: SessionRunner


class TrialController(Protocol):
    def open(
        self,
        spec: TrialSpec,
        policy=None,
    ) -> AbstractAsyncContextManager[TrialExecution]: ...


class SchedulerPlugin(ABC):
    @abstractmethod
    async def schedule(
        self,
        trials: TrialController,
        ctx: StageContext,
    ) -> None: ...


class MetricsPlugin(ABC):
    @abstractmethod
    def create_backend(self, settings: Mapping[str, Any]) -> MetricsBackend: ...


class SaverPlugin(ABC):
    @abstractmethod
    async def open(self, run: Run, ctx: StageContext) -> ResultSink: ...


class ExporterPlugin(ABC):
    @abstractmethod
    async def export(self, run_id: str, results: ResultReader, ctx: StageContext) -> None: ...
