from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from perf_benchmark.core.models import ModelInput


@dataclass(frozen=True, slots=True)
class RequestSpec:
    run_id: str
    trial_id: str
    request_id: str
    attempt_id: str
    source_request_id: str
    session_id: str | None
    turn_id: str | None
    input: ModelInput
    max_output_tokens: int | None

    def __post_init__(self) -> None:
        for field_name in (
            "run_id",
            "trial_id",
            "request_id",
            "attempt_id",
            "source_request_id",
        ):
            if not getattr(self, field_name):
                raise ValueError(f"{field_name} must not be empty")


class RequestOutcome(str, Enum):
    SUCCESS = "success"
    HTTP_ERROR = "http_error"
    PROTOCOL_ERROR = "protocol_error"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    CLIENT_ERROR = "client_error"


@dataclass(frozen=True, slots=True)
class RequestResult:
    spec: RequestSpec
    outcome: RequestOutcome
    scheduled_offset_ns: int
    started_offset_ns: int
    first_output_offset_ns: int | None
    completed_offset_ns: int
    token_offsets_ns: tuple[int, ...] = ()
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    cached_tokens: int | None = None
    http_status: int | None = None
    error_code: str | None = None
    error_message: str | None = None
    generated_text: str = ""

