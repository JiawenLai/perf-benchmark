"""Async application boundary for the complete Workload Preparation stage."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from typing import Awaitable, Callable

from perf_benchmark.application.async_runtime import run_blocking
from perf_benchmark.application.components import ComponentGraph, build_component_graph
from perf_benchmark.application.dataset_lifecycle import PreparedDatasetScope
from perf_benchmark.application.dataset_preparation import (
    resolve_dataset_preparation_route,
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
    PreparationBinding,
    ResolvedPreparationRoute,
    preparation_binding,
    route_profile_binding,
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
    route: ResolvedPreparationRoute
    preparation_bindings: tuple[PreparationBinding, ...]
    prepared_dataset_identity: str
    selection_identities: tuple[str, ...]
    prepared_workload_identities: tuple[str, ...]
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
            selection,
            profile_binding=profile_binding,
        )
        dataset = await run_blocking(
            resolve_dataset_tokenizer,
            config.dataset,
            config.target.model,
            required=requirement.required,
        )
        config = config.model_copy(update={"dataset": dataset})
        route = resolve_dataset_preparation_route(
            config.dataset,
            workload,
            profile_binding=profile_binding,
        )
        profile_binding = route_profile_binding(route)
        # Preparation freezes topology and capabilities only. Runtime credentials
        # are intentionally supplied later by Load Execution and never retained in
        # the immutable Execution Plan.
        component_graph = build_component_graph(
            config, profile_binding=profile_binding
        )
        scope = await _acquire_scope(config.dataset, workload, route)
        self._scope = scope
        trial_run = None
        try:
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
            selections = trial_run.snapshot.selections
            return ExecutionPlan(
                config=config,
                run_id=run_id,
                prepared=scope.prepared,
                route=route,
                preparation_bindings=_preparation_bindings(route),
                prepared_dataset_identity=scope.prepared.snapshot_id,
                selection_identities=tuple(item.selection_id for item in selections),
                prepared_workload_identities=tuple(
                    item.prepared_workload_identity for item in selections
                ),
                component_graph=component_graph,
                trial_run=trial_run,
                diagnostics_probe=diagnostics,
                scope=scope,
            )
        except BaseException as error:
            cleanup_errors = (
                () if trial_run is None else trial_run.release_artifacts()
            )
            try:
                await run_blocking(scope.release, error)
            except BaseException as cleanup_error:
                cleanup_errors += (cleanup_error,)
            if cleanup_errors:
                error.cleanup_failures = (
                    *getattr(error, "cleanup_failures", ()), *cleanup_errors
                )
            raise


def _preparation_bindings(route: ResolvedPreparationRoute) -> tuple[PreparationBinding, ...]:
    binding = preparation_binding(route)
    return () if binding is None else (binding,)


async def _acquire_scope(dataset, workload, route):
    task = asyncio.create_task(
        asyncio.to_thread(
            PreparedDatasetScope.acquire, dataset, workload, route=route
        )
    )
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError as error:
        try:
            scope = await task
        except BaseException as acquire_error:
            if add_note := getattr(error, "add_note", None):
                add_note(f"scope acquisition failed: {type(acquire_error).__name__}")
            raise error from None
        try:
            await asyncio.to_thread(scope.release, error)
        except BaseException as cleanup_error:
            error.cleanup_failures = (cleanup_error,)
        raise


__all__ = [
    "ExecutionPlan", "PreparationIntent", "WorkloadPreparer"
]
