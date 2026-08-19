from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import NamedTuple, TypeAlias
from perf_benchmark.core.runtime import RequestResult


class RunPhase(str, Enum):
    WARMUP = "warmup"
    STEADY = "steady"
    DRAIN = "drain"


class AdmissionTerminalOutcome(str, Enum):
    REJECTED = "rejected"
    EXPIRED = "expired"


class AdmissionTerminationReason(str, Enum):
    TRIAL_BOUNDARY = "trial_boundary"
    TRIAL_CANCELLED = "trial_cancelled"
    SCHEDULER_INVARIANT = "scheduler_invariant"
    TRIAL_FAILED = "trial_failed"


class SchedulerInvariantCode(str, Enum):
    UNKNOWN_COMMAND = "unknown-command"
    STALE_GENERATION = "stale-generation"
    INELIGIBLE_CANDIDATE = "ineligible-candidate"
    INCOMPATIBLE_CAUSE = "incompatible-cause"
    LIMIT_EXCEEDED = "limit-exceeded"


TrialStarted = NamedTuple("TrialStarted", [("workload_kind", str)])
PhaseChanged = NamedTuple("PhaseChanged", [("previous", RunPhase), ("current", RunPhase)])
TrialDraining = NamedTuple("TrialDraining", [("in_flight", int)])
TrialDrainTimedOut = NamedTuple(
    "TrialDrainTimedOut", [("in_flight", int), ("timeout_s", float)]
)
TrialCompleted = NamedTuple(
    "TrialCompleted", [("total", int), ("succeeded", int), ("failed", int)]
)
TrialFailed = NamedTuple("TrialFailed", [("error_type", str), ("message", str)])


@dataclass(frozen=True, slots=True)
class SchedulerInvariantFailed:
    code: SchedulerInvariantCode
    candidate_id: str | None = None
    generation: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.code, SchedulerInvariantCode):
            raise TypeError("code must be a SchedulerInvariantCode")
        if self.generation is not None and self.generation < 0:
            raise ValueError("generation must not be negative")


PermitCreated = NamedTuple("PermitCreated", [("due_offset_ns", int)])
PermitUnmet = NamedTuple("PermitUnmet", [("due_offset_ns", int), ("reason", str)])
ClientLagSampled = NamedTuple(
    "ClientLagSampled", [("due_offset_ns", int), ("dispatch_lag_ns", int)]
)
QueueSampled = NamedTuple(
    "QueueSampled",
    [("pending_count", int), ("ready_count", int), ("active_session_count", int),
     ("in_flight_count", int)],
)
RequestScheduled = NamedTuple(
    "RequestScheduled", [("request_id", str), ("source_request_id", str)]
)
RequestStarted = NamedTuple("RequestStarted", [("request_id", str)])
FirstOutputReceived = NamedTuple(
    "FirstOutputReceived", [("request_id", str), ("offset_ns", int)]
)


@dataclass(frozen=True, slots=True)
class RequestCompleted:
    request_id: str
    result: RequestResult
    logical_terminal: bool = True


@dataclass(frozen=True, slots=True)
class RequestFailed:
    request_id: str
    result: RequestResult
    logical_terminal: bool = True


@dataclass(frozen=True, slots=True)
class RequestCancelled:
    request_id: str
    result: RequestResult
    logical_terminal: bool = True


RequestRetried = NamedTuple(
    "RequestRetried", [("request_id", str), ("failed_attempt_id", str)]
)


@dataclass(frozen=True, slots=True)
class RequestAdmissionTerminated:
    request_id: str
    source_request_id: str
    outcome: AdmissionTerminalOutcome
    reason: str

    def __post_init__(self) -> None:
        if not isinstance(self.outcome, AdmissionTerminalOutcome):
            raise TypeError("outcome must be an AdmissionTerminalOutcome")


@dataclass(frozen=True, slots=True)
class SessionStarted:
    session_id: str
    source_unit_id: str
    # Number of turns this activation is expected to execute.  Older event
    # producers may omit it; the result projection then reports the expected
    # total as unavailable instead of confusing started turns with planned
    # turns.
    expected_turns: int | None = None


SessionReady = NamedTuple("SessionReady", [("session_id", str), ("turn_id", str)])
SessionRunning = NamedTuple("SessionRunning", [("session_id", str), ("turn_id", str)])
SessionThinking = NamedTuple(
    "SessionThinking", [("session_id", str), ("ready_at_ns", int)]
)
SessionCompleted = NamedTuple(
    "SessionCompleted", [("session_id", str), ("turns_completed", int)]
)
SessionFailed = NamedTuple(
    "SessionFailed",
    [("session_id", str), ("turns_completed", int), ("error_code", str | None)],
)
SessionReplaced = NamedTuple(
    "SessionReplaced", [("session_id", str), ("replaced_session_id", str)]
)
SessionSupplyExhausted = NamedTuple(
    "SessionSupplyExhausted",
    [
        ("trial_session_supply", int),
        ("active_session_capacity", int),
        ("capacity_shortfall", bool),
    ],
)


EventPayload: TypeAlias = (
    TrialStarted
    | PhaseChanged
    | TrialDraining
    | TrialDrainTimedOut
    | TrialCompleted
    | TrialFailed
    | SchedulerInvariantFailed
    | PermitCreated
    | PermitUnmet
    | ClientLagSampled
    | QueueSampled
    | RequestScheduled
    | RequestStarted
    | FirstOutputReceived
    | RequestCompleted
    | RequestFailed
    | RequestCancelled
    | RequestRetried
    | RequestAdmissionTerminated
    | SessionStarted
    | SessionReady
    | SessionRunning
    | SessionThinking
    | SessionCompleted
    | SessionFailed
    | SessionReplaced
    | SessionSupplyExhausted
)


EventEnvelope = NamedTuple(
    "EventEnvelope",
    [("event_id", str), ("sequence", int), ("schema_version", int), ("run_id", str),
     ("trial_id", str), ("phase", RunPhase), ("wall_time", datetime),
     ("monotonic_offset_ns", int), ("payload", EventPayload)],
)
