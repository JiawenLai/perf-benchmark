from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping, Protocol, TypeAlias

JsonValue: TypeAlias = bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"] | None
_MEDIA_KINDS = frozenset(("image", "audio", "video"))
_AUDIO_MEDIA_KIND = "audio"


class SessionErrorAction(str, Enum):
    END_SESSION = "end-session"
    RETRY_TURN = "retry-turn"
    SKIP_TURN = "skip-turn"
    ABORT_TRIAL = "abort-trial"


class ArrivalKind(str, Enum):
    DETERMINISTIC = "deterministic"
    POISSON = "poisson"
    GAMMA = "gamma"


class ThinkTimeDistribution(str, Enum):
    UNIFORM = "uniform"
    EXPONENTIAL = "exponential"
    LOGNORMAL = "lognormal"


class ReadyDispatch(str, Enum):
    ROUND_ROBIN = "round-robin"
    RANDOM = "random"


class ExhaustionPolicy(str, Enum):
    STOP = "stop"
    CYCLE = "cycle"


class CachePolicy(str, Enum):
    REUSE = "reuse"
    RUN_SCOPED = "run-scoped"


class WorkloadView(str, Enum):
    REQUEST = "request"
    SESSION = "session"


class ContextMode(str, Enum):
    RECORDED_SNAPSHOT = "recorded-snapshot"
    LIVE_TEXT_CONTINUATION = "live-text-continuation"

    @property
    def turn_shape(self) -> str:
        return {
            ContextMode.RECORDED_SNAPSHOT: "complete-prepared-snapshot",
            ContextMode.LIVE_TEXT_CONTINUATION: "new-user-text",
        }[self]


class MessageRole(str, Enum):
    USER = "user"
    ASSISTANT = "assistant"


class SamplingGroupField(str, Enum):
    USER = "user_key"
    GROUP = "group_key"


class CriteriaLogic(str, Enum):
    ALL = "all"
    ANY = "any"


class TrialDataPolicy(str, Enum):
    REUSE = "reuse"
    DISJOINT = "disjoint"


class RepetitionAllocation(str, Enum):
    SAME_SELECTION = "same_selection"
    DISJOINT_SELECTION = "disjoint_selection"


class SweepMode(str, Enum):
    FIXED = "fixed"
    ADAPTIVE = "adaptive"


class WarmupKind(str, Enum):
    DISABLED = "disabled"
    REQUEST_COUNT = "request-count"
    REQUEST_RATIO = "request-ratio"
    FIRST_TURN = "first-turn"


class SearchMethod(str, Enum):
    BINARY = "binary"
    INTERPOLATED = "interpolated"


class MetricName(str, Enum):
    TTFT_MS = "ttft_ms"
    E2E_MS = "e2e_ms"
    TPOT_MS = "tpot_ms"
    ITL_MS = "itl_ms"
    PREFILL_THROUGHPUT = "prefill_throughput"
    DECODE_THROUGHPUT = "decode_throughput"
    SESSION_DURATION_MS = "session_duration_ms"


def _frozen_mapping(value: Mapping[str, Any]) -> Mapping[str, Any]:
    return MappingProxyType(dict(value))


@dataclass(frozen=True, slots=True)
class TextPart:
    text: str


@dataclass(frozen=True, slots=True)
class MediaReference:
    kind: str
    uri: str
    mime_type: str | None = None
    sha256: str | None = None
    size_bytes: int | None = None
    source_uri: str | None = None
    payload: bytes | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.kind not in _MEDIA_KINDS:
            raise ValueError(f"unsupported media kind: {self.kind!r}")
        if not self.uri:
            raise ValueError("media URI must not be empty")
        if self.size_bytes is not None and self.size_bytes < 0:
            raise ValueError("media size must not be negative")


class AudioMediaLocator(Protocol):
    kind: str
    mime_type: str | None


ContentPart: TypeAlias = TextPart | MediaReference
MessageContent: TypeAlias = str | tuple[ContentPart, ...]


@dataclass(frozen=True, slots=True)
class Message:
    role: str
    content: MessageContent
    extra: Mapping[str, JsonValue] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.role:
            raise ValueError("message role must not be empty")
        if {"role", "content"}.intersection(self.extra):
            raise ValueError("message extra must not override role or content")
        object.__setattr__(self, "extra", _frozen_mapping(self.extra))


@dataclass(frozen=True, slots=True)
class ChatInput:
    messages: tuple[Message, ...]
    tools: tuple[Mapping[str, JsonValue], ...] = ()
    tool_choice: JsonValue = None

    def __post_init__(self) -> None:
        if not self.messages:
            raise ValueError("chat messages must not be empty")
        object.__setattr__(self, "tools", tuple(_frozen_mapping(tool) for tool in self.tools))


@dataclass(frozen=True, slots=True)
class CompletionInput:
    prompt: str

    def __post_init__(self) -> None:
        if not self.prompt:
            raise ValueError("completion prompt must not be empty")


@dataclass(frozen=True, slots=True)
class EmbeddingInput:
    texts: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RerankInput:
    query: str
    documents: tuple[str, ...]


@dataclass(frozen=True, slots=True, init=False)
class AudioInput:
    media: MediaReference | AudioMediaLocator

    def __init__(self, content_ref: str | MediaReference | AudioMediaLocator, format: str | None = None) -> None:
        media = (
            content_ref
            if isinstance(content_ref, MediaReference)
            or getattr(content_ref, "kind", None) == _AUDIO_MEDIA_KIND
            else MediaReference(
                _AUDIO_MEDIA_KIND,
                content_ref,
                mime_type=(None if not format else f"audio/{format.lower().lstrip('.')}")
            )
        )
        if media.kind != _AUDIO_MEDIA_KIND:
            raise ValueError("AudioInput requires an audio Media Reference")
        object.__setattr__(self, "media", media)

    @property
    def content_ref(self) -> str:
        return self.media.uri

ModelInput: TypeAlias = ChatInput | CompletionInput | EmbeddingInput | RerankInput | AudioInput


@dataclass(frozen=True, slots=True)
class RequestTemplate:
    source_request_id: str
    input: ModelInput
    expected_input_tokens: int | None
    max_output_tokens: int | None
    historical_created_at: datetime | None = None
    historical_completed_at: datetime | None = None
    metadata: Mapping[str, JsonValue] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.source_request_id:
            raise ValueError("source_request_id must not be empty")
        if (
            self.historical_created_at is not None
            and self.historical_completed_at is not None
            and self.historical_completed_at < self.historical_created_at
        ):
            raise ValueError("historical completion cannot precede creation")
        object.__setattr__(self, "metadata", _frozen_mapping(self.metadata))


@dataclass(frozen=True, slots=True)
class Turn:
    turn_id: str
    ordinal: int
    request: RequestTemplate
    think_time_hint: timedelta | None = None


@dataclass(frozen=True, slots=True)
class ExecutionSequence:
    sequence_id: str
    workload_view: WorkloadView
    turn_count: int | None = None
    request_projection_id: str | None = None
    session_key: str | None = None
    user_key: str | None = None
    historical_started_at: datetime | None = None
    metadata: Mapping[str, JsonValue] = field(default_factory=dict)
    serialized_bytes: int | None = field(default=None, compare=False)
    turn_offset: int | None = field(default=None, compare=False)
    turns: tuple[Turn, ...] = field(default=(), repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "workload_view", WorkloadView(self.workload_view))
        if not self.sequence_id:
            raise ValueError("Execution Sequence identity must not be empty")
        if self.turn_count is None:
            object.__setattr__(self, "turn_count", len(self.turns))
        if self.turn_count <= 0:
            raise ValueError("Execution Sequence turn count must be positive")
        if self.serialized_bytes is not None and self.serialized_bytes <= 0:
            raise ValueError("serialized_bytes must be positive")
        if self.turn_offset is not None and self.turn_offset < 0:
            raise ValueError("Execution Sequence Turn offset must not be negative")
        if self.turns and (
            len(self.turns) != self.turn_count
            or any(turn.ordinal != ordinal for ordinal, turn in enumerate(self.turns))
        ):
            raise ValueError("Execution Sequence Turns must be contiguous and complete")
        if self.workload_view is WorkloadView.REQUEST:
            if self.request_projection_id != self.sequence_id or self.turn_count != 1:
                raise ValueError("Request View requires one explicit Request Projection")
            if self.session_key is not None:
                raise ValueError("Request View cannot schedule Session Membership")
        elif self.session_key != self.sequence_id or self.request_projection_id is not None:
            raise ValueError("Session View requires explicit Session Membership")
        object.__setattr__(self, "metadata", _frozen_mapping(self.metadata))

    @property
    def unit_id(self) -> str:
        return self.sequence_id

    @property
    def request(self) -> RequestTemplate:
        if self.workload_view is not WorkloadView.REQUEST or not self.turns:
            raise AttributeError("only a materialized Request View Sequence has one request")
        return self.turns[0].request

    def next_turn(self, ordinal: int) -> Turn:
        if ordinal < 0 or ordinal >= self.turn_count:
            raise IndexError(ordinal)
        if not self.turns:
            raise RuntimeError("Execution Sequence Turns are not materialized")
        turn = self.turns[ordinal]
        if turn.ordinal != ordinal:
            raise ValueError("Execution Sequence Turn order is not contiguous")
        return turn


WorkloadUnit: TypeAlias = ExecutionSequence


@dataclass(frozen=True, slots=True)
class NormalizedRequest:
    source_request_id: str
    input: ModelInput
    user_key: str | None
    conversation_key: str | None
    created_at: datetime | None
    completed_at: datetime | None
    stable_sequence: int | None
    expected_input_tokens: int | None
    expected_output_tokens: int | None
    metadata: Mapping[str, JsonValue] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.source_request_id:
            raise ValueError("source_request_id must not be empty")
        object.__setattr__(self, "metadata", _frozen_mapping(self.metadata))


@dataclass(frozen=True, slots=True)
class DatasetIssue:
    code: str
    severity: str
    source_ref: str
    message: str


@dataclass(frozen=True, slots=True)
class DatasetDiagnostics:
    cache_status: str
    prepared_db_bytes: int
    data_plane: str
    generation_mode: str


@dataclass(frozen=True, slots=True)
class PreparedDatasetFacts:
    source_uri: str
    source_hash: str
    loader_identity: str
    profile_identity: str
    construction_identity: str
    raw_count: int
    normalized_count: int
    unit_count: int
    rejected_count: int
    diagnostics: DatasetDiagnostics
    issue_counts: Mapping[str, int] = field(default_factory=dict)
    issue_sample: tuple[DatasetIssue, ...] = ()
    source_provenance: Mapping[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "issue_counts", _frozen_mapping(self.issue_counts))
        object.__setattr__(self, "source_provenance", _frozen_mapping(self.source_provenance))

@dataclass(frozen=True, slots=True)
class SelectionManifest:
    selection_id: str
    config_json: str
    selected_count: int
    selected_ids_hash: str
    eligible_count: int = 0
    required_count: int | None = None
    warmup_count: int = 0
    measured_count: int | None = None
    database_bytes: int = 0
    build_duration_s: float = 0.0
    policy_identity: str = "selection-policy-v1"
    policy_diagnostics: tuple[Mapping[str, object], ...] = ()
    candidate_token_index_identity: str | None = None
    candidate_token_index_count: int | None = None
    population_counts: Mapping[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.policy_identity:
            raise ValueError("Selection policy identity must not be empty")
        object.__setattr__(
            self,
            "policy_diagnostics",
            tuple(_frozen_mapping(item) for item in self.policy_diagnostics),
        )
        if self.candidate_token_index_count is not None and self.candidate_token_index_count < 0:
            raise ValueError("Candidate Token Index count must not be negative")
        if any(
            not name or not isinstance(count, int) or count < 0
            for name, count in self.population_counts.items()
        ):
            raise ValueError("Selection population facts require non-negative named counts")
        object.__setattr__(self, "population_counts", _frozen_mapping(self.population_counts))


@dataclass(frozen=True, slots=True)
class SelectionPoolRef:
    snapshot_id: str
    selection_id: str
    manifest: SelectionManifest
    rank_space: object = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        if not self.snapshot_id or not self.selection_id:
            raise ValueError("Selection Pool identity must not be empty")
        if getattr(self.rank_space, "selected_count", None) != self.manifest.selected_count:
            raise ValueError("Selection Pool candidate count does not match its manifest")

    def rank_hash(self, start: int, count: int, *, cycle: bool = False) -> str:
        return self.rank_space.rank_hash(start, count, cycle=cycle)

    def iter_ranked_candidates(self):
        return self.rank_space.iter_items()


@dataclass(frozen=True, slots=True)
class PreparedWorkload:
    store_uri: str
    artifact_identity: str
    snapshot_id: str
    selection_id: str
    context_mode: ContextMode = ContextMode.RECORDED_SNAPSHOT
    workload_view: WorkloadView = WorkloadView.REQUEST
    sequence_ids_hash: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "workload_view", WorkloadView(self.workload_view))
        object.__setattr__(self, "context_mode", ContextMode(self.context_mode))
        if not self.sequence_ids_hash:
            raise ValueError("Prepared Workload Sequence identities hash must not be empty")

@dataclass(frozen=True, slots=True)
class SelectionRef(SelectionPoolRef):
    prepared_workload: PreparedWorkload | None = None

    def __post_init__(self) -> None:
        SelectionPoolRef.__post_init__(self)
        if self.prepared_workload is None:
            raise ValueError("Selection requires a Prepared Workload")
        if (
            not self.prepared_workload.store_uri
            or not self.prepared_workload.artifact_identity
            or self.prepared_workload.snapshot_id != self.snapshot_id
            or self.prepared_workload.selection_id != self.selection_id
        ):
            raise ValueError("Prepared Workload dependency identity does not match Selection")


@dataclass(frozen=True, slots=True)
class FeedPlan:
    rank_start: int = 0
    rank_count: int | None = None
    cycle: bool = False
    cycle_limit: int | None = None
    max_units: int = 256
    max_bytes: int = 64 * 1024 * 1024
    max_output_tokens_override: int | None = None

    def __post_init__(self) -> None:
        if self.rank_start < 0 or (self.rank_count is not None and self.rank_count < 0):
            raise ValueError("feed rank range must not be negative")
        if self.cycle_limit is not None and (not self.cycle or self.cycle_limit < 0):
            raise ValueError("feed cycle limit requires cycle and must not be negative")
        if min(self.max_units, self.max_bytes) <= 0:
            raise ValueError("feed bounds must be positive")
        if self.max_output_tokens_override is not None and self.max_output_tokens_override <= 0:
            raise ValueError("feed max output token override must be positive")


@dataclass(frozen=True, slots=True)
class FeedDiagnostics:
    prefetch_units_high_water: int
    prefetch_mb_high_water: float
    feeder_wait_s: float
    feed_starvation_s: float = 0.0
    feed_starvation_count: int = 0
    producer_rows_per_s: float = 0.0
    producer_bytes_per_s: float = 0.0
    consumer_rows_per_s: float = 0.0
    consumer_bytes_per_s: float = 0.0
    queue_units: int = 0
    queue_bytes: int = 0
    calibration_duration_s: float = 0.0
    calibration_rows_per_s: float = 0.0
    calibration_bytes_per_s: float = 0.0
    calibration_row_headroom: float = 0.0
    calibration_byte_headroom: float = 0.0
    calibration_passed: bool = False


@dataclass(frozen=True, slots=True)
class SupplyCalibration:
    duration_s: float
    rows: int
    bytes: int
    rows_per_s: float
    bytes_per_s: float
    expected_rows_per_s: float
    expected_bytes_per_s: float
    required_rows_per_s: float
    required_bytes_per_s: float
    row_headroom: float
    byte_headroom: float
    rss_high_water_bytes: int
    passed: bool
    reason: str
