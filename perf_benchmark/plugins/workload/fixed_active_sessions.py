"""Fixed-active-sessions Workload Plugin for the independent Plugin catalog."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, PositiveInt

from perf_benchmark.config.models import (
    FixedActiveSessionsTrialsConfig,
    MeasuredCandidateDemand,
    RequestRetryConfig,
    ResponseCancellationConfig,
    TrialAllocationConfig,
    TrialPlannerPluginConfig,
    TrialStopConfig,
    WarmupPlannerPluginConfig,
)
from perf_benchmark.core.models import SessionErrorAction
from perf_benchmark.plugin_catalog import IndependentPluginCatalog, PluginDescriptor
from perf_benchmark.plugins.contracts import DefinitionCompileContext, WorkloadCompilation
from perf_benchmark.scheduling.models import ContextConfig, RecordedContextConfig, ThinkTimeConfig


class FixedActiveSessionsPluginConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    active_sessions: PositiveInt
    max_in_flight_requests: PositiveInt
    think_time: ThinkTimeConfig
    context: ContextConfig = Field(default_factory=RecordedContextConfig)
    skip_first_turn: bool = False
    max_request_turns: PositiveInt | None = None
    error_policy: SessionErrorAction = SessionErrorAction.END_SESSION
    measured_candidates_count: MeasuredCandidateDemand
    repetitions: PositiveInt = 1
    allocation: TrialAllocationConfig = Field(default_factory=TrialAllocationConfig)
    max_duration: str | None = None
    stop: TrialStopConfig | None = None
    warmup: WarmupPlannerPluginConfig | None = None
    cancel: ResponseCancellationConfig | None = None
    retry: RequestRetryConfig | None = None


class FixedActiveSessionsPluginFactory:
    """Compile a Session-capacity capability into the canonical planner."""

    def __call__(self, config: FixedActiveSessionsPluginConfig, _context: DefinitionCompileContext) -> WorkloadCompilation:
        trials: TrialPlannerPluginConfig = FixedActiveSessionsTrialsConfig(
            active_sessions=config.active_sessions,
            max_in_flight_requests=config.max_in_flight_requests,
            think_time=config.think_time,
            context=config.context,
            skip_first_turn=config.skip_first_turn,
            max_request_turns=config.max_request_turns,
            error_policy=config.error_policy,
            measured_candidates_count=config.measured_candidates_count,
            repetitions=config.repetitions,
            allocation=config.allocation,
            max_duration=config.max_duration,
            stop=config.stop,
        )
        return WorkloadCompilation(trials=trials, warmup=config.warmup, cancel=config.cancel, retry=config.retry)


DESCRIPTOR = PluginDescriptor(
    plugin="builtin/fixed-active-sessions", version="1", scope="run",
    config_schema=FixedActiveSessionsPluginConfig, provides=("workload",),
    factory=FixedActiveSessionsPluginFactory(), source=__name__,
)


def register(catalog: IndependentPluginCatalog) -> None:
    catalog.register(DESCRIPTOR)


__all__ = ["DESCRIPTOR", "FixedActiveSessionsPluginConfig", "FixedActiveSessionsPluginFactory", "register"]
