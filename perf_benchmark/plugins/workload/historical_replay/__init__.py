"""Historical-replay Workload Plugin for the independent Plugin catalog."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveFloat, PositiveInt

from perf_benchmark.config.models import (
    HistoricalTrialsConfig,
    MeasuredCandidateDemand,
    RequestRetryConfig,
    ResponseCancellationConfig,
    TrialAllocationConfig,
    TrialSloConfig,
    TrialStopConfig,
    TrialPlannerPluginConfig,
    WarmupPlannerPluginConfig,
)
from perf_benchmark.plugins.contracts import (
    DefinitionCompileContext,
    WorkloadCompilation,
    canonical_workload_from_trials,
    private_component_manifest,
)
from perf_benchmark.plugins.workload.base import WorkloadPlugin


class HistoricalReplayPluginConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    time_scale: PositiveFloat = 1.0
    max_in_flight_requests: PositiveInt | Literal["unlimited"]
    measured_candidates_count: MeasuredCandidateDemand
    repetitions: PositiveInt = 1
    allocation: TrialAllocationConfig = Field(default_factory=TrialAllocationConfig)
    max_duration: str | None = None
    slo: TrialSloConfig | None = None
    stop: TrialStopConfig | None = None
    warmup: WarmupPlannerPluginConfig | None = None
    cancel: ResponseCancellationConfig | None = None
    retry: RequestRetryConfig | None = None


class HistoricalReplayWorkloadPlugin(WorkloadPlugin):
    plugin = "historical-replay"
    config_schema = HistoricalReplayPluginConfig

    def create(
        self, config: HistoricalReplayPluginConfig, _context: DefinitionCompileContext
    ) -> WorkloadCompilation:
        trials: TrialPlannerPluginConfig = HistoricalTrialsConfig(
            time_scale=config.time_scale,
            concurrencies=config.max_in_flight_requests,
            measured_candidates_count=config.measured_candidates_count,
            repetitions=config.repetitions,
            allocation=config.allocation,
            max_duration=config.max_duration,
            slo=config.slo,
            stop=config.stop,
        )
        workload = canonical_workload_from_trials(trials)
        return WorkloadCompilation(
            workload=workload,
            trials=trials,
            warmup=config.warmup,
            cancel=config.cancel,
            retry=config.retry,
            component_manifest=private_component_manifest(workload, trials, config.warmup),
        )


PLUGIN = HistoricalReplayWorkloadPlugin()
DESCRIPTOR = PLUGIN.descriptor()
HistoricalReplayPluginFactory = HistoricalReplayWorkloadPlugin


def register(catalog) -> None:
    PLUGIN.register(catalog)


from perf_benchmark.plugins.workload.historical_replay import policies as policies  # noqa: E402

__all__ = [
    "DESCRIPTOR",
    "HistoricalReplayPluginConfig",
    "HistoricalReplayPluginFactory",
    "HistoricalReplayWorkloadPlugin",
    "PLUGIN",
    "policies",
    "register",
]
