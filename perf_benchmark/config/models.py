from __future__ import annotations

import os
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
    model_validator,
)
from perf_benchmark.core.models import (
    ArrivalKind,
    CachePolicy,
    CriteriaLogic,
    ExhaustionPolicy,
    MetricName,
    ReadyDispatch,
    SamplingGroupField,
    SamplingOrderer,
    SamplingSelector,
    SessionErrorAction,
    ThinkTimeDistribution,
    TrialDataPolicy,
    SearchMethod,
)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MetadataConfig(StrictModel):
    """Canonical environment metadata retained from the pre-refactor config."""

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


class TargetConfig(StrictModel):
    base_url: str
    model: str = ""
    protocol: Literal[
        "openai-chat",
        "openai-completions",
        "openai-embeddings",
        "openai-rerank",
        "mindie",
        "kts",
        "mistral-chat",
        "openai-multimodal",
        "openai-audio",
    ] = "openai-chat"
    endpoint: str = "/v1/chat/completions"
    api_key: SecretStr = SecretStr("")
    stream: bool = True
    timeout_s: PositiveFloat = 6 * 60 * 60
    extra_headers: dict[str, str] = Field(default_factory=dict)
    extra_body: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_stream_mode(self):
        if self.protocol in {"openai-embeddings", "openai-rerank"} and self.stream:
            raise ValueError("vector protocols do not support streaming responses")
        return self


class LocalTokenizerConfig(StrictModel):
    kind: Literal["local"] = "local"
    path: Path
    trust_remote_code: bool = False
    fingerprint: str = ""
    source_model: str | None = None
    match_confidence: Literal["explicit", "verified", "unverified"] = "explicit"


class AutoTokenizerConfig(StrictModel):
    kind: Literal["auto"] = "auto"
    on_unmatched: Literal["error", "warn"] = "error"


TokenizerConfig = Annotated[
    LocalTokenizerConfig | AutoTokenizerConfig,
    Field(discriminator="kind"),
]


class DatasetConfig(StrictModel):
    path: Path
    format: Literal[
        "jsonl",
        "json-array",
        "json-object",
        "json-object-arrays",
        "directory",
        "arrow",
        "huggingface",
        "synthetic-token",
        "csv",
        "xlsx",
        "parquet",
    ] = "jsonl"
    adapter: Literal[
        "openai-messages",
        "openai-completions",
        "openai-embeddings",
        "openai-rerank",
        "openai-audio",
        "time-replay",
        "costrict",
        "mapped-chat",
        "conversation-recipe",
    ] = "openai-messages"
    recipe: (
        Literal[
            "alpaca",
            "code-review",
            "filtered",
            "gsm8k",
            "humaneval",
            "jsonkv",
            "longbench_v1",
            "mbpp",
            "math500",
            "mediway",
            "openqa",
            "sale-agent",
            "sharegpt-single",
            "sharegpt-multi",
            "sznsh",
            "mt-bench",
            "loogle",
            "openai-conversation",
        ]
        | None
    ) = None
    tokenizer: TokenizerConfig | None = None
    shared_prefix: bool = False
    fixed_output_tokens: PositiveInt | None = None
    builder: Literal["independent", "conversation"] = "independent"
    allow_user_key_fallback: bool = False
    idle_gap_seconds: NonNegativeFloat | None = None
    work_dir: Path
    memory_budget_mb: PositiveInt = 512
    ingest_batch_rows: PositiveInt = 500
    ingest_batch_bytes: PositiveInt = 32 * 1024 * 1024
    prefetch_units: PositiveInt = 256
    prefetch_bytes: PositiveInt = 64 * 1024 * 1024
    cache_policy: CachePolicy = CachePolicy.REUSE
    cache_ttl_hours: PositiveInt = 168
    max_work_db_bytes: PositiveInt | None = None

    @model_validator(mode="after")
    def validate_runtime_bounds(self):
        budget_bytes, sqlite_cache_bytes = (
            self.memory_budget_mb * 1024 * 1024,
            max(4 * 1024 * 1024, self.memory_budget_mb * 1024 * 1024 // 4),
        )
        if self.ingest_batch_bytes + self.prefetch_bytes + sqlite_cache_bytes > budget_bytes:
            raise ValueError(
                "ingest, prefetch and SQLite cache limits exceed dataset memory budget"
            )
        if self.builder != "conversation" and (
            self.allow_user_key_fallback or self.idle_gap_seconds is not None
        ):
            raise ValueError("conversation builder options require builder='conversation'")
        if self.allow_user_key_fallback and self.idle_gap_seconds is None:
            raise ValueError("idle_gap_seconds is required when user-key fallback is enabled")
        if self.idle_gap_seconds is not None and not self.allow_user_key_fallback:
            raise ValueError("idle_gap_seconds requires user-key fallback to be enabled")
        recipe_adapters = {"mapped-chat", "conversation-recipe"}
        if self.adapter in recipe_adapters and self.recipe is None:
            raise ValueError(f"{self.adapter} adapter requires a recipe")
        if self.adapter not in recipe_adapters and self.recipe is not None:
            raise ValueError("recipe requires mapped-chat or conversation-recipe adapter")
        if self.adapter == "mapped-chat" and self.recipe == "sharegpt-multi":
            raise ValueError("sharegpt-multi requires the conversation-recipe adapter")
        conversation_recipes = {
            "sharegpt-multi",
            "mt-bench",
            "loogle",
            "openai-conversation",
        }
        if self.adapter == "conversation-recipe" and self.recipe not in conversation_recipes:
            raise ValueError("unsupported conversation recipe")
        if self.adapter == "mapped-chat" and self.builder != "independent":
            raise ValueError("mapped-chat recipes require the independent builder")
        if self.adapter == "conversation-recipe" and self.builder != "conversation":
            raise ValueError("conversation recipes require the conversation builder")
        if self.shared_prefix and not (
            self.adapter == "conversation-recipe" and self.recipe == "loogle"
        ):
            raise ValueError("shared_prefix is only supported by loogle conversations")
        if (
            self.tokenizer is not None
            and self.adapter not in recipe_adapters
            and self.format != "synthetic-token"
        ):
            raise ValueError("tokenizer is only supported by dataset recipes or synthetic-token")
        return self


class SamplingConfigModel(StrictModel):
    selector: SamplingSelector = SamplingSelector.ALL
    orderer: SamplingOrderer = SamplingOrderer.PRESERVE
    count: PositiveInt | None = None
    seed: int | None = None
    per_group_count: PositiveInt | None = None
    group_field: SamplingGroupField | None = None
    input_tokens_min: NonNegativeInt | None = None
    input_tokens_max: PositiveInt | None = None
    output_tokens_min: NonNegativeInt | None = None
    output_tokens_max: PositiveInt | None = None

    @model_validator(mode="after")
    def validate_length_ranges(self):
        for name in ("input", "output"):
            lower = getattr(self, f"{name}_tokens_min")
            upper = getattr(self, f"{name}_tokens_max")
            if lower is not None and upper is not None and lower > upper:
                raise ValueError(f"{name}_tokens_min must not exceed {name}_tokens_max")
        return self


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
    max_bytes: PositiveInt = 64 * 1024 * 1024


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
    warmup_first_turn: bool = False
    duration_s: PositiveFloat | None = None

    @model_validator(mode="after")
    def validate_first_turn_warmup(self):
        if self.warmup_first_turn and not isinstance(self.context, AppendActualOutputContextConfig):
            raise ValueError("first-turn warmup requires append-actual-output context")
        return self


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


class QualityConfig(StrictModel):
    goodput: tuple[RequestMetricCriterionConfig, ...] = ()
    sweep_guard: tuple[TrialMetricCriterionConfig, ...] = ()
    capacity: tuple[TrialMetricCriterionConfig, ...] = ()
    sweep_guard_logic: CriteriaLogic = CriteriaLogic.ALL
    capacity_logic: CriteriaLogic = CriteriaLogic.ALL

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
    warmup_first_turn: bool = False

    @model_validator(mode="after")
    def validate_first_turn_warmup(self):
        if self.warmup_first_turn and not isinstance(self.context, AppendActualOutputContextConfig):
            raise ValueError("first-turn warmup requires append-actual-output context")
        return self


WorkloadConfig = Annotated[
    FixedConcurrencyConfig
    | RequestRateConfig
    | HistoricalReplayConfig
    | FixedActiveSessionsConfig
    | SessionRequestRateConfig,
    Field(discriminator="kind"),
]


class SweepConfig(StrictModel):
    concurrencies: tuple[PositiveInt, ...]
    trial_data_policy: TrialDataPolicy
    units_per_trial: PositiveInt
    auto_tune: bool = False
    length_pairs: tuple[tuple[PositiveInt, PositiveInt], ...] = ()
    search_method: SearchMethod = SearchMethod.BINARY
    concurrency_tolerance: PositiveInt = 1
    threshold_tolerance_pct: NonNegativeFloat = Field(default=5, le=100)

    @model_validator(mode="after")
    def validate_concurrencies(self):
        if not self.concurrencies:
            raise ValueError("sweep concurrencies must not be empty")
        if len(set(self.concurrencies)) != len(self.concurrencies):
            raise ValueError("sweep concurrencies must be unique")
        if self.auto_tune and self.trial_data_policy is not TrialDataPolicy.REUSE:
            raise ValueError("auto tuning requires trial_data_policy='reuse'")
        if self.auto_tune and len(self.concurrencies) < 2:
            raise ValueError("auto tuning requires at least two seed points")
        if self.auto_tune and any(
            left >= right for left, right in zip(self.concurrencies, self.concurrencies[1:])
        ):
            raise ValueError("auto tuning seed points must be strictly increasing")
        if len(set(self.length_pairs)) != len(self.length_pairs):
            raise ValueError("sweep length pairs must be unique")
        if self.auto_tune and self.length_pairs:
            raise ValueError("auto tuning with length pairs requires separate typed cases")
        return self


class WarmupConfig(StrictModel):
    requests: PositiveInt | None = None
    ratio: PositiveFloat | None = None
    concurrency: PositiveInt
    data_source: Literal["trial-prefix"]

    @model_validator(mode="after")
    def validate_request_count(self):
        if (self.requests is None) == (self.ratio is None):
            raise ValueError("warmup requires exactly one of requests or ratio")
        if self.ratio is not None and self.ratio > 1:
            raise ValueError("warmup ratio must be in (0, 1]")
        return self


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


class OutputConfig(StrictModel):
    result_db: Path
    console: bool = True
    save_local: bool = True
    push_remote: bool | None = None
    result_queue_size: PositiveInt = 1000
    result_batch_size: PositiveInt = 200
    result_flush_interval_s: PositiveFloat = 0.2
    remote: RemoteSyncConfig | None = None

    @property
    def remote_enabled(self) -> bool:
        # A configured sink enables the default local+remote mode unless explicitly disabled.
        return self.remote is not None and self.push_remote is not False

    @model_validator(mode="after")
    def validate_destinations(self):
        if not self.save_local and not self.remote_enabled:
            raise ValueError("at least one result destination must be enabled")
        if self.push_remote is True and self.remote is None:
            raise ValueError("a remote sink is required when push_remote=true")
        return self

    def redacted_dict(self) -> dict[str, Any]:
        data = self.model_dump(mode="json")
        if data["remote"] is not None:
            data["remote"]["password"] = "**********"
        return data



class EffectiveConfig(StrictModel):
    metadata: MetadataConfig = Field(default_factory=MetadataConfig)
    target: TargetConfig
    dataset: DatasetConfig
    sampling: SamplingConfigModel = Field(default_factory=SamplingConfigModel)
    workload: WorkloadConfig
    sweep: SweepConfig | None = None
    warmup: WarmupConfig | None = None
    quality: QualityConfig = Field(default_factory=QualityConfig)
    output: OutputConfig

    @model_validator(mode="after")
    def validate_unit_kind(self):
        if self.sweep is not None and not isinstance(self.workload, FixedConcurrencyConfig):
            raise ValueError("sweep currently requires fixed-concurrency workload")
        if self.sweep is not None and self.sweep.auto_tune:
            if not self.quality.capacity:
                raise ValueError("adaptive sweep requires quality.capacity criteria")
        if self.warmup is not None and self.dataset.builder != "independent":
            raise ValueError("warmup currently requires independent request units")
        session_workload = isinstance(
            self.workload,
            (
                FixedActiveSessionsConfig,
                SessionRequestRateConfig,
            ),
        )
        if session_workload and self.dataset.builder != "conversation":
            raise ValueError("session workloads require the conversation dataset builder")
        if not session_workload and self.dataset.builder != "independent":
            raise ValueError("request workloads require the independent dataset builder")
        if self.dataset.recipe == "mt-bench" and not isinstance(
            self.workload.context, AppendActualOutputContextConfig
        ):
            raise ValueError("mt-bench requires append-actual-output context")
        expected_adapters = {
            "mindie": {"openai-messages", "mapped-chat", "conversation-recipe"},
            "kts": {"openai-messages", "mapped-chat", "conversation-recipe"},
            "mistral-chat": {"openai-messages", "mapped-chat", "conversation-recipe"},
            "openai-multimodal": {"openai-messages", "mapped-chat", "conversation-recipe"},
            "openai-audio": "openai-audio",
            "openai-chat": {
                "openai-messages",
                "mapped-chat",
                "conversation-recipe",
                "costrict",
                "time-replay",
            },
            "openai-completions": {"openai-completions", "time-replay"},
            "openai-embeddings": "openai-embeddings",
            "openai-rerank": "openai-rerank",
        }[self.target.protocol]
        if isinstance(expected_adapters, str):
            expected_adapters = {expected_adapters}
        if self.dataset.adapter not in expected_adapters:
            raise ValueError(
                f"protocol {self.target.protocol!r} requires dataset adapter "
                f"in {sorted(expected_adapters)!r}"
            )
        return self

    def redacted_dict(self) -> dict[str, Any]:
        data = self.model_dump(mode="json")
        data["target"]["api_key"] = "**********"
        data["target"]["extra_headers"] = {
            name: "**********" for name in data["target"]["extra_headers"]
        }
        data["output"] = self.output.redacted_dict()
        return data
