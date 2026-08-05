from __future__ import annotations

import os
from fractions import Fraction
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    NonNegativeFloat,
    NonNegativeInt,
    PositiveFloat,
    PositiveInt,
    SecretStr,
    StrictFloat,
    StrictInt,
    TypeAdapter,
    field_validator,
    model_validator,
)
from perf_benchmark.core.adaptive_budget import calculate_adaptive_budget, ceil_fraction
from perf_benchmark.core.models import (
    ArrivalKind,
    CachePolicy,
    CriteriaLogic,
    ExhaustionPolicy,
    MetricName,
    ReadyDispatch,
    SamplingGroupField,
    SearchMethod,
    SessionErrorAction,
    SweepMode,
    ThinkTimeDistribution,
    TrialDataPolicy,
)
from perf_benchmark.core.memory import mb_to_bytes
from perf_benchmark.redaction import redact_mapping


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


StrictPositiveMB = Annotated[StrictInt, Field(gt=0)] | Annotated[StrictFloat, Field(gt=0)]
_MB_ADAPTER = TypeAdapter(StrictPositiveMB)


class MetadataConfig(StrictModel):
    cpu: str | None = "unknown"
    gpu: str | None = "unknown"
    gpu_count: NonNegativeInt | None = 0
    replica_count: PositiveInt | None = 1
    engine: str | None = "unknown"
    engine_params: str | dict[str, Any] | None = "{}"
    software_info: str | dict[str, Any] | None = None
    hardware_info: str | dict[str, Any] | None = None


class WorkloadConfigBase(StrictModel):
    drain_timeout_s: PositiveFloat = 60


class ProtocolPluginConfigBase(StrictModel):
    endpoint: str
    stream: bool = True
    timeout_s: PositiveFloat = 6 * 60 * 60

    @field_validator("endpoint")
    @classmethod
    def validate_endpoint(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("target.protocol.endpoint must not be empty")
        return value


class OpenAIChatProtocolPluginConfig(ProtocolPluginConfigBase):
    kind: Literal["openai-chat"] = "openai-chat"
    endpoint: str = "/v1/chat/completions"


class OpenAIResponsesProtocolPluginConfig(ProtocolPluginConfigBase):
    kind: Literal["openai-responses"] = "openai-responses"
    endpoint: str = "/v1/responses"


class KtsProtocolPluginConfig(ProtocolPluginConfigBase):
    kind: Literal["kts"] = "kts"
    endpoint: str = "/v1/chat/completions"


class MistralChatProtocolPluginConfig(ProtocolPluginConfigBase):
    kind: Literal["mistral-chat"] = "mistral-chat"
    endpoint: str = "/v1/chat/completions"


class OpenAIMultimodalProtocolPluginConfig(ProtocolPluginConfigBase):
    kind: Literal["openai-multimodal"] = "openai-multimodal"
    endpoint: str = "/v1/chat/completions"


class MindIEProtocolPluginConfig(ProtocolPluginConfigBase):
    kind: Literal["mindie"] = "mindie"
    endpoint: str = "/v1/chat/completions"


class OpenAICompletionsProtocolPluginConfig(ProtocolPluginConfigBase):
    kind: Literal["openai-completions"] = "openai-completions"
    endpoint: str = "/v1/completions"


class OpenAIEmbeddingsProtocolPluginConfig(ProtocolPluginConfigBase):
    kind: Literal["openai-embeddings"] = "openai-embeddings"
    endpoint: str = "/v1/embeddings"
    stream: Literal[False] = False


class OpenAIRerankProtocolPluginConfig(ProtocolPluginConfigBase):
    kind: Literal["openai-rerank"] = "openai-rerank"
    endpoint: str = "/v1/rerank"
    stream: Literal[False] = False


class OpenAIAudioProtocolPluginConfig(ProtocolPluginConfigBase):
    kind: Literal["openai-audio"] = "openai-audio"
    endpoint: str = "/v1/audio/transcriptions"


ProtocolPluginConfig = Annotated[
    OpenAIChatProtocolPluginConfig
    | OpenAIResponsesProtocolPluginConfig
    | KtsProtocolPluginConfig
    | MistralChatProtocolPluginConfig
    | OpenAIMultimodalProtocolPluginConfig
    | MindIEProtocolPluginConfig
    | OpenAICompletionsProtocolPluginConfig
    | OpenAIEmbeddingsProtocolPluginConfig
    | OpenAIRerankProtocolPluginConfig
    | OpenAIAudioProtocolPluginConfig,
    Field(discriminator="kind"),
]


class RequestHeadersMiddlewarePluginConfig(StrictModel):
    kind: Literal["request-headers"] = "request-headers"


class TimeoutMiddlewarePluginConfig(StrictModel):
    kind: Literal["timeout"] = "timeout"


RequestMiddlewarePluginConfig = Annotated[
    RequestHeadersMiddlewarePluginConfig | TimeoutMiddlewarePluginConfig,
    Field(discriminator="kind"),
]


class FirstOutputObserverPluginConfig(StrictModel):
    kind: Literal["first-output"] = "first-output"


ResponseObserverPluginConfig = Annotated[
    FirstOutputObserverPluginConfig,
    Field(discriminator="kind"),
]


class PrometheusCountersDiagnosticsConfig(StrictModel):
    kind: Literal["prometheus-counters"] = "prometheus-counters"
    path: str = Field("/metrics", pattern=r"^/[^?#]*$")
    metric_names: tuple[Annotated[str, Field(min_length=1)], ...] = Field(min_length=1)
    on_unavailable: Literal["warn", "error"] = "warn"
    max_response_mb: PositiveInt = 8


class TargetConfig(StrictModel):
    base_url: str
    model: str = ""
    protocol: ProtocolPluginConfig = Field(default_factory=OpenAIChatProtocolPluginConfig)
    middlewares: tuple[RequestMiddlewarePluginConfig, ...] = Field(
        default_factory=lambda: (
            RequestHeadersMiddlewarePluginConfig(),
            TimeoutMiddlewarePluginConfig(),
        )
    )
    observers: tuple[ResponseObserverPluginConfig, ...] = Field(
        default_factory=lambda: (FirstOutputObserverPluginConfig(),)
    )
    server_diagnostics: tuple[PrometheusCountersDiagnosticsConfig, ...] = ()
    api_key: SecretStr = SecretStr("")
    extra_headers: dict[str, str] = Field(default_factory=dict)
    extra_body: dict[str, Any] = Field(default_factory=dict)

class LocalTokenizerConfig(StrictModel):
    kind: Literal["local"] = "local"
    path: Path
    trust_remote_code: bool = False
    fingerprint: str = ""
    source_model: str | None = None
    source_revision: str | None = None
    match_confidence: Literal["explicit", "verified", "unverified"] = "explicit"


class AutoTokenizerConfig(StrictModel):
    kind: Literal["auto"] = "auto"
    on_unmatched: Literal["error", "warn"] = "error"
    # Remote resolution is intentionally revision-pinned. A missing revision keeps
    # legacy offline/bundled behavior and avoids silently tracking a moving branch.
    revision: str | None = Field(default=None, min_length=1)
    hub_priority: tuple[Literal["modelscope", "huggingface"], ...] = (
        "modelscope",
        "huggingface",
    )
    cache_dir: Path | None = None
    trust_remote_code: bool = False

    @field_validator("hub_priority")
    @classmethod
    def validate_hub_priority(cls, value):
        if not value or len(set(value)) != len(value):
            raise ValueError("tokenizer hub_priority must contain each hub at most once")
        return value


TokenizerConfig = Annotated[
    LocalTokenizerConfig | AutoTokenizerConfig,
    Field(discriminator="kind"),
]


class HuggingFaceSourceConfig(StrictModel):
    dataset: str = Field(min_length=1)
    split: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    subset: str | None = Field(default=None, min_length=1)
    hub_priority: tuple[Literal["modelscope", "huggingface"], ...] = (
        "modelscope",
        "huggingface",
    )
    cache_dir: Path | None = None

    @field_validator("hub_priority")
    @classmethod
    def validate_hub_priority(cls, value):
        if not value or len(set(value)) != len(value):
            raise ValueError("dataset hub_priority must contain each hub at most once")
        return value


class DatasetReaderPluginConfig(StrictModel):
    kind: Literal[
        "json",
        "jsonl",
        "json-array",
        "directory",
        "csv",
        "xlsx",
        "parquet",
        "arrow",
        "huggingface",
        "synthetic-token",
        "production-trace",
    ]


class RecordAdapterPluginConfig(StrictModel):
    kind: Literal[
        "openai-messages",
        "openai-completions",
        "openai-embeddings",
        "openai-rerank",
        "openai-audio",
        "alpaca",
        "gsm8k",
        "humaneval",
        "longalpaca",
        "longbench_v1",
        "mbpp",
        "math500",
        "openqa",
        "sharegpt-single",
        "sharegpt-multi",
        "mt-bench",
        "loogle",
        "openai-conversation",
        "production-trace",
    ]


class WorkloadBuilderPluginConfig(StrictModel):
    kind: Literal["independent-request", "conversation-trace"]


class FixedOutputTokensTransformPluginConfig(StrictModel):
    kind: Literal["fixed-output-tokens"] = "fixed-output-tokens"
    output_tokens: PositiveInt


DatasetTransformPluginConfig = Annotated[
    FixedOutputTokensTransformPluginConfig,
    Field(discriminator="kind"),
]


class DatasetConfig(StrictModel):
    path: Path | None = None
    reader: DatasetReaderPluginConfig | None = None
    adapter: RecordAdapterPluginConfig
    transforms: tuple[DatasetTransformPluginConfig, ...] = ()
    builder: WorkloadBuilderPluginConfig | None = None
    huggingface: HuggingFaceSourceConfig | None = None
    tokenizer: TokenizerConfig | None = None
    shared_prefix: bool = False
    allow_user_key_fallback: bool = False
    idle_gap_seconds: NonNegativeFloat | None = None
    work_dir: Path
    memory_budget_mb: PositiveInt = 512
    ingest_batch_rows: PositiveInt = 500
    ingest_batch_bytes: PositiveInt = 32 * 1024 * 1024
    prefetch_units: PositiveInt = 256
    prefetch_mb: StrictPositiveMB = Field(default=64, title="Prefetch MB", frozen=True)
    cache_policy: CachePolicy = CachePolicy.REUSE
    cache_ttl_hours: PositiveInt = 168
    max_work_db_bytes: PositiveInt | None = None
    trace_body_allowlist: tuple[str, ...] = ()
    trace_header_allowlist: tuple[str, ...] = ()
    trace_max_record_bytes: PositiveInt = 1024 * 1024
    trace_hmac_key: SecretStr = SecretStr("")

    def model_copy(self, *, update=None, deep=False):
        result = super().model_copy(update=update, deep=deep)
        if update and "prefetch_mb" in update:
            object.__setattr__(
                result, "prefetch_mb", _MB_ADAPTER.validate_python(update["prefetch_mb"])
            )
            mb_to_bytes(result.prefetch_mb, "prefetch_mb")
        return result

    @model_validator(mode="after")
    def validate_runtime_bounds(self):
        reader_kind = None if self.reader is None else self.reader.kind
        if self.huggingface is not None and reader_kind not in {None, "huggingface"}:
            raise ValueError("dataset.huggingface requires dataset.reader.kind='huggingface'")
        if self.path is None and self.huggingface is None:
            raise ValueError("dataset.path is required unless HuggingFace source fields are set")
        if self.path is not None and self.huggingface is not None:
            raise ValueError("configure HuggingFace inline fields or dataset.path, not both")
        prefetch_bytes = mb_to_bytes(self.prefetch_mb, "prefetch_mb")
        budget_bytes, sqlite_cache_bytes = (
            self.memory_budget_mb * 1024 * 1024,
            max(4 * 1024 * 1024, self.memory_budget_mb * 1024 * 1024 // 4),
        )
        if self.ingest_batch_bytes + prefetch_bytes + sqlite_cache_bytes > budget_bytes:
            raise ValueError(
                "ingest, prefetch and SQLite cache limits exceed dataset memory budget"
            )
        if self.idle_gap_seconds is not None and not self.allow_user_key_fallback:
            raise ValueError("idle_gap_seconds requires user-key fallback to be enabled")
        trace = self.adapter.kind == "production-trace"
        if trace and reader_kind not in {None, "production-trace"}:
            raise ValueError(
                "production-trace adapter requires dataset.reader.kind='production-trace' "
                "so max_record_bytes cannot be bypassed"
            )
        if not trace and (self.trace_body_allowlist or self.trace_header_allowlist):
            raise ValueError("trace allowlists require adapter.kind='production-trace'")
        if trace and not self.trace_hmac_key.get_secret_value():
            raise ValueError("production-trace requires dataset.trace_hmac_key")
        if len({item.lower() for item in self.trace_header_allowlist}) != len(
            self.trace_header_allowlist
        ):
            raise ValueError("trace_header_allowlist is case-insensitively unique")
        return self


class AllSelectorPluginConfig(StrictModel):
    kind: Literal["all"] = "all"


class InputTokenRangeSelectorPluginConfig(StrictModel):
    kind: Literal["input-token-range"] = "input-token-range"
    minimum: NonNegativeInt | None = None
    maximum: PositiveInt | None = None

    @model_validator(mode="after")
    def validate_range(self):
        if self.minimum is None and self.maximum is None:
            raise ValueError("input-token-range requires minimum or maximum")
        if (
            self.minimum is not None
            and self.maximum is not None
            and self.minimum > self.maximum
        ):
            raise ValueError("input token minimum must not exceed maximum")
        return self


class FirstSelectorPluginConfig(StrictModel):
    kind: Literal["first"] = "first"
    limit: PositiveInt


class HistoricalEarliestSelectorPluginConfig(StrictModel):
    kind: Literal["historical-earliest"] = "historical-earliest"
    limit: PositiveInt


class StableRandomSelectorPluginConfig(StrictModel):
    kind: Literal["stable-random"] = "stable-random"
    seed: int


class PerGroupQuotaSelectorPluginConfig(StrictModel):
    kind: Literal["per-group-quota"] = "per-group-quota"
    per_group_count: PositiveInt
    group_field: SamplingGroupField
    seed: int


SelectorPluginConfig = Annotated[
    AllSelectorPluginConfig
    | InputTokenRangeSelectorPluginConfig
    | FirstSelectorPluginConfig
    | HistoricalEarliestSelectorPluginConfig
    | StableRandomSelectorPluginConfig
    | PerGroupQuotaSelectorPluginConfig,
    Field(discriminator="kind"),
]


class PreserveOrdererPluginConfig(StrictModel):
    kind: Literal["preserve"] = "preserve"


class HistoricalStartTimeOrdererPluginConfig(StrictModel):
    kind: Literal["historical-start-time"] = "historical-start-time"


class StableRandomOrdererPluginConfig(StrictModel):
    kind: Literal["stable-random"] = "stable-random"
    seed: int


class HistoricalStartTimeOrderKeyPluginConfig(StrictModel):
    kind: Literal["historical-start-time"] = "historical-start-time"
    direction: Literal["ascending", "descending"] = "ascending"


class StableRandomOrderKeyPluginConfig(StrictModel):
    kind: Literal["stable-random"] = "stable-random"
    seed: int


OrdererKeyPluginConfig = Annotated[
    HistoricalStartTimeOrderKeyPluginConfig | StableRandomOrderKeyPluginConfig,
    Field(discriminator="kind"),
]


class CompositeOrdererPluginConfig(StrictModel):
    kind: Literal["composite"] = "composite"
    keys: tuple[OrdererKeyPluginConfig, ...] = Field(min_length=1)


OrdererPluginConfig = Annotated[
    PreserveOrdererPluginConfig
    | HistoricalStartTimeOrdererPluginConfig
    | StableRandomOrdererPluginConfig
    | CompositeOrdererPluginConfig,
    Field(discriminator="kind"),
]


class SelectionConfigModel(StrictModel):
    measured_count: PositiveInt | Literal["all"] | None = None
    measured_count_multiplier: PositiveInt | None = None
    measured_allocation: TrialDataPolicy = TrialDataPolicy.DISJOINT
    selectors: tuple[SelectorPluginConfig, ...] = ()
    orderer: OrdererPluginConfig = Field(default_factory=PreserveOrdererPluginConfig)

    @model_validator(mode="after")
    def validate_measured_quantity(self):
        if self.measured_count is not None and self.measured_count_multiplier is not None:
            raise ValueError(
                "selection.measured_count and selection.measured_count_multiplier are mutually exclusive"
            )
        return self

    @property
    def effective_measured_count(self) -> PositiveInt | Literal["all"]:
        return self.measured_count if self.measured_count is not None else "all"


class FixedConcurrencyConfig(WorkloadConfigBase):
    kind: Literal["fixed-concurrency"] = "fixed-concurrency"
    concurrency: PositiveInt
    duration_s: PositiveFloat | None = None
    on_exhaustion: ExhaustionPolicy = ExhaustionPolicy.STOP

    @model_validator(mode="after")
    def validate_cycle(self):
        if self.on_exhaustion is ExhaustionPolicy.CYCLE and self.duration_s is None:
            raise ValueError("cycle requires a finite duration")
        return self


class RequestRateConfig(WorkloadConfigBase):
    kind: Literal["request-rate"] = "request-rate"
    request_rate: PositiveFloat
    arrival: ArrivalKind = ArrivalKind.POISSON
    burstiness: PositiveFloat = 1.0
    seed: int = 2024
    max_in_flight_requests: PositiveInt
    duration_s: PositiveFloat | None = None


class HistoricalReplayConfig(WorkloadConfigBase):
    kind: Literal["historical-replay"] = "historical-replay"
    time_scale: PositiveFloat = 1.0
    max_in_flight_requests: PositiveInt


class ZeroThinkTimeConfig(StrictModel):
    kind: Literal["zero"] = "zero"


class FixedThinkTimeConfig(StrictModel):
    kind: Literal["fixed"] = "fixed"
    seconds: NonNegativeFloat


class DistributionThinkTimeConfig(StrictModel):
    kind: Literal["distribution"] = "distribution"
    distribution: ThinkTimeDistribution
    mean_seconds: PositiveFloat
    stddev_seconds: NonNegativeFloat | None = None
    minimum_seconds: NonNegativeFloat = 0
    maximum_seconds: PositiveFloat | None = None
    seed: int = 2024

    @model_validator(mode="after")
    def validate_parameters(self):
        if (
            self.distribution
            in {
                ThinkTimeDistribution.UNIFORM,
                ThinkTimeDistribution.LOGNORMAL,
            }
            and self.stddev_seconds is None
        ):
            raise ValueError(f"{self.distribution} requires stddev_seconds")
        if (
            self.distribution is ThinkTimeDistribution.EXPONENTIAL
            and self.stddev_seconds is not None
        ):
            raise ValueError("exponential derives its standard deviation from its mean")
        if (
            self.distribution is ThinkTimeDistribution.UNIFORM
            and self.mean_seconds < (3**0.5) * self.stddev_seconds
        ):
            raise ValueError("uniform parameters produce negative think time")
        if self.maximum_seconds is not None and self.maximum_seconds < self.minimum_seconds:
            raise ValueError("maximum_seconds must not be below minimum_seconds")
        return self


class RecordedCompletionGapThinkTimeConfig(StrictModel):
    kind: Literal["recorded-completion-gap"] = "recorded-completion-gap"


class ArrivalGapApproximationThinkTimeConfig(StrictModel):
    kind: Literal["arrival-gap-approximation"] = "arrival-gap-approximation"


ThinkTimeConfig = Annotated[
    ZeroThinkTimeConfig
    | FixedThinkTimeConfig
    | DistributionThinkTimeConfig
    | RecordedCompletionGapThinkTimeConfig
    | ArrivalGapApproximationThinkTimeConfig,
    Field(discriminator="kind"),
]


class RecordedContextConfig(StrictModel):
    kind: Literal["recorded"] = "recorded"


class AppendActualOutputContextConfig(StrictModel):
    kind: Literal["append-actual-output"] = "append-actual-output"
    max_mb: StrictPositiveMB = Field(default=64, title="Max MB", frozen=True)

    @model_validator(mode="after")
    def validate_exact_byte_bound(self):
        mb_to_bytes(self.max_mb, "max_mb")
        return self

    def model_copy(self, *, update=None, deep=False):
        result = super().model_copy(update=update, deep=deep)
        if update and "max_mb" in update:
            object.__setattr__(
                result, "max_mb", _MB_ADAPTER.validate_python(update["max_mb"])
            )
            mb_to_bytes(result.max_mb, "max_mb")
        return result


ContextConfig = Annotated[
    RecordedContextConfig | AppendActualOutputContextConfig,
    Field(discriminator="kind"),
]


class SessionWorkloadConfig(WorkloadConfigBase):
    context: ContextConfig = Field(default_factory=RecordedContextConfig)
    skip_first_turn: bool = False
    max_request_turns: PositiveInt | None = None
    error_policy: SessionErrorAction = SessionErrorAction.END_SESSION
    max_turn_retries: NonNegativeInt = 1


class FixedActiveSessionsConfig(SessionWorkloadConfig):
    kind: Literal["fixed-active-sessions"] = "fixed-active-sessions"
    active_sessions: PositiveInt
    max_in_flight_requests: PositiveInt
    think_time: ThinkTimeConfig
    duration_s: PositiveFloat | None = None


class WeightedReadyVsNewAdmissionConfig(StrictModel):
    kind: Literal["weighted-ready-vs-new"] = "weighted-ready-vs-new"
    ready_weight: PositiveFloat
    new_session_weight: PositiveFloat
    seed: int = 2024


class FixedSessionArrivalRateAdmissionConfig(StrictModel):
    kind: Literal["fixed-session-arrival-rate"] = "fixed-session-arrival-rate"
    session_rate: PositiveFloat
    arrival: ArrivalKind = ArrivalKind.POISSON
    burstiness: PositiveFloat = 1.0
    seed: int = 2024


class HistoricalSessionArrivalAdmissionConfig(StrictModel):
    kind: Literal["historical-session-arrival"] = "historical-session-arrival"
    time_scale: PositiveFloat = 1.0


SessionAdmissionConfig = Annotated[
    WeightedReadyVsNewAdmissionConfig
    | FixedSessionArrivalRateAdmissionConfig
    | HistoricalSessionArrivalAdmissionConfig,
    Field(discriminator="kind"),
]


class RequestMetricCriterionConfig(StrictModel):
    metric: Literal[
        MetricName.TTFT_MS,
        MetricName.E2E_MS,
        MetricName.TPOT_MS,
        MetricName.DECODE_THROUGHPUT,
    ]
    operator: Literal["<=", ">=", "<", ">"]
    threshold: NonNegativeFloat


class TrialMetricCriterionConfig(StrictModel):
    metric: Literal[
        "request_throughput",
        "output_token_throughput",
        "ttft_mean",
        "ttft_p50",
        "ttft_p90",
        "ttft_p95",
        "ttft_p99",
        "e2e_mean",
        "e2e_p50",
        "e2e_p90",
        "e2e_p95",
        "e2e_p99",
        "tpot_mean",
        "tpot_p50",
        "tpot_p90",
        "tpot_p95",
        "tpot_p99",
        "decode_throughput_mean",
        "decode_throughput_p50",
        "decode_throughput_p90",
        "decode_throughput_p95",
        "decode_throughput_p99",
    ]
    operator: Literal["<=", ">=", "<", ">"]
    threshold: NonNegativeFloat


class OccupancyWindowConfig(StrictModel):
    kind: Literal["occupancy_v1"] = "occupancy_v1"
    min_occupancy_ratio: float = Field(default=0.9, gt=0, le=1)
    min_duration_s: PositiveFloat = 1.0
    fallback: Literal["unavailable"] = "unavailable"


class ClientHealthConfig(StrictModel):
    kind: Literal["client_health_v1"] = "client_health_v1"
    max_event_loop_lag_ms: NonNegativeFloat | None = None
    max_dispatch_lag_ms: NonNegativeFloat | None = None
    max_cpu_utilization: float | None = Field(default=None, gt=0, le=1)
    max_rss_utilization: float | None = Field(default=None, gt=0, le=1)
    max_result_queue_utilization: float | None = Field(default=None, gt=0, le=1)
    max_fd_utilization: float | None = Field(default=None, gt=0, le=1)
    max_connector_utilization: float | None = Field(default=None, gt=0, le=1)
    max_connection_acquisition_wait_ms: NonNegativeFloat | None = None
    max_feed_starvation_ms: NonNegativeFloat | None = None


class QualityConfig(StrictModel):
    goodput: tuple[RequestMetricCriterionConfig, ...] = ()
    sweep_guard: tuple[TrialMetricCriterionConfig, ...] = ()
    capacity: tuple[TrialMetricCriterionConfig, ...] = ()
    sweep_guard_logic: CriteriaLogic = CriteriaLogic.ALL
    capacity_logic: CriteriaLogic = CriteriaLogic.ALL
    steady: OccupancyWindowConfig = Field(default_factory=OccupancyWindowConfig)
    client_health: ClientHealthConfig = Field(default_factory=ClientHealthConfig)

    @model_validator(mode="after")
    def validate_unique_metrics(self):
        for name, criteria in (
            ("goodput", self.goodput),
            ("sweep_guard", self.sweep_guard),
            ("capacity", self.capacity),
        ):
            metrics = [item.metric for item in criteria]
            if len(metrics) != len(set(metrics)):
                raise ValueError(f"duplicate {name} criterion metric")
        return self


class SessionRequestRateConfig(SessionWorkloadConfig):
    kind: Literal["session-request-rate"] = "session-request-rate"
    request_rate: PositiveFloat
    arrival: ArrivalKind = ArrivalKind.POISSON
    burstiness: PositiveFloat = 1.0
    seed: int = 2024
    max_active_sessions: PositiveInt
    max_in_flight_requests: PositiveInt
    think_time: ThinkTimeConfig
    session_admission: SessionAdmissionConfig
    ready_dispatch: ReadyDispatch = ReadyDispatch.ROUND_ROBIN


WorkloadConfig = Annotated[
    FixedConcurrencyConfig
    | RequestRateConfig
    | HistoricalReplayConfig
    | FixedActiveSessionsConfig
    | SessionRequestRateConfig,
    Field(discriminator="kind"),
]


class SingleTrialPlannerPluginConfig(StrictModel):
    kind: Literal["single"] = "single"


class SweepTrialPlannerPluginConfig(StrictModel):
    kind: Literal["sweep"] = "sweep"
    mode: SweepMode = SweepMode.FIXED
    concurrencies: tuple[PositiveInt, ...] = Field(min_length=1)
    length_pairs: tuple[tuple[PositiveInt, PositiveInt], ...] = ()
    search_method: SearchMethod = SearchMethod.BINARY
    concurrency_tolerance: PositiveInt = 1
    threshold_tolerance_pct: float = Field(default=5, ge=0, le=100)
    repetitions: PositiveInt = 3
    min_valid_repetitions: PositiveInt = 3
    repetition_allocation: Literal["same_selection", "disjoint_selection"] = "same_selection"

    @model_validator(mode="after")
    def validate_matrix(self):
        if len(set(self.concurrencies)) != len(self.concurrencies):
            raise ValueError("trials.concurrencies must be unique")
        if len(set(self.length_pairs)) != len(self.length_pairs):
            raise ValueError("trials.length_pairs must be unique")
        if self.mode is SweepMode.ADAPTIVE and self.length_pairs:
            raise ValueError("adaptive Sweep cannot configure trials.length_pairs")
        if self.mode is SweepMode.ADAPTIVE and any(
            left >= right for left, right in zip(self.concurrencies, self.concurrencies[1:])
        ):
            raise ValueError("adaptive trials.concurrencies must be strictly increasing")
        if self.min_valid_repetitions > self.repetitions:
            raise ValueError("trials.min_valid_repetitions cannot exceed trials.repetitions")
        return self


TrialPlannerPluginConfig = Annotated[
    SingleTrialPlannerPluginConfig | SweepTrialPlannerPluginConfig,
    Field(discriminator="kind"),
]


class DisabledWarmupPluginConfig(StrictModel):
    kind: Literal["disabled"] = "disabled"


class RequestCountWarmupPluginConfig(StrictModel):
    kind: Literal["request-count"] = "request-count"
    count: PositiveInt = 1
    concurrency: PositiveInt = 1


class RequestRatioWarmupPluginConfig(StrictModel):
    kind: Literal["request-ratio"] = "request-ratio"
    ratio: PositiveFloat = Field(le=1)
    concurrency: PositiveInt = 1


class FirstTurnWarmupPluginConfig(StrictModel):
    kind: Literal["first-turn"] = "first-turn"
    count: PositiveInt = 1
    concurrency: PositiveInt = 1


WarmupPlannerPluginConfig = Annotated[
    DisabledWarmupPluginConfig
    | RequestCountWarmupPluginConfig
    | RequestRatioWarmupPluginConfig
    | FirstTurnWarmupPluginConfig,
    Field(discriminator="kind"),
]


class RemoteSyncConfig(StrictModel):
    host: str = Field(
        default_factory=lambda: os.getenv("PERF_MYSQL_HOST", "10.57.2.144"),
        min_length=1,
    )
    port: PositiveInt = Field(default_factory=lambda: int(os.getenv("PERF_MYSQL_PORT", "33066")))
    user: str = Field(default_factory=lambda: os.getenv("PERF_MYSQL_USER", "root"), min_length=1)
    password: SecretStr = Field(
        default_factory=lambda: SecretStr(os.getenv("PERF_MYSQL_PASSWORD", ""))
    )
    database: str = Field(
        default_factory=lambda: os.getenv("PERF_MYSQL_DB", "aicp_perf_test"),
        min_length=1,
    )
    connect_timeout_s: PositiveFloat = 5.0


class ConsoleReporterPluginConfig(StrictModel):
    kind: Literal["console"] = "console"


ReporterPluginConfig = Annotated[
    ConsoleReporterPluginConfig,
    Field(discriminator="kind"),
]


class HtmlExporterPluginConfig(StrictModel):
    kind: Literal["html"] = "html"
    output: Path


class CsvExporterPluginConfig(StrictModel):
    kind: Literal["csv"] = "csv"
    output: Path


class XlsxExporterPluginConfig(StrictModel):
    kind: Literal["xlsx"] = "xlsx"
    output: Path


ExporterPluginConfig = Annotated[
    HtmlExporterPluginConfig | CsvExporterPluginConfig | XlsxExporterPluginConfig,
    Field(discriminator="kind"),
]


class MySqlResultSinkPluginConfig(RemoteSyncConfig):
    kind: Literal["mysql"] = "mysql"


ResultSinkPluginConfig = Annotated[
    MySqlResultSinkPluginConfig,
    Field(discriminator="kind"),
]


class ResultsConfig(StrictModel):
    database: Path
    queue_size: PositiveInt = 1000
    batch_size: PositiveInt = 200
    flush_interval_s: PositiveFloat = 0.2
    reporters: tuple[ReporterPluginConfig, ...] = Field(
        default_factory=lambda: (ConsoleReporterPluginConfig(),)
    )
    exporters: tuple[ExporterPluginConfig, ...] = ()
    sinks: tuple[ResultSinkPluginConfig, ...] = ()

    @property
    def remote_enabled(self) -> bool:
        return self.configured_mysql_sink is not None

    @property
    def configured_mysql_sink(self) -> MySqlResultSinkPluginConfig | None:
        return next((item for item in self.sinks if item.kind == "mysql"), None)

    @model_validator(mode="after")
    def validate_destinations(self):
        if len({item.kind for item in self.sinks}) != len(self.sinks):
            raise ValueError("results.sinks cannot bind the same Result Sink Plugin twice")
        return self

    def redacted_dict(self) -> dict[str, Any]:
        return redact_mapping(self.model_dump(mode="json"))


class EffectiveConfig(StrictModel):
    metadata: MetadataConfig = Field(default_factory=MetadataConfig)
    target: TargetConfig
    dataset: DatasetConfig
    selection: SelectionConfigModel = Field(default_factory=SelectionConfigModel)
    workload: WorkloadConfig
    trials: TrialPlannerPluginConfig = Field(default_factory=SingleTrialPlannerPluginConfig)
    warmup: WarmupPlannerPluginConfig | None = None
    quality: QualityConfig = Field(default_factory=QualityConfig)
    results: ResultsConfig

    @model_validator(mode="before")
    @classmethod
    def reject_removed_contract(cls, value):
        if not isinstance(value, dict):
            return value
        replacements = {
            "sampling": "selection",
            "sweep": "trials",
            "output": "results",
        }
        for removed, replacement in replacements.items():
            if removed in value:
                raise ValueError(
                    f"removed config path {removed!r}; use {replacement!r} with Slot/Plugin config"
                )
        return value

    @model_validator(mode="after")
    def validate_unit_kind(self):
        if (
            isinstance(self.trials, SingleTrialPlannerPluginConfig)
            and self.selection.measured_count_multiplier is not None
        ):
            raise ValueError(
                "selection.measured_count_multiplier is invalid when trials.kind='single'; "
                "configure selection.measured_count instead"
            )
        if isinstance(self.trials, SweepTrialPlannerPluginConfig) and not isinstance(
            self.workload, FixedConcurrencyConfig
        ):
            raise ValueError("trials.kind='sweep' requires fixed-concurrency workload")
        if self.trials.kind == "sweep" and self.trials.mode == "adaptive":
            if not self.quality.capacity:
                raise ValueError("adaptive Sweep requires quality.capacity criteria")
            if self.selection.measured_count_multiplier is None:
                raise ValueError(
                    "adaptive Sweep requires selection.measured_count_multiplier"
                )
        if (
            isinstance(self.trials, SweepTrialPlannerPluginConfig)
            and len(self.trials.concurrencies) * max(len(self.trials.length_pairs), 1) > 1
            and self.selection.measured_count_multiplier is None
            and self.selection.effective_measured_count == "all"
            and self.selection.measured_allocation is TrialDataPolicy.DISJOINT
        ):
            raise ValueError(
                "selection.measured_count='all' with selection.measured_allocation='disjoint' "
                "is invalid for a multi-Trial Sweep; configure selection.measured_count or "
                "selection.measured_count_multiplier"
            )
        session_workload = isinstance(
            self.workload,
            (
                FixedActiveSessionsConfig,
                SessionRequestRateConfig,
            ),
        )
        if self.warmup is not None:
            if self.warmup.kind == "first-turn" and not session_workload:
                raise ValueError("warmup.kind='first-turn' requires a Session workload")
            if self.warmup.kind in {"request-count", "request-ratio"} and session_workload:
                raise ValueError("request warmup requires an independent-request workload")
        if not session_workload and (
            self.dataset.allow_user_key_fallback or self.dataset.idle_gap_seconds is not None
        ):
            raise ValueError("conversation grouping options require a session workload")
        self._validate_static_selector_capacity(session_workload)
        return self

    def _validate_static_selector_capacity(self, session_workload: bool) -> None:
        warmup = self.warmup or (
            FirstTurnWarmupPluginConfig() if session_workload else RequestCountWarmupPluginConfig()
        )
        if (
            isinstance(self.trials, SweepTrialPlannerPluginConfig)
            and self.trials.mode is SweepMode.ADAPTIVE
        ):
            budget = calculate_adaptive_budget(
                concurrencies=self.trials.concurrencies,
                search_method=self.trials.search_method,
                concurrency_tolerance=self.trials.concurrency_tolerance,
                measured_count_multiplier=self.selection.measured_count_multiplier,
                measured_allocation=self.selection.measured_allocation,
                warmup_kind=warmup.kind,
                warmup_count=getattr(warmup, "count", 0),
                warmup_ratio=getattr(warmup, "ratio", None),
            )
            warmup_reserved, measured_reserved = budget.warmup_reserved, budget.measured_reserved
        else:
            concurrencies = getattr(self.trials, "concurrencies", (1,))
            inputs = [pair[0] for pair in getattr(self.trials, "length_pairs", ())]
            groups = max((inputs.count(item) for item in inputs), default=1)
            trial_count = len(concurrencies) * groups
            if self.selection.measured_count_multiplier is not None:
                measured = tuple(
                    value * self.selection.measured_count_multiplier for value in concurrencies
                ) * groups
            elif isinstance(self.selection.measured_count, int):
                measured = (self.selection.measured_count,) * trial_count
            else:
                return
            if warmup.kind == "disabled":
                warmup_reserved = 0
            elif warmup.kind in {"request-count", "first-turn"}:
                warmup_reserved = warmup.count * trial_count
            else:
                warmup_reserved = sum(
                    ceil_fraction(count, Fraction(str(warmup.ratio))) for count in measured
                )
            measured_reserved = (
                max(measured)
                if self.selection.measured_allocation is TrialDataPolicy.REUSE
                else sum(measured)
            )
        required = warmup_reserved + measured_reserved
        for index, selector in enumerate(self.selection.selectors):
            limit = getattr(selector, "limit", None)
            if limit is not None and limit < required:
                raise ValueError(
                    f"selection.selectors[{index}].limit={limit} cannot satisfy "
                    f"required_units={required} (warmup={warmup_reserved}, "
                    f"measured={measured_reserved}); increase the limit, reduce warmup, "
                    "or reduce measured quantity"
                )

    def redacted_dict(self) -> dict[str, Any]:
        return redact_mapping(self.model_dump(mode="json"))
