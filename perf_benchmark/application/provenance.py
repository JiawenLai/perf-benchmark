"""Complete Run Provenance facts and canonical resume identity."""

from __future__ import annotations

import platform
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from perf_benchmark import __version__
from perf_benchmark.core.provenance import (
    RunProvenance as _CanonicalRunProvenance,
    canonical_hash,
)
from perf_benchmark.datasets.pipeline import dataset_manifest_dict
from perf_benchmark.engine.trial import SCHEDULING_CONTRACT_VERSION
from perf_benchmark.results.formulas import FORMULA_VERSION
from perf_benchmark.results.schema import PROJECTION_CONTRACT_VERSION

@dataclass(frozen=True, slots=True)
class RunProvenanceInputs:
    config: Any
    prepared: Any
    component_graph: Any
    scheduling_resolutions: Mapping[str, Any]
    selections: Mapping[str, Mapping[str, Any]]
    trial_bindings: tuple[Any, ...]
    diagnostics_probe: Mapping[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class RunProvenance(_CanonicalRunProvenance):
    @classmethod
    def build(cls, inputs: RunProvenanceInputs) -> RunProvenance:
        config = inputs.config
        redacted = config.redacted_dict()
        facts = {
            "metadata": config.metadata.model_dump(mode="json"),
            "effective_config": redacted,
            "effective_config_hash": canonical_hash(redacted),
            "execution_config_hash": execution_config_hash(redacted),
            "target_model": config.target.model,
            "server_diagnostics_probe": inputs.diagnostics_probe
            or {"status": "not-run"},
            "runtime": {
                "tool_version": __version__,
                "python_version": platform.python_version(),
                "platform": platform.platform(),
                "machine": platform.machine(),
                "processor": platform.processor(),
                "clock_anchor": {
                    "wall_time_ns": time.time_ns(),
                    "monotonic_ns": time.monotonic_ns(),
                },
            },
            "memory_bounds": runtime_memory_bounds(config.dataset, config.workload),
            "scheduling_contract_version": SCHEDULING_CONTRACT_VERSION,
            "projection_contract_version": PROJECTION_CONTRACT_VERSION,
            "projection_formula_version": FORMULA_VERSION,
            "scheduling": {},
            "components": {
                "protocol": inputs.component_graph.plugin("protocol-client").as_dict(),
                "workload": {
                    trial_id: [item.as_dict() for item in resolution.bindings]
                    for trial_id, resolution in inputs.scheduling_resolutions.items()
                },
                "request_middleware": [
                    {
                        "name": item.name,
                        "version": item.version,
                        "config": dict(item.config),
                    }
                    for item in inputs.component_graph.plugins("request-middleware")
                ],
            },
            "component_graph": inputs.component_graph.manifest(),
            "component_graph_hash": inputs.component_graph.manifest_hash(),
            "phase_order": ["warmup", "steady", "drain"],
            "snapshot_id": inputs.prepared.snapshot_id,
            "dataset": dataset_manifest_dict(inputs.prepared.manifest),
            "selection": dict(inputs.selections),
            "trial_plugins": [item.as_dict() for item in inputs.trial_bindings],
            "result_store": {
                "queue_size": config.results.queue_size,
                "batch_size": config.results.batch_size,
                "flush_interval_s": config.results.flush_interval_s,
            },
        }
        return cls(facts)

def runtime_memory_bounds(dataset, workload) -> dict[str, int | float]:
    active_sessions = getattr(
        workload, "active_sessions", getattr(workload, "max_active_sessions", 0)
    )
    context_mb = getattr(getattr(workload, "context", None), "max_mb", 0)
    return {
        "data_plane_budget_mb": dataset.memory_budget_mb,
        "prefetch_mb": dataset.prefetch_mb,
        "active_sessions": active_sessions,
        "per_session_context_mb": context_mb,
        "active_context_mb": active_sessions * context_mb,
    }


def execution_config_hash(config: Mapping[str, Any]) -> str:
    execution = dict(config)
    execution.pop("metadata", None)
    execution.pop("results", None)
    return canonical_hash(execution)
