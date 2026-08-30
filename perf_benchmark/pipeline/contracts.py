from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Protocol

import pyarrow as pa

from perf_benchmark.core.models import Run, Session, Trial, Turn
from perf_benchmark.pipeline.context import RunContext, StageContext
from perf_benchmark.pipeline.measurement import MeasurementFact

ArrowBatchStream = AsyncIterator[pa.RecordBatch]
SessionStream = AsyncIterator[Session]


class DatasetSource(Protocol):
    def batches(self) -> ArrowBatchStream: ...
    async def close(self) -> None: ...


class ExecutorRuntime(Protocol):
    async def prepare(self, run: Run, ctx: RunContext) -> None: ...
    async def execute_turn(self, session: Session, turn: Turn, ctx: RunContext) -> list[dict]: ...
    async def close(self) -> None: ...


class MetricsCollector(Protocol):
    async def record(self, fact: MeasurementFact) -> None: ...
    async def complete_turn(self, turn: Turn) -> None: ...
    async def finalize(self, run: Run) -> None: ...
    async def close(self) -> None: ...


class ResultReader(Protocol):
    def count(self, scope: str, run_id: str) -> int: ...


class ResultSink(Protocol):
    async def write_turn(self, turn: Turn) -> None: ...
    async def write_session(self, session: Session) -> None: ...
    async def write_trial(self, trial: Trial) -> None: ...
    async def write_metrics(self, run: Run) -> None: ...
    async def finalize(self, run: Run) -> ResultReader: ...
    async def close(self) -> None: ...


class LoaderPlugin(Protocol):
    async def open(self, run: Run, ctx: StageContext) -> DatasetSource: ...


class NormalizationPlugin(Protocol):
    def transform(self, source: ArrowBatchStream, run: Run, ctx: StageContext) -> ArrowBatchStream: ...


class SelectorPlugin(Protocol):
    def select(self, source: ArrowBatchStream, run: Run, ctx: StageContext) -> ArrowBatchStream: ...


class ExecutorPlugin(Protocol):
    async def bind(self, run: Run, ctx: StageContext) -> ExecutorRuntime: ...


class SchedulerPlugin(Protocol):
    async def schedule(
        self, run: Run, sessions: SessionStream, runtime: ExecutorRuntime,
        metrics: MetricsCollector, sink: ResultSink, ctx: StageContext,
    ) -> None: ...


class MetricsPlugin(Protocol):
    async def bind(self, run: Run, ctx: StageContext) -> MetricsCollector: ...


class SaverPlugin(Protocol):
    async def open(self, run: Run, ctx: StageContext) -> ResultSink: ...


class ExporterPlugin(Protocol):
    async def export(self, run: Run, results: ResultReader, ctx: StageContext) -> None: ...


__all__ = [
    "ArrowBatchStream", "DatasetSource", "ExecutorRuntime", "MetricsCollector",
    "ResultReader", "ResultSink", "SessionStream",
]
