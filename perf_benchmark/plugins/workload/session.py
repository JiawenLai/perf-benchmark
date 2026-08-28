"""Shared configuration owned by Session Workload Plugins."""

from pydantic import BaseModel, ConfigDict, Field, NonNegativeFloat, PositiveInt

from perf_benchmark.config.models import (
    MeasuredCandidateDemand,
    RequestRetryConfig,
    ResponseCancellationConfig,
    TrialAllocationConfig,
    TrialPlannerPluginConfig,
    TrialStopConfig,
    WarmupPlannerPluginConfig,
)
from perf_benchmark.core.models import ExhaustionPolicy, ReadyDispatch, SessionErrorAction
from perf_benchmark.plugins.host.contracts import (
    WorkloadCompilation,
    canonical_workload_from_trials,
    private_component_manifest,
)
from perf_benchmark.scheduling.specs import ContextConfig, RecordedContextConfig, ThinkTimeConfig


class SessionWorkloadPluginConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    max_in_flight_requests: PositiveInt
    think_time: ThinkTimeConfig
    context: ContextConfig = Field(default_factory=RecordedContextConfig)
    skip_first_turn: bool = False
    max_request_turns: PositiveInt | None = None
    error_policy: SessionErrorAction = SessionErrorAction.END_SESSION
    on_exhaustion: ExhaustionPolicy = ExhaustionPolicy.STOP
    ready_selection: ReadyDispatch = ReadyDispatch.ROUND_ROBIN
    session_reselection_probability: NonNegativeFloat = Field(default=0.0, le=1.0)
    measured_candidates_count: MeasuredCandidateDemand
    repetitions: PositiveInt = 1
    allocation: TrialAllocationConfig = Field(default_factory=TrialAllocationConfig)
    max_duration: str | None = None
    stop: TrialStopConfig | None = None
    warmup: WarmupPlannerPluginConfig | None = None
    cancel: ResponseCancellationConfig | None = None
    retry: RequestRetryConfig | None = None


def session_trial_fields(config: SessionWorkloadPluginConfig) -> dict[str, object]:
    return {
        name: getattr(config, name)
        for name in (
            "max_in_flight_requests",
            "think_time",
            "context",
            "skip_first_turn",
            "max_request_turns",
            "error_policy",
            "on_exhaustion",
            "ready_selection",
            "session_reselection_probability",
            "measured_candidates_count",
            "repetitions",
            "allocation",
            "max_duration",
            "stop",
        )
    }


def compile_session_workload(
    config: SessionWorkloadPluginConfig, trials: TrialPlannerPluginConfig
) -> WorkloadCompilation:
    workload = canonical_workload_from_trials(trials)
    return WorkloadCompilation(
        workload=workload,
        trials=trials,
        warmup=config.warmup,
        cancel=config.cancel,
        retry=config.retry,
        component_manifest=private_component_manifest(workload, trials, config.warmup),
    )


__all__ = ["SessionWorkloadPluginConfig", "compile_session_workload", "session_trial_fields"]
