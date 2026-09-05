from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any, Protocol, TypedDict

from perf_benchmark.core.models import (
    Metadata,
    MetricValue,
    RequestMeasurements,
    SessionMeasurements,
    TurnMeasurements,
)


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
    measurements: SessionMeasurements
    metrics: dict[str, MetricValue]
    turn_count: int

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


@dataclass(frozen=True, slots=True)
class ComputedResultBatch:
    turns: tuple[ComputedTurnResult, ...] = ()
    sessions: tuple[ComputedSessionResult, ...] = ()
    attempts: tuple[ComputedAttemptResult, ...] = ()


class ResultReader(Protocol):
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


@dataclass(frozen=True, slots=True)
class ResultCursor:
    database_id: str
    sequence: int = 0


@dataclass(frozen=True, slots=True)
class ResultChange:
    sequence: int
    kind: str
    key: tuple[str | int, ...]
    values: Mapping[str, object]
    version: int


@dataclass(frozen=True, slots=True)
class ResultPage:
    changes: tuple[ResultChange, ...]
    cursor: ResultCursor
    high_watermark: int
    measurement_contract: str
