from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any, Generic, Protocol, TypedDict, TypeAlias, TypeVar, NotRequired

from perf_benchmark.core.models import (
    MetricValue,
    RequestMeasurements,
    SessionMeasurements,
    TurnMeasurements,
    ResponseMode,
)

from perf_benchmark.pipeline.contracts.facts import TrialFact
from perf_benchmark.pipeline.contracts.sweep import SweepRecord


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
    load_profile: dict[str, Any] | None
    resource_limits: dict[str, Any] | None
    comparison: ComparisonRecord | None
    repetition: dict[str, int] | None
    scheduling: dict[str, Any] | None


class MetricWindowRecord(TypedDict):
    window: str
    start_ns: int | None
    end_ns: int | None
    duration_s: float | None
    availability: str
    unavailable_reason: str | None


class StatisticMetadata(TypedDict):
    unit: str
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


class ComparisonRecord(TypedDict):
    group_id: str
    axis_name: str
    axis_value: int | float | str
    axis_unit: str | None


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


MeasurementT = TypeVar("MeasurementT")
MetricT = TypeVar("MetricT")


@dataclass(frozen=True, slots=True)
class ComputedTurnResult(Generic[MeasurementT, MetricT]):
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
    usage: Mapping[str, int]
    measurements: MeasurementT
    metrics: Mapping[str, MetricT]
    metadata: Mapping[str, object]
    scenario_passed: bool | None = None


@dataclass(frozen=True, slots=True)
class ComputedSessionResult(Generic[MeasurementT, MetricT]):
    id: str
    trial_id: str | None
    ordinal: int
    status: str
    started_at: str | None
    finished_at: str | None
    error: str | None
    metadata: Mapping[str, object]
    measurements: MeasurementT
    metrics: Mapping[str, MetricT]
    turn_count: int


@dataclass(frozen=True, slots=True)
class ComputedAttemptResult(Generic[MeasurementT, MetricT]):
    turn_id: str
    session_id: str
    attempt: int
    status: str
    error: str | None
    error_origin: str | None
    measurements: MeasurementT
    usage: Mapping[str, int]
    metrics: Mapping[str, MetricT]
    scenario_passed: bool | None
    trigger_ns: int | None
    decision_ns: int | None
    applied_ns: int | None
    plan: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class ComputedResultBatch:
    turns: tuple[ComputedTurnResult[TurnMeasurements, MetricValue], ...] = ()
    sessions: tuple[ComputedSessionResult[SessionMeasurements, MetricValue], ...] = ()
    attempts: tuple[ComputedAttemptResult[RequestMeasurements, MetricValue], ...] = ()


class ResultReader(Protocol):
    def sweep_records(self, run_id: str) -> tuple[SweepRecord, ...]: ...

    def read_changes(self, cursor: ResultCursor | None = None, limit: int = 500) -> ResultPage: ...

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

    def comparison_points(self, run_id: str) -> tuple[ComparisonRecord, ...]: ...


class TraceSnapshot(TypedDict):
    trace_id: str
    parent_span_id: str
    span_id: str
    sampled: bool


class LifecycleSnapshot(TypedDict):
    started_ns: int | None
    completed_ns: int | None


class RequestSnapshot(TypedDict):
    attempts: int
    response_mode: ResponseMode | None
    target_ns: int | None
    offered_ns: int | None
    admitted_ns: int | None
    started_ns: int | None
    first_output_ns: int | None
    last_output_ns: int | None
    response_completed_ns: int | None
    http_status: int | None
    output_event_count: int
    output_chars: int
    finish_reason: str | None
    output_kind: str
    result_ready_ns: int | None
    trace_context: TraceSnapshot | None


class TurnSnapshot(TypedDict):
    lifecycle: LifecycleSnapshot
    request: RequestSnapshot
    total_started_ns: int | None


class SessionSnapshot(TypedDict):
    lifecycle: LifecycleSnapshot
    target_ns: int | None
    offered_ns: int | None
    admitted_ns: int | None


class ScalarMetricRecord(TypedDict):
    unit: str
    availability: str
    unavailable_reason: str | None
    source: str | None
    statistics: Mapping[str, int | float | None]
    formula_version: NotRequired[str]


@dataclass(frozen=True, slots=True)
class RunRecord:
    id: str
    name: str
    status: str
    created_at: str
    preparing_at: str | None
    started_at: str | None
    finished_at: str | None
    error: str | None
    counts: Mapping[str, int]


@dataclass(frozen=True, slots=True)
class TrialResultRecord:
    id: str
    run_id: str
    name: str
    ordinal: int
    status: str
    parameters: Mapping[str, object]
    metadata: Mapping[str, object]
    started_at: str | None
    finished_at: str | None
    error: str | None
    session_count: int
    turn_count: int
    succeeded_turns: int
    failed_or_cancelled_turns: int


@dataclass(frozen=True, slots=True)
class TrialFactRecord:
    fact: TrialFact


@dataclass(frozen=True, slots=True)
class SessionResultRecord(ComputedSessionResult[SessionSnapshot, ScalarMetricRecord]):
    """Immutable session result shared by Saver backends and incremental readers."""


@dataclass(frozen=True, slots=True)
class TurnResultRecord(ComputedTurnResult[TurnSnapshot, ScalarMetricRecord]):
    """Immutable turn result shared by Saver backends and incremental readers."""


@dataclass(frozen=True, slots=True)
class AttemptResultRecord(ComputedAttemptResult[RequestSnapshot, ScalarMetricRecord]):
    """Immutable attempt result shared by Saver backends and incremental readers."""


@dataclass(frozen=True, slots=True)
class MeasurementRecord:
    run_id: str
    scope: str
    scope_id: str
    name: str
    value: object


@dataclass(frozen=True, slots=True)
class MetricWindowResultRecord:
    run_id: str
    scope: str
    scope_id: str
    window: str
    start_ns: int | None
    end_ns: int | None
    duration_s: float | None
    availability: str
    unavailable_reason: str | None


ResultRecord: TypeAlias = (
    SweepRecord
    | RunRecord
    | TrialResultRecord
    | TrialFactRecord
    | SessionResultRecord
    | TurnResultRecord
    | AttemptResultRecord
    | MeasurementRecord
    | MetricWindowResultRecord
    | MetricPoint
)


@dataclass(frozen=True, slots=True)
class ResultCursor:
    database_id: str
    sequence: int = 0


@dataclass(frozen=True, slots=True)
class ResultChange:
    sequence: int
    key: tuple[str | int, ...]
    record: ResultRecord
    version: int
    run_id: str
    trial_id: str | None = None


@dataclass(frozen=True, slots=True)
class ResultPage:
    changes: tuple[ResultChange, ...]
    cursor: ResultCursor
    high_watermark: int
    measurement_contract: str
