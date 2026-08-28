from __future__ import annotations

import asyncio
from copy import deepcopy
import logging
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Awaitable, Callable

from pydantic import BaseModel

from perf_benchmark.plugins.host.catalog import frozen_catalog
from perf_benchmark.plugins.host.contracts import DefinitionCompileContext

from perf_benchmark.application.run.async_runtime import run_blocking
from perf_benchmark.application.preparation.canonical_protocol import validate_protocol_input_kind
from perf_benchmark.application.composition.assembly import (
    PluginGraph,
    RunSnapshot,
    build_plugin_graph,
    create_run_snapshot,
)
from perf_benchmark.application.preparation.dataset_lifecycle import PreparedDatasetScope
from perf_benchmark.application.preparation.dataset_preparation import (
    resolve_dataset_preparation_route,
    resolve_dataset_profile_binding,
)
from perf_benchmark.application.composition.scheduling_plan import (
    SchedulingResolution,
    resolve_scheduling_resolution,
)
from perf_benchmark.application.preparation.tokenization import (
    derive_tokenizer_requirement,
    load_resolved_token_counter,
    resolve_dataset_tokenizer,
)
from perf_benchmark.application.preparation.trial_assembly import (
    PreparedTrialRun,
    canonical_selection_config,
    prepare_trial_run,
)
from perf_benchmark.config import EffectiveConfig
from perf_benchmark.plugins.host.contracts import FrozenWorkloadCompilation
from perf_benchmark.core.models import WorkloadView
from perf_benchmark.datasets.preparation.routes import (
    PreparationBinding,
    ResolvedPreparationRoute,
    bind_resolved_tokenizer,
    preparation_binding,
    route_profile_binding,
)
from perf_benchmark.datasets.preparation.token_index import (
    candidate_tokenizer_required,
)
from perf_benchmark.datasets.preparation.media import MediaLimits
from perf_benchmark.datasets.preparation.construction import WorkloadConstruction

_LOG = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PreparationIntent:
    config: EffectiveConfig
    target_api_key: str = ""
    run_id: str | None = None


@dataclass(frozen=True, slots=True)
class ExecutionPlan:
    config: FrozenEffectiveConfig
    run_id: str
    prepared: object
    route: ResolvedPreparationRoute
    preparation_bindings: tuple[PreparationBinding, ...]
    prepared_dataset_identity: str
    prepared_workload_identities: tuple[str, ...]
    plugin_graph: PluginGraph
    workload_compilation: FrozenWorkloadCompilation
    run_snapshot: RunSnapshot
    trial_run: PreparedTrialRun
    scheduling_resolutions: tuple[tuple[str, SchedulingResolution], ...]
    diagnostics_probe: Mapping[str, object] | None
    scope: PreparedDatasetScope
    workload_view: WorkloadView
    execution_sequence_identities: tuple[str, ...]
    _released: bool = field(default=False, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "workload_view", WorkloadView(self.workload_view))
        if not isinstance(self.workload_compilation, FrozenWorkloadCompilation):
            raise TypeError("Execution Plan requires a frozen WorkloadCompilation")
        if not self.execution_sequence_identities:
            raise ValueError("Execution Plan requires frozen Execution Sequence identities")
        if self.diagnostics_probe is not None:
            object.__setattr__(
                self,
                "diagnostics_probe",
                _freeze_config_value(self.diagnostics_probe),
            )

    def release(self, primary_error: BaseException | None = None) -> tuple[BaseException, ...]:
        """Release every preparation artifact exactly once, preserving a primary error."""
        if self._released:
            _LOG.debug(
                "execution_plan_release_skip_already_released run_id=%s",
                getattr(self, "run_id", None),
            )
            return ()
        _LOG.info(
            "execution_plan_release_begin run_id=%s primary_error=%s",
            getattr(self, "run_id", None),
            None if primary_error is None else type(primary_error).__name__,
        )
        object.__setattr__(self, "_released", True)
        cleanup_errors: tuple[BaseException, ...] = ()
        try:
            cleanup_errors = tuple(self.trial_run.release_artifacts())
        except BaseException as error:
            cleanup_errors = (error,)
        try:
            self.scope.release(primary_error)
        except BaseException as error:
            cleanup_errors += (error,)
        scope_error = getattr(self.scope, "cleanup_error", None)
        if scope_error is not None and scope_error not in cleanup_errors:
            cleanup_errors += (scope_error,)
        if cleanup_errors and primary_error is not None:
            _attach_cleanup_failures(primary_error, cleanup_errors)
            return cleanup_errors
        if cleanup_errors:
            raise cleanup_errors[0]
        _LOG.info("execution_plan_release_complete run_id=%s cleanup_errors=0", self.run_id)
        return ()

    def next_trial(self):
        return self.trial_run.next_entry()

    def record_trial(self, entry, observation) -> None:
        self.trial_run.record(entry, observation)


class FrozenEffectiveConfig:
    __slots__ = ("_dump", "_values")

    def __init__(self, model: BaseModel) -> None:
        snapshot = model.model_copy(deep=True)
        object.__setattr__(
            self,
            "_values",
            MappingProxyType(
                {
                    name: _freeze_config_value(getattr(snapshot, name))
                    for name in type(snapshot).model_fields
                }
            ),
        )
        object.__setattr__(self, "_dump", snapshot.model_dump(mode="json"))

    def __getattr__(self, name: str):
        values = object.__getattribute__(self, "_values")
        if name in values:
            return values[name]
        raise AttributeError(name)

    def model_dump(self, *args, **kwargs):
        return deepcopy(object.__getattribute__(self, "_dump"))

    def __setattr__(self, _name: str, _value: object) -> None:
        raise AttributeError("Execution Plan config is immutable")

    def __repr__(self) -> str:
        return repr(object.__getattribute__(self, "_dump"))


def _freeze_config_value(value):
    if isinstance(value, BaseModel):
        return FrozenEffectiveConfig(value)
    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze_config_value(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_config_value(item) for item in value)
    if isinstance(value, (set, frozenset)):
        return frozenset(_freeze_config_value(item) for item in value)
    return value


def _attach_cleanup_failures(
    primary_error: BaseException, errors: tuple[BaseException, ...]
) -> None:
    """Keep cleanup diagnostics on the original failure without replacing it."""
    existing = getattr(primary_error, "cleanup_failures", ())
    primary_error.cleanup_failures = (*existing, *errors)
    add_note = getattr(primary_error, "add_note", None)
    if add_note is not None:
        add_note(
            "preparation cleanup failed: " + ", ".join(type(error).__name__ for error in errors)
        )


class WorkloadPreparer:
    def __init__(
        self,
        *,
        preflight_model: Callable[..., Awaitable[str]],
        probe_server_diagnostics: Callable[[PluginGraph, str], Awaitable[dict[str, object]]],
    ) -> None:
        self._preflight_model = preflight_model
        self._probe_server_diagnostics = probe_server_diagnostics
        self._scope: PreparedDatasetScope | None = None

    @property
    def scope(self) -> PreparedDatasetScope | None:
        return self._scope

    async def prepare(self, intent: PreparationIntent) -> ExecutionPlan:
        config = intent.config
        _LOG.info(
            "workload_preparation_begin requested_run_id=%s dataset_profile=%s workload=%s",
            intent.run_id,
            config.dataset.profile,
            getattr(config, "_workload_compilation", None).__class__.__name__,
        )
        _LOG.debug(
            "prepare_start profile=%s path=%s work_dir=%s",
            config.dataset.profile,
            config.dataset.path,
            config.dataset.work_dir,
        )
        profile_binding = resolve_dataset_profile_binding(config.dataset)
        workload_compilation = getattr(config, "_workload_compilation", None)
        if workload_compilation is None:
            raise ValueError("WorkloadCompilation is required before preparation")
        workload = workload_compilation.workload
        selection = canonical_selection_config(config)
        route = resolve_dataset_preparation_route(
            config.dataset,
            workload,
            profile_binding=profile_binding,
        )
        # Resolve all plugin bindings before model preflight or dataset I/O.
        # Invalid slot/config/capability input must fail at Run assembly.
        run_snapshot = create_run_snapshot(
            config,
            profile_binding=profile_binding,
            input_kind=route.input_kind,
            graph_builder=build_plugin_graph,
        )
        protocol_binding = run_snapshot.plugin_graph.plugin("protocol")
        validate_protocol_input_kind(
            route.input_kind, protocol_binding.plugin, protocol_binding.capabilities
        )
        requirement = derive_tokenizer_requirement(route)
        if not config.target.model:
            _LOG.debug("model_preflight_begin base_url=%s", config.target.base_url)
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
            catalog = frozen_catalog()
            protocol_activation = catalog.activate(
                {
                    "name": config.target.protocol.kind,
                    "plugin": f"{config.target.protocol.kind}",
                    "config": {
                        "base_url": config.target.base_url,
                        "model": config.target.model,
                        **config.target.protocol.model_dump(mode="json", exclude={"kind"}),
                        "extra_headers": config.target.extra_headers,
                        "extra_body": config.target.extra_body,
                    },
                },
                expected_scope="run",
            )
            provider = catalog.create_provider(
                protocol_activation, "protocol", DefinitionCompileContext(config.results.database)
            )
            object.__setattr__(config, "_protocol_provider", provider)
            run_snapshot = create_run_snapshot(
                config,
                profile_binding=route_profile_binding(route),
                input_kind=route.input_kind,
                graph_builder=build_plugin_graph,
            )
        else:
            _LOG.debug("model_preflight_skip model=%s", config.target.model)
        requested_dataset = config.dataset
        dataset = await run_blocking(
            resolve_dataset_tokenizer,
            requested_dataset,
            config.target.model,
            required=requirement.required,
        )
        config = config.model_copy(update={"dataset": dataset})
        route = bind_resolved_tokenizer(route, dataset.tokenizer)
        _LOG.debug(
            "dataset_prepare_begin work_dir=%s cache_policy=%s",
            config.dataset.work_dir,
            getattr(config.dataset.cache_policy, "value", config.dataset.cache_policy),
        )
        scope = await _acquire_scope(config.dataset, workload, route, global_seed=config.seed)
        self._scope = scope
        _LOG.debug(
            "dataset_prepare_complete snapshot=%s",
            scope.prepared.snapshot_id,
        )
        trial_run = None
        try:
            if selection.requires_input_token_index:
                _LOG.debug("candidate_tokenizer_scan_queued")
            if selection.requires_input_token_index and await run_blocking(
                candidate_tokenizer_required,
                scope.prepared.reference,
                WorkloadConstruction(scope.prepared.workload_view),
            ):
                dataset = await run_blocking(
                    resolve_dataset_tokenizer,
                    requested_dataset,
                    config.target.model,
                    required=True,
                )
                config = config.model_copy(update={"dataset": dataset})
                route = bind_resolved_tokenizer(route, dataset.tokenizer)
            run_snapshot = run_snapshot.with_configuration(config.model_dump(mode="json"))
            token_counter = await run_blocking(load_resolved_token_counter, dataset)
            _LOG.debug(
                "token_counter_ready identity=%s",
                getattr(token_counter, "resource_identity", None),
            )
            profile_binding = route_profile_binding(route)
            plugin_graph = run_snapshot.plugin_graph
            run_id = intent.run_id or uuid.uuid4().hex
            _LOG.debug(
                "selection_begin run_id=%s token_bounds=%s",
                run_id,
                selection.requires_input_token_index,
            )
            trial_run = await _prepare_trial_run(
                prepare_trial_run,
                scope.prepared,
                run_id=run_id,
                work_dir=config.results.database.parent / "selections",
                selection=selection,
                measured_demand=config.trials.measured_candidates_count,
                protocol=plugin_graph.plugin("protocol").plugin,
                protocol_capabilities=plugin_graph.plugin("protocol").capabilities,
                protocol_semantic_validator=plugin_graph.plugin("protocol").factory.input_validator,
                seed=config.seed,
                token_counter=token_counter,
                media_limits=MediaLimits(
                    max_item_bytes=config.dataset.media_max_item_bytes,
                    max_aggregate_bytes=config.dataset.media_max_aggregate_bytes,
                    max_items=config.dataset.media_max_items,
                    max_items_per_request=config.dataset.media_max_items_per_request,
                ),
                live_text_eligible=(
                    False
                    if profile_binding is None
                    else profile_binding.definition.capabilities.live_text_continuation
                ),
                workload_compilation=workload_compilation,
            )
            _LOG.debug(
                "selection_complete run_id=%s planned_trials=%s",
                run_id,
                len(trial_run.snapshot.initial_plans),
            )
            scheduling_resolutions = tuple(
                (
                    item.trial_id,
                    resolve_scheduling_resolution(
                        workload_compilation,
                        plugin_graph=plugin_graph,
                        workload_override=item.workload,
                    ),
                )
                for item in trial_run.snapshot.initial_plans
            )
            if not scheduling_resolutions:
                trial_config = workload_compilation.trials
                declared_capacities = getattr(trial_config, "point_capacities", ())
                max_capacity = max(
                    (value for value in declared_capacities if isinstance(value, int)),
                    default=0,
                )
                capacities = (
                    tuple(range(1, max_capacity + 1))
                    if trial_config.slo is not None and max_capacity
                    else declared_capacities
                )
                scheduling_resolutions = tuple(
                    (
                        _resolution_key(workload, capacity),
                        _resolve_capacity_resolution(
                            workload,
                            capacity,
                            plugin_graph,
                            workload_compilation,
                        ),
                    )
                    for capacity in capacities
                    if capacity is not None
                )
                if not scheduling_resolutions:
                    scheduling_resolutions = (
                        (
                            "adaptive-template",
                            resolve_scheduling_resolution(
                                workload_compilation,
                                plugin_graph=plugin_graph,
                                workload_override=workload,
                            ),
                        ),
                    )
            diagnostics = await self._probe_server_diagnostics(plugin_graph, intent.target_api_key)
            selections = trial_run.snapshot.selections
            _LOG.debug(
                "execution_plan_ready run_id=%s fact_store=%s",
                run_id,
                config.results.database,
            )
            plan = ExecutionPlan(
                config=FrozenEffectiveConfig(config),
                run_id=run_id,
                prepared=scope.prepared,
                route=route,
                preparation_bindings=_preparation_bindings(route),
                prepared_dataset_identity=scope.prepared.snapshot_id,
                prepared_workload_identities=tuple(
                    item.prepared_workload.artifact_identity for item in selections
                ),
                plugin_graph=plugin_graph,
                workload_compilation=workload_compilation.freeze(),
                run_snapshot=run_snapshot,
                trial_run=trial_run,
                scheduling_resolutions=scheduling_resolutions,
                diagnostics_probe=diagnostics,
                scope=scope,
                workload_view=_prepared_workload_view(selections),
                execution_sequence_identities=tuple(
                    item.prepared_workload.sequence_ids_hash for item in selections
                ),
            )
            _LOG.info(
                "workload_preparation_complete run_id=%s dataset=%s trials=%d "
                "scheduling_resolutions=%d",
                plan.run_id,
                plan.prepared_dataset_identity,
                len(plan.trial_run.snapshot.initial_plans),
                len(plan.scheduling_resolutions),
            )
            return plan
        except BaseException as error:
            cleanup_errors = () if trial_run is None else trial_run.release_artifacts()
            try:
                await run_blocking(scope.release, error)
            except BaseException as cleanup_error:
                cleanup_errors += (cleanup_error,)
            if cleanup_errors:
                error.cleanup_failures = (*getattr(error, "cleanup_failures", ()), *cleanup_errors)
            raise


def _preparation_bindings(route: ResolvedPreparationRoute) -> tuple[PreparationBinding, ...]:
    binding = preparation_binding(route)
    return () if binding is None else (binding,)


def _resolution_key(workload, capacity) -> str:
    if isinstance(capacity, int):
        return f"capacity:{capacity}"
    template_key = "adaptive-template"
    return template_key


def _resolve_capacity_resolution(workload, capacity, plugin_graph, compilation):
    if capacity is None:
        return resolve_scheduling_resolution(compilation, plugin_graph=plugin_graph)
    fields = ("concurrency", "max_active_sessions", "max_in_flight_requests")
    field = next((name for name in fields if hasattr(workload, name)), fields[-1])
    return resolve_scheduling_resolution(
        compilation,
        plugin_graph=plugin_graph,
        workload_override=workload.model_copy(update={field: capacity}),
    )


async def _acquire_scope(dataset, workload, route, *, global_seed: int):
    task = asyncio.create_task(
        asyncio.to_thread(
            PreparedDatasetScope.acquire,
            dataset,
            workload,
            route=route,
            global_seed=global_seed,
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


async def _prepare_trial_run(action, *args, **kwargs):
    task = asyncio.create_task(asyncio.to_thread(action, *args, **kwargs))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError as error:
        try:
            trial_run = await task
        except BaseException as preparation_error:
            if add_note := getattr(error, "add_note", None):
                add_note(f"trial preparation failed: {type(preparation_error).__name__}")
            if cleanup_errors := getattr(preparation_error, "cleanup_failures", ()):
                error.cleanup_failures = cleanup_errors
            raise error from None
        try:
            cleanup_errors = trial_run.release_artifacts()
        except BaseException as cleanup_error:
            cleanup_errors = (cleanup_error,)
        if cleanup_errors:
            error.cleanup_failures = cleanup_errors
        raise


__all__ = ["ExecutionPlan", "FrozenEffectiveConfig", "PreparationIntent", "WorkloadPreparer"]


def _prepared_workload_view(selections) -> WorkloadView:
    views = {item.prepared_workload.workload_view for item in selections}
    if len(views) != 1:
        raise ValueError("Execution Plan requires one frozen Workload View")
    return views.pop()
