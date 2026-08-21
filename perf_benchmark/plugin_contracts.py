"""Chassis-owned contract values for the public Plugin Definition seam."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from perf_benchmark.config.models import (
    DatasetConfig,
    RequestRetryConfig,
    ResponseCancellationConfig,
    TargetConfig,
    TrialPlannerPluginConfig,
    WarmupPlannerPluginConfig,
)
from perf_benchmark.datasets.selection_config import SelectionConfigModel


@dataclass(frozen=True, slots=True)
class DefinitionCompileContext:
    fact_store_database: Path


@dataclass(frozen=True, slots=True)
class WorkloadCompilation:
    trials: TrialPlannerPluginConfig
    warmup: WarmupPlannerPluginConfig | None
    cancel: ResponseCancellationConfig | None
    retry: RequestRetryConfig | None


@dataclass(frozen=True, slots=True)
class SelectionCompilation:
    """Chassis-owned Selection contract produced by one Activation."""

    config: SelectionConfigModel

    def __post_init__(self) -> None:
        object.__setattr__(self, "config", SelectionConfigModel.model_validate(self.config))


CANONICAL_CONTRACT_TYPES = {
    "dataset": DatasetConfig,
    "workload": WorkloadCompilation,
    "selection": SelectionCompilation,
    "protocol": TargetConfig,
    "telemetry": object,
    "analyzer": object,
    "exporter": object,
    "reporter": object,
    "result-sink": object,
}
