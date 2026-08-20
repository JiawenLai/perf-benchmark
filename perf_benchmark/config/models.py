from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Annotated, Any, Literal, Mapping

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    NonNegativeFloat,
    NonNegativeInt,
    PositiveFloat,
    PositiveInt,
    RootModel,
    PrivateAttr,
    StrictFloat,
    StrictInt,
    StrictStr,
    TypeAdapter,
    field_serializer,
    field_validator,
    model_validator,
)
from perf_benchmark.core.models import (
    ArrivalKind,
    CachePolicy,
    ExhaustionPolicy,
)
from perf_benchmark.core.memory import mb_to_bytes
from perf_benchmark.datasets import selection_config as _selection_config
from perf_benchmark.results import quality_config as _quality_config
from perf_benchmark.scheduling.models import (
    ContextConfig,
    RecordedContextConfig,
    SessionAdmissionConfig,
    ThinkTimeConfig,
)
from perf_benchmark.core.models import ReadyDispatch, SessionErrorAction


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


StrictPositiveMB = Annotated[StrictInt, Field(gt=0)] | Annotated[StrictFloat, Field(gt=0)]
_MB_ADAPTER = TypeAdapter(StrictPositiveMB)
ApiKeyWeight = Annotated[StrictInt, Field(gt=0)] | Annotated[StrictFloat, Field(gt=0)]


class MetadataConfig(StrictModel):
    cpu: str | None = "unknown"
    gpu: str | None = "unknown"
    gpu_count: NonNegativeInt | None = 0
    replica_count: PositiveInt | None = 1
    engine: str | None = "unknown"
    engine_params: str | dict[str, Any] | None = "{}"
    software_info: str | dict[str, Any] | None = None
    hardware_info: str | dict[str, Any] | None = None


class ProtocolPluginConfigBase(StrictModel):
    endpoint: str
    stream: bool = True
    timeout_s: PositiveFloat = 6 * 60 * 60
    api_key_strategy: Literal["round-robin", "random"] = "round-robin"
    api_key_weights: tuple[ApiKeyWeight, ...] | None = None

    @field_validator("endpoint")
    @classmethod
    def validate_endpoint(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("target.protocol.endpoint must not be empty")
        return value

    @field_validator("api_key_weights")
    @classmethod
    def validate_api_key_weights(
        cls, value: tuple[int | float, ...] | None
    ) -> tuple[int | float, ...] | None:
        if value is not None and any(not math.isfinite(weight) for weight in value):
            raise ValueError("api_key_weights must contain only finite numbers")
        return value

    @model_validator(mode="after")
    def validate_api_key_policy(self):
        if self.api_key_strategy != "random" and self.api_key_weights is not None:
            raise ValueError("api_key_weights may be configured only for random selection")
        return self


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
    extra_headers: dict[str, str] = Field(default_factory=dict)
    extra_body: dict[str, Any] = Field(default_factory=dict)

class LocalTokenizerConfig(StrictModel):
    path: Path
    trust_remote_code: bool = False
    source_model: str | None = None
    source_revision: str | None = None
    source_provider: Literal["local", "huggingface", "modelscope", "bundled"] = "local"
    match_confidence: Literal["explicit", "verified", "unverified"] = "explicit"
    backend_version: str = ""


TokenizerConfig = LocalTokenizerConfig


class ConstantIntegerDistribution(StrictModel):
    kind: Literal["constant"] = "constant"
    value: PositiveInt


class UniformIntegerDistribution(StrictModel):
    kind: Literal["uniform"] = "uniform"
    minimum: PositiveInt
    maximum: PositiveInt

    @model_validator(mode="after")
    def validate_bounds(self):
        if self.maximum < self.minimum:
            raise ValueError("distribution maximum must not be below minimum")
        return self


class NormalIntegerDistribution(UniformIntegerDistribution):
    kind: Literal["normal"] = "normal"
    mean: float
    standard_deviation: PositiveFloat


class LognormalIntegerDistribution(UniformIntegerDistribution):
    kind: Literal["lognormal"] = "lognormal"
    mean: float
    sigma: PositiveFloat


class PoissonIntegerDistribution(UniformIntegerDistribution):
    kind: Literal["poisson"] = "poisson"
    rate: PositiveFloat


class ZipfIntegerDistribution(UniformIntegerDistribution):
    kind: Literal["zipf"] = "zipf"
    alpha: PositiveFloat


class WeightedIntegerValue(StrictModel):
    value: PositiveInt
    weight: PositiveFloat


class WeightedIntegerDistribution(StrictModel):
    kind: Literal["weighted"] = "weighted"
    values: tuple[WeightedIntegerValue, ...]

    @field_validator("values")
    @classmethod
    def require_values(cls, value):
        if not value:
            raise ValueError("weighted distribution values must not be empty")
        return value


class BoundedMixtureIntegerDistribution(StrictModel):
    kind: Literal["mixture"] = "mixture"
    minimum: PositiveInt
    maximum: PositiveInt
    values: tuple[WeightedIntegerValue, ...] | None = None
    components: tuple[WeightedIntegerValue, ...] | None = None

    @model_validator(mode="after")
    def validate_bounds_and_values(self):
        if self.maximum < self.minimum:
            raise ValueError("distribution maximum must not be below minimum")
        values = self.values or self.components
        if not values:
            raise ValueError("mixture values must not be empty")
        object.__setattr__(self, "values", values)
        if any(item.value < self.minimum or item.value > self.maximum for item in values):
            raise ValueError("mixture values must fall within the configured bounds")
        return self


IntegerDistributionConfig = Annotated[
    ConstantIntegerDistribution
    | UniformIntegerDistribution
    | NormalIntegerDistribution
    | LognormalIntegerDistribution
    | PoissonIntegerDistribution
    | ZipfIntegerDistribution
    | WeightedIntegerDistribution
    | BoundedMixtureIntegerDistribution,
    Field(discriminator="kind"),
]


class SessionGenerationConfig(StrictModel):
    turns: IntegerDistributionConfig
    think_time_seconds: NonNegativeFloat = 0


class RandomGenerationBase(StrictModel):
    input_kind: Literal["chat", "completion", "embedding", "rerank"]
    count: PositiveInt
    input_tokens: IntegerDistributionConfig
    requested_output_tokens: IntegerDistributionConfig | None = None
    session: SessionGenerationConfig | None = None

    @model_validator(mode="after")
    def validate_output_control(self):
        generative = self.input_kind in {"chat", "completion"}
        if generative and self.requested_output_tokens is None:
            raise ValueError("chat and completion generation require requested_output_tokens")
        if not generative and self.requested_output_tokens is not None:
            raise ValueError("embedding and rerank generation forbid requested_output_tokens")
        return self


class TokenizerRandomGenerationConfig(RandomGenerationBase):
    kind: Literal["tokenizer-random"] = "tokenizer-random"


class TextTokenRandomGenerationConfig(RandomGenerationBase):
    kind: Literal["text-token-random"] = "text-token-random"


class EmpiricalRandomGenerationConfig(StrictModel):
    kind: Literal["empirical-random"] = "empirical-random"
    input_kind: Literal["chat", "completion", "embedding", "rerank"]
    count: PositiveInt
    sample_limit: Annotated[int, Field(gt=0, le=4096)] = 512
    max_turns: Annotated[int, Field(gt=0, le=128)] = 32


GenerationConfig = Annotated[
    TokenizerRandomGenerationConfig
    | TextTokenRandomGenerationConfig
    | EmpiricalRandomGenerationConfig,
    Field(discriminator="kind"),
]


class DatasetConfig(StrictModel):
    path: Path | None = None
    format: Literal["json", "jsonl", "csv", "xlsx", "parquet", "arrow"] | None = None
    generation: GenerationConfig | None = None
    profile: str | None = None
    profile_settings: dict[str, Any] = Field(default_factory=dict)
    tokenizer: TokenizerConfig | None = None
    work_dir: Path
    memory_budget_mb: PositiveInt = 512
    prefetch_units: PositiveInt = 256
    prefetch_mb: StrictPositiveMB = Field(default=64, title="Prefetch MB", frozen=True)
    cache_policy: CachePolicy = CachePolicy.REUSE
    media_max_item_bytes: PositiveInt = 32 * 1024 * 1024
    media_max_aggregate_bytes: PositiveInt = 256 * 1024 * 1024
    media_max_items: PositiveInt = 4096
    media_max_items_per_request: PositiveInt = 32

    @field_validator("profile")
    @classmethod
    def reject_automatic_profile(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("dataset.profile must not be empty")
        if value == "auto":
            raise ValueError("automatic Profile resolution is retired; configure dataset.profile")
        return value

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
        if self.path is None and self.generation is None:
            raise ValueError(
                "dataset.path is required unless source-free generation is configured"
            )
        if self.generation is not None:
            source_free = isinstance(self.generation, TokenizerRandomGenerationConfig)
            if source_free and self.path is not None:
                raise ValueError("tokenizer-random forbids dataset.path")
            if source_free and self.format is not None:
                raise ValueError("tokenizer-random forbids dataset.format")
            if source_free and (self.profile is not None or self.profile_settings):
                raise ValueError("tokenizer-random forbids Profile bindings")
            if not source_free and self.path is None:
                raise ValueError(f"{self.generation.kind} generation requires dataset.path")
            if not source_free and self.profile is None:
                raise ValueError("dataset.profile is required for source-backed generation")
        elif self.path is not None and self.profile is None:
            raise ValueError("dataset.profile is required for source-backed preparation")
        prefetch_bytes = mb_to_bytes(self.prefetch_mb, "prefetch_mb")
        budget_bytes, sqlite_cache_bytes = (
            self.memory_budget_mb * 1024 * 1024,
            max(4 * 1024 * 1024, self.memory_budget_mb * 1024 * 1024 // 4),
        )
        if prefetch_bytes + sqlite_cache_bytes > budget_bytes:
            raise ValueError(
                "prefetch and SQLite cache limits exceed dataset memory budget"
            )
        if self.media_max_item_bytes > self.media_max_aggregate_bytes:
            raise ValueError("media_max_item_bytes cannot exceed media_max_aggregate_bytes")
        if self.media_max_items_per_request > self.media_max_items:
            raise ValueError("media_max_items_per_request cannot exceed media_max_items")
        return self


class MetricCriterionConfig(StrictModel):
    metric: StrictStr
    statistic: StrictStr
    operator: StrictStr
    threshold: StrictStr | StrictFloat | StrictInt

    @model_validator(mode="before")
    @classmethod
    def validate_catalog(cls, value):
        if isinstance(value, cls):
            return value
        if not isinstance(value, Mapping):
            raise ValueError("metric criterion must be an object")
        from perf_benchmark.results.metric_catalog import MetricCriterionSpec

        missing = [key for key in ("metric", "statistic", "operator", "threshold") if key not in value]
        if missing:
            raise ValueError(f"metric criterion is missing {missing[0]!r}")
        if any(not isinstance(value[key], str) for key in ("metric", "statistic", "operator")):
            raise ValueError("metric criterion metric, statistic, and operator must be strings")
        try:
            spec = MetricCriterionSpec.parse(
                metric=value["metric"],
                statistic=value["statistic"],
                operator=value["operator"],
                threshold=value["threshold"],
            )
        except (TypeError, AttributeError, ValueError) as error:
            raise ValueError(str(error)) from error
        return {
            **value,
            "metric": spec.metric,
            "statistic": spec.statistic,
            "operator": spec.operator,
            "threshold": spec.threshold,
        }

    @property
    def unit(self) -> str:
        from perf_benchmark.results.metric_catalog import METRIC_UNITS

        return METRIC_UNITS[self.metric]

    @field_serializer("threshold")
    def serialize_threshold(self, value: float) -> float | str:
        from perf_benchmark.results.metric_catalog import METRIC_UNITS

        if METRIC_UNITS[self.metric] == "ms":
            return f"{value:g}ms"
        return value


class TrialSloConfig(StrictModel):
    method: Literal["interpolated", "binary"] = "interpolated"
    concurrency_tolerance: StrictPositiveInt = 1
    criteria: tuple[MetricCriterionConfig, ...] = Field(min_length=1)

    @field_validator("method", mode="before")
    @classmethod
    def normalize_method(cls, value):
        return value.strip().casefold() if isinstance(value, str) else value

    @model_validator(mode="after")
    def validate_criteria(self):
        metrics = [item.metric for item in self.criteria]
        if len(metrics) != len(set(metrics)):
            raise ValueError("a metric may appear only once in one criterion set")
        return self


class TrialStopConfig(StrictModel):
    criteria: tuple[MetricCriterionConfig, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_criteria(self):
        metrics = [item.metric for item in self.criteria]
        if len(metrics) != len(set(metrics)):
            raise ValueError("a metric may appear only once in one criterion set")
        return self


StrictPositiveInt = Annotated[StrictInt, Field(gt=0)]


class MeasuredCandidateDemand(RootModel[StrictPositiveInt | str]):
    @model_validator(mode="after")
    def validate_multiplier(self):
        if isinstance(self.root, str):
            value = self.root.strip().lower()
            if not re.fullmatch(r"x[1-9][0-9]*", value):
                raise ValueError(
                    "trials.measured_candidates_count must be a positive integer or 'xN'"
                )
            self.root = value
        return self

    @property
    def count(self) -> int | None:
        return self.root if isinstance(self.root, int) else None

    @property
    def multiplier(self) -> int | None:
        return int(self.root[1:]) if isinstance(self.root, str) else None


class TrialAllocationConfig(StrictModel):
    points: Literal["reuse", "disjoint"] = "reuse"
    repetitions: Literal["reuse", "disjoint"] = "disjoint"
    on_exhaustion: Literal["cycle", "fail"] = "cycle"


_DURATION_PATTERN = re.compile(r"(?P<amount>[1-9][0-9]*(?:\.[0-9]+)?)(?P<unit>ms|s|m|h)")
_DURATION_SECONDS = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0}


class _TrialsConfigBase(StrictModel):
    repetitions: StrictPositiveInt = 1
    measured_candidates_count: MeasuredCandidateDemand
    allocation: TrialAllocationConfig = Field(default_factory=TrialAllocationConfig)
    max_duration: str | None = None
    slo: TrialSloConfig | None = None
    stop: TrialStopConfig | None = None

    @field_validator("max_duration")
    @classmethod
    def validate_max_duration(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip().lower()
        if _DURATION_PATTERN.fullmatch(normalized) is None:
            raise ValueError(
                "trials.max_duration must be a positive duration such as '500ms', '30s', '1m', or '1h'"
            )
        return normalized

    @property
    def max_duration_seconds(self) -> float | None:
        if self.max_duration is None:
            return None
        match = _DURATION_PATTERN.fullmatch(self.max_duration)
        assert match is not None
        return float(match.group("amount")) * _DURATION_SECONDS[match.group("unit")]

    @property
    def point_capacities(self) -> tuple[int | None, ...]:
        raise NotImplementedError


class ClosedLoopTrialsConfig(_TrialsConfigBase):
    kind: Literal["closed-loop"] = "closed-loop"
    concurrencies: tuple[StrictPositiveInt, ...] = Field(min_length=1)

    @field_validator("concurrencies", mode="before")
    @classmethod
    def normalize_scalar_concurrency(cls, value):
        return (value,) if isinstance(value, int) and not isinstance(value, bool) else value

    @model_validator(mode="after")
    def validate_points(self):
        if len(set(self.concurrencies)) != len(self.concurrencies):
            raise ValueError("trials.concurrencies must be unique")
        return self

    @property
    def point_capacities(self) -> tuple[int, ...]:
        return self.concurrencies

def _normalize_arrival_concurrencies(value):
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized == "unlimited":
            return normalized
        raise ValueError("trials.concurrencies must be numeric or 'unlimited'")
    if isinstance(value, int) and not isinstance(value, bool):
        return (value,)
    return value


class _ArrivalDrivenTrialsConfig(_TrialsConfigBase):
    concurrencies: tuple[StrictPositiveInt, ...] | Literal["unlimited"]

    @model_validator(mode="before")
    @classmethod
    def reject_unlimited_slo(cls, value):
        if (
            isinstance(value, dict)
            and str(value.get("concurrencies", "")).strip().lower() == "unlimited"
            and value.get("slo") is not None
        ):
            raise ValueError("trials.concurrencies='unlimited' cannot use SLO")
        return value

    @field_validator("concurrencies", mode="before")
    @classmethod
    def normalize_concurrencies(cls, value):
        return _normalize_arrival_concurrencies(value)

    @model_validator(mode="after")
    def validate_points(self):
        if self.concurrencies == "unlimited" and self.measured_candidates_count.multiplier is not None:
            raise ValueError("trials.concurrencies='unlimited' cannot use xN measured demand")
        if self.concurrencies != "unlimited" and (
            not self.concurrencies
            or len(set(self.concurrencies)) != len(self.concurrencies)
        ):
            raise ValueError("trials.concurrencies must contain unique positive values")
        return self

    @property
    def point_capacities(self) -> tuple[int | None, ...]:
        return (None,) if self.concurrencies == "unlimited" else self.concurrencies

    @property
    def safety_cap(self) -> int | None:
        return None if self.concurrencies == "unlimited" else max(self.concurrencies)


class OpenLoopTrialsConfig(_ArrivalDrivenTrialsConfig):
    kind: Literal["open-loop"] = "open-loop"
    request_rate: PositiveFloat
    arrival: ArrivalKind = ArrivalKind.POISSON
    burstiness: PositiveFloat = 1.0

    @field_validator("request_rate")
    @classmethod
    def validate_finite_rate(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("open-loop request_rate must be finite; request_rate=inf is not closed-loop")
        return value

class HistoricalTrialsConfig(_ArrivalDrivenTrialsConfig):
    kind: Literal["historical"] = "historical"
    time_scale: PositiveFloat = 1.0


class _SessionTrialsConfigBase(_TrialsConfigBase):
    slo: None = None
    max_in_flight_requests: StrictPositiveInt
    think_time: ThinkTimeConfig
    context: ContextConfig = Field(default_factory=RecordedContextConfig)
    skip_first_turn: bool = False
    max_request_turns: PositiveInt | None = None
    error_policy: SessionErrorAction = SessionErrorAction.END_SESSION
    max_turn_retries: NonNegativeInt = 1
    on_exhaustion: ExhaustionPolicy = ExhaustionPolicy.STOP
    ready_selection: ReadyDispatch = ReadyDispatch.ROUND_ROBIN
    session_reselection_probability: NonNegativeFloat = Field(default=0.0, le=1.0)

    @model_validator(mode="after")
    def validate_session_cycle(self):
        if self.on_exhaustion is ExhaustionPolicy.CYCLE and self.max_duration is None:
            raise ValueError("Session cycle requires trials.max_duration")
        return self


class FixedActiveSessionsTrialsConfig(_SessionTrialsConfigBase):
    kind: Literal["fixed-active-sessions"] = "fixed-active-sessions"
    active_sessions: StrictPositiveInt

    @property
    def point_capacities(self) -> tuple[int, ...]:
        return (self.active_sessions,)


class SessionRequestRateTrialsConfig(_SessionTrialsConfigBase):
    kind: Literal["session-request-rate"] = "session-request-rate"
    request_rate: PositiveFloat
    arrival: ArrivalKind = ArrivalKind.POISSON
    burstiness: PositiveFloat = 1.0
    max_active_sessions: StrictPositiveInt
    session_admission: SessionAdmissionConfig

    @field_validator("request_rate")
    @classmethod
    def validate_finite_rate(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("session-request-rate request_rate must be finite")
        return value

    @property
    def point_capacities(self) -> tuple[int, ...]:
        return (self.max_active_sessions,)

    @property
    def safety_cap(self) -> int:
        return self.max_active_sessions


TrialPlannerPluginConfig = Annotated[
    ClosedLoopTrialsConfig
    | OpenLoopTrialsConfig
    | HistoricalTrialsConfig
    | FixedActiveSessionsTrialsConfig
    | SessionRequestRateTrialsConfig,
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
    host: str = Field(min_length=1)
    port: PositiveInt
    user: str = Field(min_length=1)
    password: str = Field(min_length=1)
    database: str = Field(min_length=1)
    connect_timeout_s: PositiveFloat = 5.0

    @classmethod
    def from_environment(cls, *, connect_timeout_s: float = 5.0):
        import os

        names = {
            "host": "PERF_MYSQL_HOST",
            "port": "PERF_MYSQL_PORT",
            "user": "PERF_MYSQL_USER",
            "password": "PERF_MYSQL_PASSWORD",
            "database": "PERF_MYSQL_DB",
        }
        values = {field: os.getenv(name) for field, name in names.items()}
        missing = [name for field, name in names.items() if not values[field]]
        if missing:
            raise ValueError(
                "missing MySQL runtime environment variables: " + ", ".join(missing)
            )
        values["connect_timeout_s"] = connect_timeout_s
        return cls.model_validate(values)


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


class RequestsCsvExporterPluginConfig(StrictModel):
    kind: Literal["requests-csv"] = "requests-csv"
    output: Path


class XlsxExporterPluginConfig(StrictModel):
    kind: Literal["xlsx"] = "xlsx"
    output: Path


ExporterPluginConfig = Annotated[
    HtmlExporterPluginConfig
    | CsvExporterPluginConfig
    | RequestsCsvExporterPluginConfig
    | XlsxExporterPluginConfig,
    Field(discriminator="kind"),
]


class MySqlResultSinkPluginConfig(StrictModel):
    kind: Literal["mysql"] = "mysql"
    connect_timeout_s: PositiveFloat = 5.0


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

class _GlobalSeedConfig(StrictModel):
    seed: int = 2024


class EffectiveConfig(_GlobalSeedConfig):
    metadata: MetadataConfig = Field(default_factory=MetadataConfig)
    target: TargetConfig
    dataset: DatasetConfig
    selection: _selection_config.SelectionConfigModel = Field(
        default_factory=_selection_config.SelectionConfigModel
    )
    trials: TrialPlannerPluginConfig
    warmup: WarmupPlannerPluginConfig | None = None
    quality: _quality_config.QualityConfig = Field(
        default_factory=_quality_config.QualityConfig
    )
    results: ResultsConfig
    _plugin_set: tuple[dict[str, Any], ...] = PrivateAttr(default=())
    _contract_bindings: tuple[dict[str, Any], ...] = PrivateAttr(default=())

    @property
    def plugin_set(self) -> tuple[dict[str, Any], ...]:
        return self._plugin_set

    @property
    def contract_bindings(self) -> tuple[dict[str, Any], ...]:
        return self._contract_bindings

    def attach_plugin_provenance(
        self,
        plugin_set: tuple[dict[str, Any], ...],
        contract_bindings: tuple[dict[str, Any], ...],
    ) -> "EffectiveConfig":
        self._plugin_set = plugin_set
        self._contract_bindings = contract_bindings
        return self

    @model_validator(mode="before")
    @classmethod
    def reject_removed_contract(cls, value):
        if not isinstance(value, dict):
            return value
        replacements = {
            "sampling": "selection",
            "sweep": "trials",
            "output": "results",
            "workload": "trials",
            "traffic": "trials",
        }
        for removed, replacement in replacements.items():
            if removed in value:
                raise ValueError(
                    f"config table {removed!r} is retired; use {replacement!r}"
                )
        return value

    @model_validator(mode="after")
    def validate_unit_kind(self):
        session_trial = isinstance(
            self.trials,
            (FixedActiveSessionsTrialsConfig, SessionRequestRateTrialsConfig),
        )
        if not session_trial and self.warmup is not None and self.warmup.kind == "first-turn":
            raise ValueError("warmup.kind='first-turn' requires a Session Trial")
        if session_trial and self.warmup is not None and self.warmup.kind in {
            "request-count",
            "request-ratio",
        }:
            raise ValueError("request-count/request-ratio warmup requires independent Trials")
        return self


class DatasetStatsConfig(_GlobalSeedConfig):
    dataset: DatasetConfig
    unit_kind: Literal["independent", "session"] = "independent"
