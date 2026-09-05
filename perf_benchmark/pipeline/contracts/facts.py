"""Immutable cross-stage facts produced by scheduling and execution."""

from __future__ import annotations

from perf_benchmark.core.validation import positive_int, positive_number

from dataclasses import dataclass
import math


@dataclass(frozen=True, slots=True)
class LoadProfile:
    mode: str
    target_concurrency: int | None = None
    target_session_rate: float | None = None
    target_request_rate: float | None = None
    max_active_sessions: int | None = None
    max_concurrency: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.mode, str) or not self.mode:
            raise ValueError("load profile mode must not be empty")
        positive_int(self.target_concurrency, "target_concurrency", optional=True)
        positive_number(self.target_session_rate, "target_session_rate", optional=True)
        positive_number(self.target_request_rate, "target_request_rate", optional=True)
        positive_int(self.max_active_sessions, "max_active_sessions", optional=True)
        positive_int(self.max_concurrency, "max_concurrency", optional=True)


@dataclass(frozen=True, slots=True)
class ResourceLimits:
    ready_capacity: int
    max_pending_sessions: int
    max_pending_requests: int

    def __post_init__(self) -> None:
        positive_int(self.ready_capacity, "ready_capacity")
        positive_int(self.max_pending_sessions, "max_pending_sessions")
        positive_int(self.max_pending_requests, "max_pending_requests")


@dataclass(frozen=True, slots=True)
class ComparisonPoint:
    group_id: str
    axis_name: str
    axis_value: int | float | str
    axis_unit: str | None = None

    def __post_init__(self) -> None:
        if not self.group_id:
            raise ValueError("comparison group_id must not be empty")
        if not self.axis_name:
            raise ValueError("comparison axis_name must not be empty")
        if isinstance(self.axis_value, bool) or not isinstance(
            self.axis_value, (int, float, str)
        ):
            raise TypeError("comparison axis_value must be a number or string")
        if isinstance(self.axis_value, float) and not math.isfinite(self.axis_value):
            raise ValueError("comparison axis_value must be finite")


@dataclass(frozen=True, slots=True)
class RepetitionPlan:
    index: int = 1
    expected: int = 1

    def __post_init__(self) -> None:
        positive_int(self.index, "repetition index")
        positive_int(self.expected, "expected repetitions")
        if self.index > self.expected:
            raise ValueError("repetition index cannot exceed expected repetitions")


@dataclass(frozen=True, slots=True)
class TrialSchedulingFact:
    offered_sessions: int = 0
    admitted_sessions: int = 0
    completed_sessions: int = 0
    offered_attempts: int = 0
    admitted_attempts: int = 0
    completed_attempts: int = 0
    drain_duration_ms: float = 0.0
    demand_limited: bool = False
    demand_exhausted: bool = False
    termination_reason: str | None = None

    def __post_init__(self) -> None:
        for name in (
            "offered_sessions",
            "admitted_sessions",
            "completed_sessions",
            "offered_attempts",
            "admitted_attempts",
            "completed_attempts",
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be a nonnegative integer")
        positive_number(self.drain_duration_ms, "drain_duration_ms", allow_zero=True)


@dataclass(frozen=True, slots=True)
class TrialFact:
    trial_id: str
    status: str
    load_profile: LoadProfile
    resource_limits: ResourceLimits
    comparison: ComparisonPoint | None
    repetition: RepetitionPlan
    scheduling: TrialSchedulingFact

    def __post_init__(self) -> None:
        if not self.trial_id:
            raise ValueError("trial_id must not be empty")
        if self.status not in {"succeeded", "failed", "cancelled"}:
            raise ValueError("TrialFact requires a terminal status")
