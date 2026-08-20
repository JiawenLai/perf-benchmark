from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Mapping, TypeAlias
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
    scheduled_offset_ns: int = 0
    monotonic_origin_ns: int | None = None
    metadata: Mapping[str, object] = field(default_factory=dict)
    attempt_ordinal: int = 0
    logical_request_ordinal: int = 0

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
        if min(self.attempt_ordinal, self.logical_request_ordinal) < 0:
            raise ValueError("request ordinals must not be negative")


@dataclass(frozen=True, slots=True)
class ResponseFirstOutput:
    offset_ns: int


@dataclass(frozen=True, slots=True)
class TextDelta:
    text: str
    offset_ns: int
    kind: str = "text"


@dataclass(frozen=True, slots=True)
class ToolCallDelta:
    index: int
    name: str
    arguments: str
    offset_ns: int


@dataclass(frozen=True, slots=True)
class UsageReceived:
    prompt_tokens: int
    completion_tokens: int
    cached_tokens: int
    offset_ns: int


@dataclass(frozen=True, slots=True)
class ResponseCompleted:
    offset_ns: int


ResponseEvent: TypeAlias = (
    ResponseFirstOutput | TextDelta | ToolCallDelta | UsageReceived | ResponseCompleted
)
OutputChunk: TypeAlias = TextDelta | ToolCallDelta


def is_output_chunk(event: ResponseEvent) -> bool:
    """Return whether a decoded event represents non-empty model output."""

    if isinstance(event, TextDelta):
        return bool(event.text)
    if isinstance(event, ToolCallDelta):
        return bool(event.name or event.arguments)
    return False


@dataclass(slots=True)
class ResponseEventAccumulator:
    completed: int
    first_output: int | None = None
    token_offsets: list[int] = field(default_factory=list)
    generated: list[str] = field(default_factory=list)
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    cached_tokens: int | None = None

    def consume(self, events: list[ResponseEvent], observer) -> None:
        completion_offsets = tuple(
            event.offset_ns for event in events if isinstance(event, ResponseCompleted)
        )
        for event in events:
            if isinstance(event, ResponseFirstOutput):
                self.first_output = event.offset_ns
                observer.on_first_output(event.offset_ns)
            elif isinstance(event, (TextDelta, ToolCallDelta)):
                text = event.text if isinstance(event, TextDelta) else event.name + event.arguments
                self.generated.append(text)
                self.token_offsets.append(event.offset_ns)
                observer.on_token(event.offset_ns)
                if (
                    is_output_chunk(event)
                    and (callback := getattr(observer, "on_output_chunk", None))
                    and callback(event.offset_ns) is True
                    and not any(offset <= event.offset_ns for offset in completion_offsets)
                ):
                    break
            elif isinstance(event, UsageReceived):
                self.prompt_tokens = event.prompt_tokens
                self.completion_tokens = event.completion_tokens
                self.cached_tokens = event.cached_tokens
            elif isinstance(event, ResponseCompleted):
                self.completed = event.offset_ns


class RequestOutcome(str, Enum):
    SUCCESS = "success"
    HTTP_ERROR = "http_error"
    PROTOCOL_ERROR = "protocol_error"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    CLIENT_ERROR = "client_error"


class RequestLifecycleState(str, Enum):
    PENDING = "pending"
    READY = "ready"
    ADMISSION_PENDING = "admission_pending"
    DEFERRED = "deferred"
    REJECTED = "rejected"
    EXPIRED = "expired"
    ADMITTED = "admitted"
    SCHEDULED = "scheduled"
    IN_FLIGHT = "in_flight"
    STREAMING = "streaming"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    TIMED_OUT = "timed_out"
    CANCELLED = "cancelled"


_TERMINAL_REQUEST_STATES = frozenset(
    {
        RequestLifecycleState.REJECTED,
        RequestLifecycleState.EXPIRED,
        RequestLifecycleState.SUCCEEDED,
        RequestLifecycleState.FAILED,
        RequestLifecycleState.TIMED_OUT,
        RequestLifecycleState.CANCELLED,
    }
)
_REQUEST_TRANSITIONS = {
    RequestLifecycleState.PENDING: (RequestLifecycleState.READY,),
    RequestLifecycleState.READY: (
        RequestLifecycleState.ADMISSION_PENDING,
        RequestLifecycleState.EXPIRED,
    ),
    RequestLifecycleState.ADMISSION_PENDING: (
        RequestLifecycleState.DEFERRED,
        RequestLifecycleState.REJECTED,
        RequestLifecycleState.EXPIRED,
        RequestLifecycleState.ADMITTED,
    ),
    RequestLifecycleState.DEFERRED: (
        RequestLifecycleState.READY,
        RequestLifecycleState.EXPIRED,
    ),
    RequestLifecycleState.ADMITTED: (RequestLifecycleState.SCHEDULED,),
    RequestLifecycleState.SCHEDULED: (
        RequestLifecycleState.IN_FLIGHT,
        RequestLifecycleState.CANCELLED,
    ),
    RequestLifecycleState.IN_FLIGHT: _TERMINAL_REQUEST_STATES | {RequestLifecycleState.STREAMING},
    RequestLifecycleState.STREAMING: _TERMINAL_REQUEST_STATES,
}


@dataclass(slots=True)
class RequestLifecycle:
    request_id: str
    observer: Callable[[str, RequestLifecycleState, RequestLifecycleState], None] | None = None
    state: RequestLifecycleState = field(default=RequestLifecycleState.PENDING, init=False)

    def transition(self, current: RequestLifecycleState) -> None:
        previous = self.state
        if current not in _REQUEST_TRANSITIONS.get(previous, ()):
            raise ValueError(
                f"invalid request lifecycle transition: {previous.value} -> {current.value}"
            )
        self.state = current
        if self.observer is not None:
            self.observer(self.request_id, previous, current)


class DrainTimeoutError(TimeoutError):
    trial_status = "drain_timeout"

    def __init__(self, in_flight: int, timeout_s: float) -> None:
        self.in_flight, self.timeout_s = in_flight, timeout_s
        super().__init__(f"drain timed out after {timeout_s}s with {in_flight} requests in flight")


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
    cancellation_trigger: str | None = None
    cancellation_chunk_threshold: int | None = None
    cancellation_time_threshold_ns: int | None = None
    cancellation_observed_chunks: int | None = None
    cancellation_elapsed_ns: int | None = None
    cancellation_propagation_mode: str | None = None
    retry_of_attempt_id: str | None = None
