"""Session request-rate Workload Plugin for the independent Plugin catalog."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, NonNegativeFloat, PositiveFloat, PositiveInt

from perf_benchmark.config.models import (
    MeasuredCandidateDemand,
    RequestRetryConfig,
    ResponseCancellationConfig,
    SessionRequestRateTrialsConfig,
    TrialAllocationConfig,
    TrialPlannerPluginConfig,
    TrialStopConfig,
    WarmupPlannerPluginConfig,
)
from perf_benchmark.core.models import ArrivalKind, ReadyDispatch, SessionErrorAction
from perf_benchmark.plugin_catalog import IndependentPluginCatalog, PluginDescriptor
from perf_benchmark.plugins.contracts import DefinitionCompileContext, WorkloadCompilation
from perf_benchmark.scheduling.models import (
    ContextConfig,
    RecordedContextConfig,
    SessionAdmissionConfig,
    ThinkTimeConfig,
)


class SessionRequestRatePluginConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    request_rate: PositiveFloat
    arrival: ArrivalKind = ArrivalKind.POISSON
    burstiness: PositiveFloat = 1.0
    max_active_sessions: PositiveInt
    max_in_flight_requests: PositiveInt
    think_time: ThinkTimeConfig
    context: ContextConfig = Field(default_factory=RecordedContextConfig)
    skip_first_turn: bool = False
    max_request_turns: PositiveInt | None = None
    error_policy: SessionErrorAction = SessionErrorAction.END_SESSION
    session_admission: SessionAdmissionConfig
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


class SessionRequestRatePluginFactory:
    """Compile one Session request-rate capability for the canonical LoadEngine."""

    def __call__(self, config: SessionRequestRatePluginConfig, _context: DefinitionCompileContext) -> WorkloadCompilation:
        trials: TrialPlannerPluginConfig = SessionRequestRateTrialsConfig(
            request_rate=config.request_rate,
            arrival=config.arrival,
            burstiness=config.burstiness,
            max_active_sessions=config.max_active_sessions,
            max_in_flight_requests=config.max_in_flight_requests,
            think_time=config.think_time,
            context=config.context,
            skip_first_turn=config.skip_first_turn,
            max_request_turns=config.max_request_turns,
            error_policy=config.error_policy,
            session_admission=config.session_admission,
            ready_selection=config.ready_selection,
            session_reselection_probability=config.session_reselection_probability,
            measured_candidates_count=config.measured_candidates_count,
            repetitions=config.repetitions,
            allocation=config.allocation,
            max_duration=config.max_duration,
            stop=config.stop,
        )
        return WorkloadCompilation(trials=trials, warmup=config.warmup, cancel=config.cancel, retry=config.retry)


DESCRIPTOR = PluginDescriptor(
    plugin="builtin/session-request-rate", version="1", scope="run",
    config_schema=SessionRequestRatePluginConfig, provides=("workload",),
    factory=SessionRequestRatePluginFactory(), source=__name__,
)


def register(catalog: IndependentPluginCatalog) -> None:
    catalog.register(DESCRIPTOR)


__all__ = ["DESCRIPTOR", "SessionRequestRatePluginConfig", "SessionRequestRatePluginFactory", "register"]
