from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RequestAdmissionSnapshot:
    now_ns: int
    request_id: str
    source_request_id: str
    in_flight: int

    def __post_init__(self) -> None:
        if not self.request_id or not self.source_request_id:
            raise ValueError("admission snapshot identities must not be empty")
        if self.in_flight < 0:
            raise ValueError("in_flight must not be negative")


@dataclass(frozen=True, slots=True)
class AdmitRequestDecision:
    request_id: str

    def __post_init__(self) -> None:
        if not self.request_id:
            raise ValueError("request_id must not be empty")


@dataclass(frozen=True, slots=True)
class DeferRequestDecision:
    request_id: str
    due_ns: int
    reason: str

    def __post_init__(self) -> None:
        if not self.request_id or not self.reason:
            raise ValueError("defer request_id and reason must not be empty")
        if self.due_ns < 0:
            raise ValueError("defer due_ns must not be negative")


@dataclass(frozen=True, slots=True)
class RejectRequestDecision:
    request_id: str
    reason: str

    def __post_init__(self) -> None:
        if not self.request_id or not self.reason:
            raise ValueError("reject request_id and reason must not be empty")


RequestAdmissionDecision = (
    AdmitRequestDecision | DeferRequestDecision | RejectRequestDecision
)


@dataclass(frozen=True, slots=True)
class AlwaysAdmit:
    def decide(self, snapshot: RequestAdmissionSnapshot) -> AdmitRequestDecision:
        return AdmitRequestDecision(snapshot.request_id)
