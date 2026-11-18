"""Internal typed value returned once by the native terminal batch."""
from typing import Literal, NamedTuple
from collections.abc import Sequence


class NativeResult(NamedTuple):
    status: str
    error: str | None
    error_origin: str | None
    retryable: bool
    started_ns: int | None
    completed_ns: int | None
    http_status: int | None
    samples: Sequence[tuple[int, int, int]]
    usage: dict[str, int]
    output_chars: int
    finish_reason: str | None
    incomplete_reason: str | None
    response_error: bool | None
    response_error_code: str | None
    continuation: bytes | None
    continuation_valid: bool
    output_kind: str
    trigger_ns: int | None
    decision_ns: int | None
    applied_ns: int | None

    quality_body: object | None = None
    quality_complete: bool | None = None
    quality_reason: str | None = None
    response_frame_ns: tuple[int, ...] | None = None
    response_frame_usage: dict[str, int | None | Literal["invalid"]] | None = None
    response_frame_prediction: tuple[str, str] | None = None
