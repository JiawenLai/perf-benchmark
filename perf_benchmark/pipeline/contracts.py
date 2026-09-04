from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Awaitable, Callable, Collection, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Protocol, TypedDict

import pyarrow as pa

from perf_benchmark.core.models import (
    Metadata,
    MetricWindowMeasurement,
    MetricValue,
    Run,
    Session,
    Trial,
    TurnMeasurements,
    RequestMeasurements,
)
from perf_benchmark.pipeline.context import MeasurementRecorder, StageContext, TrialContext

from perf_benchmark.pipeline.measurement import MeasurementFact

ArrowBatchStream = AsyncIterator[pa.RecordBatch]
SessionStream = AsyncIterator[Session]


class RunSummary(TypedDict):
    run_id: str
    name: str
    status: str
    error: str | None
    trial_count: int
    session_count: int
    turn_count: int
    metric_count: int


class TrialRecord(TypedDict):
    trial_id: str
    name: str
    ordinal: int
    status: str
    error: str | None
    parameters: dict[str, Any]
    metadata: dict[str, Any]
    session_count: int
    turn_count: int


class MetricWindowRecord(TypedDict):
    window: str
    start_ns: int | None
    end_ns: int | None
    duration_s: float | None
    availability: str
    unavailable_reason: str | None


class StatisticMetadata(TypedDict):
    availability: str
    unavailable_reason: str | None
    source: str | None
    valid_sample_count: int | None
    expected_sample_count: int | None
    missing_sample_count: int | None


class MetricRecord(TypedDict):
    unit: str
    formula_version: str
    availability: str
    unavailable_reason: str | None
    source: str | None
    statistics: dict[str, float | None]
    statistic_metadata: dict[str, StatisticMetadata]


class SweepPointRecord(TypedDict):
    sweep_point_id: str
    concurrency: int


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
    async def close_session(self, session) -> None: ...
    async def close(self) -> None: ...


class MetricsCollector(MeasurementRecorder, Protocol):
    async def finalize(self, trial: Trial) -> tuple[MetricPoint, ...]: ...
    async def close(self) -> None: ...


@dataclass(frozen=True, slots=True)
class MetricPoint:
    scope: str
    scope_id: str
    window: str
    metric: str
    statistic: str
    value: float | None
    unit: str
    formula_version: str
    availability: str
    unavailable_reason: str | None
    source: str | None
    valid_sample_count: int | None = None
    expected_sample_count: int | None = None
    missing_sample_count: int | None = None


@dataclass(frozen=True, slots=True)
class ComputedTurnResult:
    id: str
    session_id: str | None
    ordinal: int
    status: str
    started_at: str | None
    finished_at: str | None
    error: str | None
    estimated_input_tokens: int | None
    reference_output_tokens: int | None
    requested_output_tokens: int | None
    usage: dict[str, int]
    measurements: TurnMeasurements
    metrics: dict[str, MetricValue]
    metadata: Metadata
    scenario_passed: bool | None = None


@dataclass(frozen=True, slots=True)
class ComputedSessionResult:
    id: str
    trial_id: str | None
    ordinal: int
    status: str
    started_at: str | None
    finished_at: str | None
    error: str | None
    metadata: Metadata
    metrics: dict[str, MetricValue]
    turn_count: int

    @classmethod
    def snapshot(cls, session: Session) -> ComputedSessionResult:
        return cls(
            session.id,
            session.trial_id,
            session.ordinal,
            session.status,
            session.started_at,
            session.finished_at,
            session.error,
            dict(session.metadata),
            dict(session.metrics),
            len(session.turns),
        )


@dataclass(frozen=True, slots=True)
class ComputedResultBatch:
    turns: tuple[ComputedTurnResult, ...] = ()
    sessions: tuple[ComputedSessionResult, ...] = ()
    attempts: tuple[ComputedAttemptResult, ...] = ()


@dataclass(frozen=True, slots=True)
class ComputedAttemptResult:
    turn_id: str
    session_id: str
    attempt: int
    status: str
    error: str | None
    error_origin: str | None
    measurements: RequestMeasurements
    usage: dict[str, int]
    metrics: dict[str, MetricValue]
    scenario_passed: bool | None
    trigger_ns: int | None
    decision_ns: int | None
    applied_ns: int | None
    plan: dict


ResultPublisher = Callable[[ComputedResultBatch], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class MetricUpdate:
    scope: str
    id: str
    metrics: dict[str, MetricValue]
    attempt: int = 0


@dataclass(frozen=True, slots=True)
class TrialMetricReport:
    points: tuple[MetricPoint, ...]
    windows: tuple[MetricWindowMeasurement, ...]
    counts: dict[str, int]
    diagnostics: Metadata


class MetricsBackend(Protocol):
    def open(self) -> None: ...
    def consume(self, facts: Sequence[MeasurementFact]) -> Sequence[MetricUpdate]: ...
    def finalize_trial(self, trial_id: str, status: str, parameters: Mapping) -> TrialMetricReport: ...
    def release_trial(self, trial_id: str) -> None: ...
    def finalize_run(self, run_id: str) -> tuple[MetricPoint, ...]: ...
    def close(self) -> None: ...


class MetricsRuntime(Protocol):
    async def open_trial(self, trial: Trial) -> MetricsCollector: ...
    async def finalize(self, run: Run) -> tuple[MetricPoint, ...]: ...
    async def close(self) -> None: ...


class ResultReader(Protocol):
    @property
    def location(self) -> str: ...

    def summary(self, run_id: str) -> RunSummary: ...

    def trials(self, run_id: str) -> tuple[TrialRecord, ...]: ...

    def run_ids(self) -> tuple[str, ...]: ...

    def turn_records(self, run_id: str) -> tuple[dict[str, Any], ...]: ...

    def attempt_records(self, run_id: str) -> tuple[dict[str, Any], ...]: ...

    def metric_windows(
        self,
        run_id: str,
        *,
        scope: str,
        scope_id: str,
    ) -> tuple[MetricWindowRecord, ...]: ...

    def metric_points(
        self,
        run_id: str,
        *,
        scope: str,
        scope_id: str,
        window: str,
        names: Collection[str] | None = None,
    ) -> Mapping[str, MetricRecord]: ...

    def sweep_points(self, run_id: str) -> tuple[SweepPointRecord, ...]: ...


class ResultSink(Protocol):
    async def write_results(self, batch: ComputedResultBatch) -> None: ...
    async def write_session(self, session: Session) -> None: ...
    async def write_trial(self, trial: Trial) -> None: ...
    async def write_metric_points(
        self,
        points: Collection[MetricPoint],
    ) -> None: ...
    async def write_metrics(self, run: Run) -> None: ...
    async def flush(self) -> None: ...
    async def finalize(self, run: Run) -> ResultReader: ...
    async def close(self) -> None: ...


class LoaderPlugin(ABC):
    @abstractmethod
    async def open(self, run: Run, ctx: StageContext) -> DatasetSource: ...


class NormalizationPlugin(ABC):
    @abstractmethod
    def transform(self, source: DatasetSource, run: Run, ctx: StageContext) -> ArrowBatchStream: ...


class SelectorPlugin(ABC):
    @abstractmethod
    def select(self, source: ArrowBatchStream, run: Run, ctx: StageContext) -> ArrowBatchStream: ...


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


__all__ = [
    "ComputedAttemptResult",
    "ComputedTurnResult",
    "ComputedSessionResult",
    "ComputedResultBatch",
    "ResultPublisher",
    "ArrowBatchStream",
    "DatasetSource",
    "ExecutorRuntime",
    "MetricPoint",
    "MetricRecord",
    "MetricWindowRecord",
    "MetricUpdate",
    "TrialMetricReport",
    "MetricsBackend",
    "MetricsCollector",
    "MetricsRuntime",
    "ResultReader",
    "ResultSink",
    "RunSummary",
    "SessionRunner",
    "StatisticMetadata",
    "SweepPointRecord",
    "TrialRecord",
    "SessionStream",
    "TrialController",
    "TrialExecution",
    "TrialSpec",
]
