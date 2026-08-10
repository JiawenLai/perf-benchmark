# Complete Run Provenance facts for reproducible result interpretation.

from __future__ import annotations

import platform
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from perf_benchmark import __version__
from perf_benchmark.application.assembly import ComponentGraph
from perf_benchmark.application.scheduling import SchedulingResolution
from perf_benchmark.application.trial_assembly import (
    PreparationSnapshot,
    canonical_execution_workload,
)
from perf_benchmark.config import EffectiveConfig
from perf_benchmark.core.provenance import (
    RunProvenance as _CanonicalRunProvenance,
    canonical_hash,
)
from perf_benchmark.core.diagnostics import sanitize_persisted
from perf_benchmark.core.models import PreparedDataset
from perf_benchmark.datasets.pipeline import dataset_manifest_dict
from perf_benchmark.datasets.pipeline.selection_artifacts import selection_manifest_dict
from perf_benchmark.datasets.preparation.routes import (
    PreparationBinding,
    ResolvedPreparationRoute,
)
from perf_benchmark.engine.trial import SCHEDULING_CONTRACT_VERSION
from perf_benchmark.results.formulas import FORMULA_VERSION
from perf_benchmark.results.schema import PROJECTION_CONTRACT_VERSION

_EXECUTION_EXCLUDED = frozenset(("metadata", "results"))


@dataclass(frozen=True, slots=True)
class RunProvenanceInputs:
    config: EffectiveConfig
    prepared: PreparedDataset
    component_graph: ComponentGraph
    preparation: PreparationSnapshot
    route: ResolvedPreparationRoute
    preparation_bindings: tuple[PreparationBinding, ...]
    scheduling_resolutions: Mapping[str, SchedulingResolution]
    diagnostics_probe: Mapping[str, Any] | None = None


class RunProvenance(_CanonicalRunProvenance):
    @classmethod
    def build(cls, inputs: RunProvenanceInputs) -> RunProvenance:
        config = inputs.config
        effective_config = sanitize_persisted(config.model_dump(mode="json"))
        assert isinstance(effective_config, dict)
        facts = {
            "metadata": effective_config["metadata"],
            "effective_config": effective_config,
            "effective_config_hash": canonical_hash(effective_config),
            "execution_config_hash": execution_config_hash(effective_config),
            "target_model": config.target.model,
            "server_diagnostics_probe": inputs.diagnostics_probe or {"status": "not-run"},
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
            "memory_bounds": runtime_memory_bounds(
                config.dataset, canonical_execution_workload(config)
            ),
            "preparation_route": {
                "kind": inputs.route.kind.value,
                "output_kind": inputs.route.input_kind.value,
                "bindings": [
                    binding.as_dict() for binding in inputs.preparation_bindings
                ],
            },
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
            "selection": {
                item.selection_id: {
                    **selection_manifest_dict(item.manifest),
                    "snapshot_id": item.snapshot_id,
                    "selection_artifact_identity": item.selection_artifact_identity,
                    "prepared_workload_identity": item.prepared_workload.artifact_identity,
                }
                for item in inputs.preparation.selections
            },
            "trial_plugins": [item.as_dict() for item in inputs.preparation.plugin_bindings],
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
    return canonical_hash(
        {key: value for key, value in config.items() if key not in _EXECUTION_EXCLUDED}
    )
