from __future__ import annotations

import os
from bisect import bisect_left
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
    PrivateAttr,
    SecretStr,
    StrictFloat,
    StrictInt,
    TypeAdapter,
    field_validator,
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
    SessionErrorAction,
    ThinkTimeDistribution,
    TrialDataPolicy,
    SearchMethod,
)
from perf_benchmark.core.memory import mb_to_bytes, normalize_legacy_memory


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


StrictPositiveMB = Annotated[StrictInt, Field(gt=0)] | Annotated[StrictFloat, Field(gt=0)]
_MB_ADAPTER = TypeAdapter(StrictPositiveMB)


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
    protocol: str = "openai-chat"
    endpoint: str = "/v1/chat/completions"
    api_key: SecretStr = SecretStr("")
    stream: bool = True
    timeout_s: PositiveFloat = 6 * 60 * 60
    extra_headers: dict[str, str] = Field(default_factory=dict)
    extra_body: dict[str, Any] = Field(default_factory=dict)

    @field_validator("protocol")
    @classmethod
    def validate_protocol_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("target protocol must not be empty")
        return value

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


class HuggingFaceSourceConfig(StrictModel):
    dataset: str = Field(min_length=1)
    split: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    subset: str | None = Field(default=None, min_length=1)


class DatasetConfig(StrictModel):
    _prefetch_bytes: int = PrivateAttr()

    path: Path | None = None
    format: str = "auto"
    adapter: str = "openai-messages"
    huggingface: HuggingFaceSourceConfig | None = None
    tokenizer: TokenizerConfig | None = None
    shared_prefix: bool = False
    fixed_output_tokens: PositiveInt | None = None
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

    @model_validator(mode="before")
    @classmethod
    def migrate_legacy_pipeline_fields(cls, value):
        value = normalize_legacy_memory(value, "prefetch_mb", "prefetch_bytes")
        if not isinstance(value, dict):
            return value
        data = dict(value)
        schema = data.pop("schema", None)
        mode = data.pop("mode", None)
        recipe = data.pop("recipe", None)
        builder = data.pop("builder", None)
        adapter = data.get("adapter")
        if schema is not None:
            if adapter is not None or recipe is not None:
                raise ValueError("schema cannot be combined with adapter/recipe")
            adapter = schema
        if adapter in {"mapped-chat", "conversation-recipe"}:
            if recipe is None:
                raise ValueError(f"legacy {adapter} adapter requires a recipe")
            adapter = recipe
        elif recipe is not None:
            raise ValueError("legacy recipe requires mapped-chat or conversation-recipe adapter")
        if adapter is not None:
            data["adapter"] = adapter
        for name, selected in (("mode", mode), ("builder", builder)):
            if selected is not None and selected not in {"independent", "conversation"}:
                raise ValueError(f"legacy {name} must be independent or conversation")
        return data

    @field_validator("format", "adapter")
    @classmethod
    def validate_plugin_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("dataset format and adapter must not be empty")
        if value in {
            "costrict",
            "code-review",
            "filtered",
            "jsonkv",
            "mediway",
            "sale-agent",
            "sznsh",
            "time-replay",
        }:
            raise ValueError(
                f"retired dataset adapter/format {value!r}; use openai-messages or "
                "openai-completions and express replay timing with workload/selector/orderer"
            )
        return value

    @property
    def prefetch_bytes(self) -> int:
        return self._prefetch_bytes

    def model_copy(self, *, update=None, deep=False):
        result = super().model_copy(update=update, deep=deep)
        if update and "prefetch_mb" in update:
            object.__setattr__(
                result, "prefetch_mb", _MB_ADAPTER.validate_python(update["prefetch_mb"])
            )
            result._prefetch_bytes = mb_to_bytes(result.prefetch_mb, "prefetch_mb")
        return result

    @model_validator(mode="after")
    def validate_runtime_bounds(self):
        if self.huggingface is not None and self.format != "huggingface":
            raise ValueError("dataset.huggingface requires format='huggingface'")
        if self.format == "huggingface" and self.huggingface is not None and self.path is not None:
            raise ValueError("configure HuggingFace inline fields or legacy path manifest, not both")
        if self.path is None and not (
            self.format == "huggingface" and self.huggingface is not None
        ):
            raise ValueError("dataset.path is required for this format")
        prefetch_bytes = mb_to_bytes(self.prefetch_mb, "prefetch_mb")
        self._prefetch_bytes = prefetch_bytes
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
        return self

class SamplingConfigModel(StrictModel):
    selector: str = "all"
    orderer: str = "preserve"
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
        if not self.selector.strip() or not self.orderer.strip():
            raise ValueError("sampling selector and orderer must not be empty")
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
    _max_bytes: int = PrivateAttr()

    kind: Literal["append-actual-output"] = "append-actual-output"
    max_mb: StrictPositiveMB = Field(default=64, title="Max MB", frozen=True)

    @model_validator(mode="before")
    @classmethod
    def migrate_legacy_max_bytes(cls, value):
        return normalize_legacy_memory(value, "max_mb", "max_bytes")

    @model_validator(mode="after")
    def resolve_max_bytes(self):
        self._max_bytes = mb_to_bytes(self.max_mb, "max_mb")
        return self

    @property
    def max_bytes(self) -> int:
        return self._max_bytes

    def model_copy(self, *, update=None, deep=False):
        result = super().model_copy(update=update, deep=deep)
        if update and "max_mb" in update:
            object.__setattr__(
                result, "max_mb", _MB_ADAPTER.validate_python(update["max_mb"])
            )
            result._max_bytes = mb_to_bytes(result.max_mb, "max_mb")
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
    units_per_trial: PositiveInt | tuple[PositiveInt, ...]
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
        if isinstance(self.units_per_trial, tuple) and len(self.units_per_trial) != len(
            self.concurrencies
        ):
            raise ValueError(
                "sweep units_per_trial list must have exactly one value per concurrency"
            )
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
    @property
    def trial_unit_counts(self) -> tuple[int, ...]:
        return self.units_per_trial if isinstance(self.units_per_trial, tuple) else (
            self.units_per_trial,
        ) * len(self.concurrencies)
    @property
    def required_selection_units(self) -> int:
        counts = self.trial_unit_counts
        if self.trial_data_policy is TrialDataPolicy.REUSE:
            return max(counts)
        return sum(counts) if not self.auto_tune else max(
            sum(counts[: index + 1]) + (0 if index == 0 else self._search_path_units(
                self.concurrencies[index - 1], self.concurrencies[index]
            )) for index in range(len(counts))
        )
    def units_for_concurrency(self, concurrency: int) -> int:
        counts = self.trial_unit_counts
        if not isinstance(self.units_per_trial, tuple):
            return counts[0]
        index = bisect_left(self.concurrencies, concurrency)
        if index < len(counts) and self.concurrencies[index] == concurrency:
            return counts[index]
        if index == 0 or index == len(counts):
            raise ValueError(f"concurrency {concurrency} is outside configured sweep seed bounds")
        left, right, left_count, right_count = (
            *self.concurrencies[index - 1 : index + 1],
            *counts[index - 1 : index + 1],
        )
        span = right - left
        return max(1, (
            2 * (left_count * span + (right_count - left_count) * (concurrency - left)) + span
        ) // (2 * span))
    def _search_path_units(self, lower: int, upper: int) -> int:
        if upper - lower <= self.concurrency_tolerance:
            return 0
        if self.search_method is SearchMethod.INTERPOLATED:
            return sum(self.units_for_concurrency(value) for value in range(lower + 1, upper))
        middle = (lower + upper) // 2
        return self.units_for_concurrency(middle) + max(
            self._search_path_units(lower, middle),
            self._search_path_units(middle, upper),
        )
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
        if self.sweep is not None and self.sweep.auto_tune and not self.quality.capacity:
            raise ValueError("adaptive sweep requires quality.capacity criteria")
        if (
            self.sweep is not None
            and self.sampling.selector in {
                "first",
                "historical-earliest",
                "random-without-replacement",
            }
            and self.sampling.count is not None
            and self.sampling.count < self.sweep.required_selection_units
        ):
            raise ValueError(
                f"sampling.count={self.sampling.count} cannot satisfy sweep worst-case "
                f"requirement of {self.sweep.required_selection_units} selected units; set "
                f"sampling.count >= {self.sweep.required_selection_units}, reduce "
                "sweep.units_per_trial/concurrencies, or use "
                "trial_data_policy='reuse'"
            )
        session_workload = isinstance(
            self.workload,
            (
                FixedActiveSessionsConfig,
                SessionRequestRateConfig,
            ),
        )
        if self.warmup is not None and session_workload:
            raise ValueError("warmup currently requires independent request workloads")
        if not session_workload and (
            self.dataset.allow_user_key_fallback or self.dataset.idle_gap_seconds is not None
        ):
            raise ValueError("conversation grouping options require a session workload")
        return self

    def redacted_dict(self) -> dict[str, Any]:
        data = self.model_dump(mode="json")
        data["target"]["api_key"] = "**********"
        data["target"]["extra_headers"] = {
            name: "**********" for name in data["target"]["extra_headers"]
        }
        data["output"] = self.output.redacted_dict()
        return data
