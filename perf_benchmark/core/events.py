from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import TypeAlias

from perf_benchmark.core.runtime import RequestResult


class RunPhase(str, Enum):
    WARMUP = "warmup"
    STEADY = "steady"
    DRAIN = "drain"


@dataclass(frozen=True, slots=True)
class RequestScheduled:
    request_id: str
    source_request_id: str


@dataclass(frozen=True, slots=True)
class RequestStarted:
    request_id: str


@dataclass(frozen=True, slots=True)
class RequestCompleted:
    request_id: str
    result: RequestResult


@dataclass(frozen=True, slots=True)
class RequestFailed:
    request_id: str
    result: RequestResult


@dataclass(frozen=True, slots=True)
class RequestCancelled:
    request_id: str


@dataclass(frozen=True, slots=True)
class SessionStarted:
    session_id: str
    source_unit_id: str


@dataclass(frozen=True, slots=True)
class SessionReady:
    session_id: str
    turn_id: str


@dataclass(frozen=True, slots=True)
class SessionThinking:
    session_id: str
    ready_at_ns: int


@dataclass(frozen=True, slots=True)
class SessionCompleted:
    session_id: str
    turns_completed: int


@dataclass(frozen=True, slots=True)
class SessionFailed:
    session_id: str
    turns_completed: int
    error_code: str | None


EventPayload: TypeAlias = (
    RequestScheduled
    | RequestStarted
    | RequestCompleted
    | RequestFailed
    | RequestCancelled
    | SessionStarted
    | SessionReady
    | SessionThinking
    | SessionCompleted
    | SessionFailed
)


@dataclass(frozen=True, slots=True)
class EventEnvelope:
    event_id: str
    sequence: int
    schema_version: int
    run_id: str
    trial_id: str
    phase: RunPhase
    wall_time: datetime
    monotonic_offset_ns: int
    payload: EventPayload
