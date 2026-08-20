"""Chassis-owned contract values for the public Plugin Definition seam."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class DefinitionCompileContext:
    fact_store_database: Path


@dataclass(frozen=True, slots=True)
class WorkloadCompilation:
    trials: Any
    warmup: Any | None
    cancel: Any | None
    retry: Any | None


CANONICAL_CONTRACT_TYPES = {
    "dataset": object,
    "workload": object,
    "protocol": object,
    "selection": object,
    "telemetry": object,
    "analyzer": object,
    "exporter": object,
    "reporter": object,
    "result-sink": object,
}
