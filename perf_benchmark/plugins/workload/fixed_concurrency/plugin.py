"""Fixed-concurrency Workload Plugin for the independent Plugin vertical slice."""

from __future__ import annotations

from typing import Annotated

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PositiveInt,
    field_serializer,
    model_validator,
)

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
from perf_benchmark.plugins.host.contracts import (
    DefinitionCompileContext,
    WorkloadCompilation,
    canonical_workload_from_trials,
    private_component_manifest,
)
from perf_benchmark.plugins.workload.contract import WorkloadPlugin


def _coerce_concurrency_points(value):
    if isinstance(value, bool):
        raise ValueError(
            "workload concurrency must be a positive integer or a unique YAML list"
        )
    if isinstance(value, int):
        return value
    if isinstance(value, (list, tuple)):
        return tuple(value)
    return value


ConcurrencyPoints = Annotated[
    PositiveInt | tuple[PositiveInt, ...],
    BeforeValidator(_coerce_concurrency_points),
]


class FixedConcurrencyPluginConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    concurrency: ConcurrencyPoints
    measured_candidates_count: MeasuredCandidateDemand
    repetitions: PositiveInt = 1
    allocation: TrialAllocationConfig = Field(default_factory=TrialAllocationConfig)
    max_duration: str | None = None
    slo: TrialSloConfig | None = None
    stop: TrialStopConfig | None = None
    warmup: WarmupPlannerPluginConfig | None = None
    cancel: ResponseCancellationConfig | None = None
    retry: RequestRetryConfig | None = None

    @model_validator(mode="after")
    def unique_concurrency_points(self):
        points = _concurrency_tuple(self.concurrency)
        if not points:
            raise ValueError(
                "workload concurrency must be a positive integer or a unique YAML list"
            )
        if len(set(points)) != len(points):
            raise ValueError("workload concurrency points must be unique")
        return self

    @field_serializer("concurrency")
    def serialize_concurrency(self, value: int | tuple[int, ...]):
        if isinstance(value, int):
            return value
        return value[0] if len(value) == 1 else list(value)


def _concurrency_tuple(value: int | tuple[int, ...]) -> tuple[int, ...]:
    return (value,) if isinstance(value, int) else value


class FixedConcurrencyWorkloadPlugin(WorkloadPlugin):
    plugin = "fixed-concurrency"
    config_schema = FixedConcurrencyPluginConfig

    def create(
        self,
        config: FixedConcurrencyPluginConfig,
        _context: DefinitionCompileContext,
    ) -> WorkloadCompilation:
        trials: TrialPlannerPluginConfig = ClosedLoopTrialsConfig(
            concurrencies=_concurrency_tuple(config.concurrency),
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


__all__ = [
    "DESCRIPTOR",
    "FixedConcurrencyPluginConfig",
    "FixedConcurrencyPluginFactory",
    "FixedConcurrencyWorkloadPlugin",
    "PLUGIN",
    "register",
]
