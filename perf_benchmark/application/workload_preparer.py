"""Async application boundary for the complete Workload Preparation stage."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Awaitable, Callable

from perf_benchmark.application.async_runtime import run_blocking
from perf_benchmark.application.components import ComponentGraph, build_component_graph
from perf_benchmark.application.dataset_lifecycle import PreparedDatasetScope
from perf_benchmark.application.dataset_preparation import (
    resolve_dataset_profile_binding,
)
from perf_benchmark.application.tokenization import (
    derive_tokenizer_requirement,
    resolve_dataset_tokenizer,
)
from perf_benchmark.application.trial_assembly import (
    PreparedTrialRun,
    canonical_execution_workload,
    canonical_selection_config,
    prepare_trial_run,
)
from perf_benchmark.config import EffectiveConfig
from perf_benchmark.datasets.preparation.routes import (
    ResolvedSlotBinding,
)


@dataclass(frozen=True, slots=True)
class PreparationIntent:
    config: EffectiveConfig
    target_api_key: str = ""


@dataclass(frozen=True, slots=True)
class ExecutionPlan:
    config: EffectiveConfig
    run_id: str
    prepared: object
    profile_binding: ResolvedSlotBinding | None
    component_graph: ComponentGraph
    trial_run: PreparedTrialRun
    diagnostics_probe: dict[str, object] | None
    scope: PreparedDatasetScope


class WorkloadPreparer:
    def __init__(
        self,
        *,
        preflight_model: Callable[..., Awaitable[str]],
        probe_server_diagnostics: Callable[[ComponentGraph], Awaitable[dict[str, object]]],
    ) -> None:
        self._preflight_model = preflight_model
        self._probe_server_diagnostics = probe_server_diagnostics
        self._scope: PreparedDatasetScope | None = None

    @property
    def scope(self) -> PreparedDatasetScope | None:
        return self._scope

    async def prepare(self, intent: PreparationIntent) -> ExecutionPlan:
        config = intent.config
        profile_binding = resolve_dataset_profile_binding(config.dataset)
        workload = canonical_execution_workload(config)
        selection = canonical_selection_config(config)
        requirement = derive_tokenizer_requirement(
            config.dataset,
            workload,
            selection,
            config.trials,
            profile_binding=profile_binding,
        )
        dataset = await run_blocking(
            resolve_dataset_tokenizer,
            config.dataset,
            config.target.model,
            required=requirement.required,
        )
        config = config.model_copy(update={"dataset": dataset})
        # Preparation freezes topology and capabilities only. Runtime credentials
        # are intentionally supplied later by Load Execution and never retained in
        # the immutable Execution Plan.
        component_graph = build_component_graph(
            config, profile_binding=profile_binding
        )
        scope = await run_blocking(
            PreparedDatasetScope.acquire,
            config.dataset,
            workload,
            profile_binding=profile_binding,
            component_graph=component_graph,
        )
        self._scope = scope
        run_id = uuid.uuid4().hex
        trial_run = await run_blocking(
            prepare_trial_run,
            scope.prepared,
            run_id=run_id,
            work_dir=config.results.database.parent / "selections",
            selection=selection,
            measured_demand=config.trials.measured_candidates_count,
            workload=workload,
            capacity_criteria=config.quality.capacity,
            capacity_logic=config.quality.capacity_logic,
            component_graph=component_graph,
            protocol=component_graph.plugin("protocol-client").name,
            protocol_capabilities=component_graph.plugin("protocol-client").capabilities,
            seed=config.seed,
        )
        model = await self._preflight_model(
            config.target.base_url,
            config.target.model,
            intent.target_api_key,
            config.target.extra_headers,
            config.target.protocol.timeout_s,
        )
        config = config.model_copy(
            update={"target": config.target.model_copy(update={"model": model})}
        )
        diagnostics_graph = build_component_graph(
            config,
            profile_binding=profile_binding,
            target_api_key=intent.target_api_key,
        )
        diagnostics = await self._probe_server_diagnostics(diagnostics_graph)
        component_graph = build_component_graph(
            config, profile_binding=profile_binding
        )
        return ExecutionPlan(
            config,
            run_id,
            scope.prepared,
            profile_binding,
            component_graph,
            trial_run,
            diagnostics,
            scope,
        )


__all__ = ["ExecutionPlan", "PreparationIntent", "WorkloadPreparer"]
