from __future__ import annotations

from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    NonNegativeFloat,
    NonNegativeInt,
    PositiveFloat,
    PositiveInt,
    StrictFloat,
    StrictInt,
    TypeAdapter,
    model_validator,
)

from perf_benchmark.core.memory import mb_to_bytes
from perf_benchmark.core.models import (
    ArrivalKind,
    ExhaustionPolicy,
    ReadyDispatch,
    SessionErrorAction,
    ThinkTimeDistribution,
)


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


StrictPositiveMB = Annotated[StrictInt, Field(gt=0)] | Annotated[
    StrictFloat, Field(gt=0)
]
_MB_ADAPTER = TypeAdapter(StrictPositiveMB)


class WorkloadConfigBase(_StrictModel):
    drain_timeout_s: PositiveFloat = 60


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
    max_in_flight_requests: PositiveInt | Literal["unlimited"]
    duration_s: PositiveFloat | None = None
    on_exhaustion: ExhaustionPolicy = ExhaustionPolicy.STOP


class HistoricalReplayConfig(WorkloadConfigBase):
    kind: Literal["historical-replay"] = "historical-replay"
    time_scale: PositiveFloat = 1.0
    max_in_flight_requests: PositiveInt | Literal["unlimited"]
    duration_s: PositiveFloat | None = None
    on_exhaustion: ExhaustionPolicy = ExhaustionPolicy.STOP


class ZeroThinkTimeConfig(_StrictModel):
    kind: Literal["zero"] = "zero"


class FixedThinkTimeConfig(_StrictModel):
    kind: Literal["fixed"] = "fixed"
    seconds: NonNegativeFloat


class DistributionThinkTimeConfig(_StrictModel):
    kind: Literal["distribution"] = "distribution"
    distribution: ThinkTimeDistribution
    mean_seconds: PositiveFloat
    stddev_seconds: NonNegativeFloat | None = None
    minimum_seconds: NonNegativeFloat = 0
    maximum_seconds: PositiveFloat | None = None

    @model_validator(mode="after")
    def validate_parameters(self):
        if (
            self.distribution
            in {ThinkTimeDistribution.UNIFORM, ThinkTimeDistribution.LOGNORMAL}
            and self.stddev_seconds is None
        ):
            raise ValueError(f"{self.distribution} requires stddev_seconds")
        if (
            self.distribution is ThinkTimeDistribution.EXPONENTIAL
            and self.stddev_seconds is not None
        ):
            raise ValueError(
                "exponential derives its standard deviation from its mean"
            )
        if (
            self.distribution is ThinkTimeDistribution.UNIFORM
            and self.mean_seconds < (3**0.5) * self.stddev_seconds
        ):
            raise ValueError("uniform parameters produce negative think time")
        if (
            self.maximum_seconds is not None
            and self.maximum_seconds < self.minimum_seconds
        ):
            raise ValueError("maximum_seconds must not be below minimum_seconds")
        return self


class RecordedCompletionGapThinkTimeConfig(_StrictModel):
    kind: Literal["recorded-completion-gap"] = "recorded-completion-gap"


class ArrivalGapApproximationThinkTimeConfig(_StrictModel):
    kind: Literal["arrival-gap-approximation"] = "arrival-gap-approximation"


ThinkTimeConfig = Annotated[
    ZeroThinkTimeConfig
    | FixedThinkTimeConfig
    | DistributionThinkTimeConfig
    | RecordedCompletionGapThinkTimeConfig
    | ArrivalGapApproximationThinkTimeConfig,
    Field(discriminator="kind"),
]


class RecordedContextConfig(_StrictModel):
    kind: Literal["recorded"] = "recorded"


class AppendActualOutputContextConfig(_StrictModel):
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
    on_exhaustion: ExhaustionPolicy = ExhaustionPolicy.STOP

    @model_validator(mode="after")
    def validate_cycle(self):
        if self.on_exhaustion is ExhaustionPolicy.CYCLE and self.duration_s is None:
            raise ValueError("Session cycle requires a finite duration")
        return self


class FixedActiveSessionsConfig(SessionWorkloadConfig):
    kind: Literal["fixed-active-sessions"] = "fixed-active-sessions"
    active_sessions: PositiveInt
    max_in_flight_requests: PositiveInt
    think_time: ThinkTimeConfig
    duration_s: PositiveFloat | None = None


class WeightedReadyVsNewAdmissionConfig(_StrictModel):
    kind: Literal["weighted-ready-vs-new"] = "weighted-ready-vs-new"
    ready_weight: PositiveFloat
    new_session_weight: PositiveFloat


class FixedSessionArrivalRateAdmissionConfig(_StrictModel):
    kind: Literal["fixed-session-arrival-rate"] = "fixed-session-arrival-rate"
    session_rate: PositiveFloat
    arrival: ArrivalKind = ArrivalKind.POISSON
    burstiness: PositiveFloat = 1.0


class HistoricalSessionArrivalAdmissionConfig(_StrictModel):
    kind: Literal["historical-session-arrival"] = "historical-session-arrival"
    time_scale: PositiveFloat = 1.0


SessionAdmissionConfig = Annotated[
    WeightedReadyVsNewAdmissionConfig
    | FixedSessionArrivalRateAdmissionConfig
    | HistoricalSessionArrivalAdmissionConfig,
    Field(discriminator="kind"),
]


class SessionRequestRateConfig(SessionWorkloadConfig):
    kind: Literal["session-request-rate"] = "session-request-rate"
    request_rate: PositiveFloat
    arrival: ArrivalKind = ArrivalKind.POISSON
    burstiness: PositiveFloat = 1.0
    max_active_sessions: PositiveInt
    max_in_flight_requests: PositiveInt
    think_time: ThinkTimeConfig
    session_admission: SessionAdmissionConfig
    ready_selection: ReadyDispatch = ReadyDispatch.ROUND_ROBIN
    session_reselection_probability: NonNegativeFloat = Field(default=0.0, le=1.0)
    duration_s: PositiveFloat | None = None
