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
    FIFO = "fifo"
    ROUND_ROBIN = "round-robin"
    RANDOM = "random"


class ExhaustionPolicy(str, Enum):
    STOP = "stop"
    CYCLE = "cycle"


class CachePolicy(str, Enum):
    REUSE = "reuse"
    RUN_SCOPED = "run-scoped"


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
class IndependentRequest:
    unit_id: str
    request: RequestTemplate
    serialized_bytes: int | None = field(default=None, compare=False)

    def __post_init__(self) -> None:
        if self.serialized_bytes is not None and self.serialized_bytes <= 0:
            raise ValueError("serialized_bytes must be positive")


@dataclass(frozen=True, slots=True)
class Turn:
    turn_id: str
    ordinal: int
    request: RequestTemplate
    think_time_hint: timedelta | None = None


@dataclass(frozen=True, slots=True)
class ConversationTraceRef:
    unit_id: str
    session_key: str
    user_key: str | None
    turn_count: int
    historical_started_at: datetime | None
    metadata: Mapping[str, JsonValue] = field(default_factory=dict)
    serialized_bytes: int | None = field(default=None, compare=False)
    turns: tuple[Turn, ...] = field(default=(), repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.turn_count <= 0:
            raise ValueError("turn_count must be positive")
        if self.serialized_bytes is not None and self.serialized_bytes <= 0:
            raise ValueError("serialized_bytes must be positive")
        object.__setattr__(self, "metadata", _frozen_mapping(self.metadata))


WorkloadUnit: TypeAlias = IndependentRequest | ConversationTraceRef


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
    cache_status: str = "miss"
    cache_key: str = ""
    ingest_duration_s: float = 0.0
    ingest_rows_per_s: float = 0.0
    ingest_bytes_per_s: float = 0.0
    staging_db_bytes: int = 0
    prepared_db_bytes: int = 0
    external_sort_duration_s: float = 0.0
    process_rss_high_water_bytes: int = 0
    data_plane: str = "legacy-rows"
    source_file_count: int = 0
    source_bytes: int = 0
    hash_duration_s: float = 0.0
    hash_bytes_per_s: float = 0.0
    hash_concurrency: int = 1
    load_concurrency: int = 1
    batch_rows_high_water: int = 0
    batch_bytes_high_water: int = 0
    generation_mode: str = ""
    generation_source_sessions: int = 0
    generation_sampled_sessions: int = 0
    media_count: int = 0
    media_bytes: int = 0
    media_kinds: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class DatasetManifest:
    source_uri: str
    source_hash: str
    reader_name: str
    normalizer_name: str
    builder_name: str
    plugin_versions: Mapping[str, str]
    raw_count: int
    normalized_count: int
    unit_count: int
    rejected_count: int
    plugin_bindings: tuple[Mapping[str, object], ...] = ()
    issue_counts: Mapping[str, int] = field(default_factory=dict)
    issue_sample: tuple[DatasetIssue, ...] = ()
    source_provenance: Mapping[str, object] = field(default_factory=dict)
    diagnostics: DatasetDiagnostics = field(default_factory=DatasetDiagnostics)

    def __post_init__(self) -> None:
        object.__setattr__(self, "plugin_versions", _frozen_mapping(self.plugin_versions))
        object.__setattr__(
            self,
            "plugin_bindings",
            tuple(_frozen_mapping(item) for item in self.plugin_bindings),
        )
        object.__setattr__(self, "issue_counts", _frozen_mapping(self.issue_counts))
        object.__setattr__(self, "source_provenance", _frozen_mapping(self.source_provenance))

@dataclass(frozen=True, slots=True)
class PreparedDataset:
    snapshot_id: str
    store_uri: str
    manifest: DatasetManifest
    media_store_uri: str | None = None
    # Transitional application view; preparation itself exposes PreparedDatasetRef.
    reference: Any | None = field(default=None, repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class SelectionManifest:
    selection_id: str
    selector_name: str
    orderer_name: str
    config_json: str
    seed: int | None
    selected_count: int
    selected_ids_hash: str
    database_bytes: int = 0
    build_duration_s: float = 0.0
    selector_version: str = "1"
    orderer_version: str = "1"
    plugin_bindings: tuple[Mapping[str, object], ...] = ()
    selector_diagnostics: tuple[Mapping[str, object], ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "plugin_bindings",
            tuple(_frozen_mapping(item) for item in self.plugin_bindings),
        )
        object.__setattr__(
            self,
            "selector_diagnostics",
            tuple(_frozen_mapping(item) for item in self.selector_diagnostics),
        )


@dataclass(frozen=True, slots=True)
class SelectionPoolRef:
    snapshot_id: str
    selection_id: str
    selection_store_uri: str
    manifest: SelectionManifest
    selection_artifact_identity: str

    def __post_init__(self) -> None:
        if not self.snapshot_id or not self.selection_id or not self.selection_artifact_identity:
            raise ValueError("Selection Pool identity must not be empty")


@dataclass(frozen=True, slots=True)
class SelectionRef:
    snapshot_id: str
    selection_id: str
    prepared_store_uri: str
    selection_store_uri: str
    manifest: SelectionManifest
    selection_artifact_identity: str
    prepared_workload_identity: str

    def __post_init__(self) -> None:
        if not self.snapshot_id or not self.selection_id:
            raise ValueError("Selection identity must not be empty")
        if not self.selection_artifact_identity or not self.prepared_workload_identity:
            raise ValueError("Selection dependency identities must not be empty")


@dataclass(frozen=True, slots=True)
class FeedPlan:
    rank_start: int = 0
    rank_count: int | None = None
    cycle: bool = False
    cycle_limit: int | None = None
    max_units: int = 256
    max_bytes: int = 64 * 1024 * 1024
    max_output_tokens_override: int | None = None
    media_max_item_bytes: int = 32 * 1024 * 1024
    media_max_aggregate_bytes: int = 256 * 1024 * 1024
    media_max_items: int = 4096
    media_max_items_per_request: int = 32

    def __post_init__(self) -> None:
        if self.rank_start < 0 or (self.rank_count is not None and self.rank_count < 0):
            raise ValueError("feed rank range must not be negative")
        if self.cycle_limit is not None and (not self.cycle or self.cycle_limit < 0):
            raise ValueError("feed cycle limit requires cycle and must not be negative")
        if min(self.max_units, self.max_bytes) <= 0:
            raise ValueError("feed bounds must be positive")
        if self.max_output_tokens_override is not None and self.max_output_tokens_override <= 0:
            raise ValueError("feed max output token override must be positive")
        if min(
            self.media_max_item_bytes,
            self.media_max_aggregate_bytes,
            self.media_max_items,
            self.media_max_items_per_request,
        ) <= 0:
            raise ValueError("feed media bounds must be positive")
        if self.media_max_item_bytes > self.media_max_aggregate_bytes:
            raise ValueError("feed media item bound exceeds aggregate bound")
        if self.media_max_items_per_request > self.media_max_items:
            raise ValueError("feed per-request media count exceeds aggregate count")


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
