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


EventPayload: TypeAlias = (
    RequestScheduled | RequestStarted | RequestCompleted | RequestFailed | RequestCancelled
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

