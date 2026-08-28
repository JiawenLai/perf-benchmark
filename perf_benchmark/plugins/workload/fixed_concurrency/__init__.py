"""Fixed-concurrency Workload Plugin for the independent Plugin vertical slice."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, PositiveInt

from perf_benchmark.config.models import (
    ClosedLoopTrialsConfig,
    MeasuredCandidateDemand,
    RequestRetryConfig,
    ResponseCancellationConfig,
    TrialAllocationConfig,
    TrialPlannerPluginConfig,
    TrialSloConfig,
    TrialStopConfig,
    WarmupPlannerPluginConfig,
)
from perf_benchmark.plugins.contracts import (
    DefinitionCompileContext,
    WorkloadCompilation,
    canonical_workload_from_trials,
    private_component_manifest,
)
from perf_benchmark.plugins.workload.base import WorkloadPlugin


class FixedConcurrencyPluginConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    concurrency: PositiveInt
    measured_candidates_count: MeasuredCandidateDemand
    repetitions: PositiveInt = 1
    allocation: TrialAllocationConfig = Field(default_factory=TrialAllocationConfig)
    max_duration: str | None = None
    slo: TrialSloConfig | None = None
    stop: TrialStopConfig | None = None
    warmup: WarmupPlannerPluginConfig | None = None
    cancel: ResponseCancellationConfig | None = None
    retry: RequestRetryConfig | None = None


class FixedConcurrencyWorkloadPlugin(WorkloadPlugin):
    plugin = "fixed-concurrency"
    config_schema = FixedConcurrencyPluginConfig

    def create(
        self,
        config: FixedConcurrencyPluginConfig,
        _context: DefinitionCompileContext,
    ) -> WorkloadCompilation:
        trials: TrialPlannerPluginConfig = ClosedLoopTrialsConfig(
            concurrencies=(config.concurrency,),
            measured_candidates_count=config.measured_candidates_count,
            repetitions=config.repetitions,
            allocation=config.allocation,
            max_duration=config.max_duration,
            slo=config.slo,
            stop=config.stop,
        )
        return WorkloadCompilation(
            workload=canonical_workload_from_trials(trials),
            trials=trials,
            warmup=config.warmup,
            cancel=config.cancel,
            retry=config.retry,
            component_manifest=private_component_manifest(
                canonical_workload_from_trials(trials), trials, config.warmup
            ),
        )


PLUGIN = FixedConcurrencyWorkloadPlugin()
DESCRIPTOR = PLUGIN.descriptor()
FixedConcurrencyPluginFactory = FixedConcurrencyWorkloadPlugin


def register(catalog) -> None:
    PLUGIN.register(catalog)


from perf_benchmark.plugins.workload.fixed_concurrency import policies as policies  # noqa: E402

__all__ = [
    "DESCRIPTOR",
    "FixedConcurrencyPluginConfig",
    "FixedConcurrencyPluginFactory",
    "FixedConcurrencyWorkloadPlugin",
    "PLUGIN",
    "policies",
    "register",
]
