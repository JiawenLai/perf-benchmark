"""Chassis-owned contract values for the public Plugin Definition seam."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from perf_benchmark.datasets.selection_config import SelectionConfigModel


@dataclass(frozen=True, slots=True)
class DefinitionCompileContext:
    fact_store_database: Path


@dataclass(frozen=True, slots=True)
class WorkloadCompilation:
    trials: Any
    warmup: Any | None
    cancel: Any | None
    retry: Any | None


@dataclass(frozen=True, slots=True)
class SelectionCompilation:
    """Chassis-owned Selection contract produced by one Activation."""

    config: SelectionConfigModel
    policy_identity: str = "selection-policy-v1"

    def __post_init__(self) -> None:
        if not self.policy_identity:
            raise ValueError("Selection policy identity must not be empty")
        object.__setattr__(self, "config", SelectionConfigModel.model_validate(self.config))


CANONICAL_CONTRACT_TYPES = {
    "dataset": object,
    "workload": object,
    "selection": SelectionCompilation,
    "protocol": object,
    "selection": object,
    "telemetry": object,
    "analyzer": object,
    "exporter": object,
    "reporter": object,
    "result-sink": object,
}
