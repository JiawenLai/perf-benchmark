from __future__ import annotations

import re
from dataclasses import dataclass

from perf_benchmark.core.redaction import is_sensitive_key


_ADMISSION_REASON = re.compile(r"[a-z0-9][a-z0-9._:-]{0,127}\Z")


class AdmissionReason(str):
    def __new__(cls, value: str):
        if not isinstance(value, str):
            raise TypeError("admission reason must be a string")
        if _ADMISSION_REASON.fullmatch(value) is None:
            raise ValueError(
                "admission reason must be a 1..128 character lowercase diagnostic identifier"
            )
        if is_sensitive_key(value):
            raise ValueError("admission reason must not name sensitive request or credential data")
        return super().__new__(cls, value)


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
    reason: AdmissionReason

    def __post_init__(self) -> None:
        if not self.request_id:
            raise ValueError("defer request_id and reason must not be empty")
        object.__setattr__(self, "reason", AdmissionReason(self.reason))
        if self.due_ns < 0:
            raise ValueError("defer due_ns must not be negative")


@dataclass(frozen=True, slots=True)
class RejectRequestDecision:
    request_id: str
    reason: AdmissionReason

    def __post_init__(self) -> None:
        if not self.request_id:
            raise ValueError("reject request_id and reason must not be empty")
        object.__setattr__(self, "reason", AdmissionReason(self.reason))


RequestAdmissionDecision = (
    AdmitRequestDecision | DeferRequestDecision | RejectRequestDecision
)


@dataclass(frozen=True, slots=True)
class AlwaysAdmit:
    def decide(self, snapshot: RequestAdmissionSnapshot) -> AdmitRequestDecision:
        return AdmitRequestDecision(snapshot.request_id)
