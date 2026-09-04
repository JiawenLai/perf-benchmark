"""Saver Stage backend contract and immutable persistence records."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol, TypeAlias

from perf_benchmark.pipeline.context import SaverContext

from perf_benchmark.pipeline.contracts.facts import TrialFact
from perf_benchmark.pipeline.contracts.results import MetricPoint, ResultReader


@dataclass(frozen=True, slots=True)
class SaverArtifact:
    kind: str
    location: str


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
class SessionResultRecord:
    id: str
    trial_id: str | None
    ordinal: int
    status: str
    started_at: str | None
    finished_at: str | None
    error: str | None
    metadata: Mapping[str, object]
    measurements: Mapping[str, object]
    metrics: Mapping[str, object]
    turn_count: int


@dataclass(frozen=True, slots=True)
class TurnResultRecord:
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
    usage: Mapping[str, object]
    measurements: Mapping[str, object]
    metrics: Mapping[str, object]
    metadata: Mapping[str, object]
    scenario_passed: bool | None


@dataclass(frozen=True, slots=True)
class AttemptResultRecord:
    turn_id: str
    session_id: str
    attempt: int
    status: str
    error: str | None
    error_origin: str | None
    measurements: Mapping[str, object]
    usage: Mapping[str, object]
    metrics: Mapping[str, object]
    scenario_passed: bool | None
    trigger_ns: int | None
    decision_ns: int | None
    applied_ns: int | None
    plan: Mapping[str, object]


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


SaverRecord: TypeAlias = (
    RunRecord
    | TrialResultRecord
    | TrialFactRecord
    | SessionResultRecord
    | TurnResultRecord
    | AttemptResultRecord
    | MeasurementRecord
    | MetricWindowResultRecord
    | MetricPoint
)


class SaverBackend(Protocol):
    @property
    def artifact(self) -> SaverArtifact: ...
    def open(self) -> None: ...
    def write_batch(self, records: Sequence[SaverRecord]) -> None: ...
    def finalize(self, run: RunRecord) -> ResultReader: ...
    def close(self) -> None: ...


class SaverPlugin(Protocol):
    def create_backend(self, run: RunRecord, ctx: SaverContext) -> SaverBackend: ...


__all__ = [
    "AttemptResultRecord",
    "MeasurementRecord",
    "MetricWindowResultRecord",
    "RunRecord",
    "SaverArtifact",
    "SaverBackend",
    "SaverPlugin",
    "SaverRecord",
    "SessionResultRecord",
    "TrialFactRecord",
    "TrialResultRecord",
    "TurnResultRecord",
]
