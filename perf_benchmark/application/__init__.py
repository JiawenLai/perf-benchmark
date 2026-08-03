from __future__ import annotations

import asyncio
import hashlib
import json
import platform
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from perf_benchmark import __version__
from perf_benchmark.config import (
    AutoTokenizerConfig,
    EffectiveConfig,
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    InputTokenRangeSelectorPluginConfig,
    RemoteSyncConfig,
    SweepTrialPlannerPluginConfig,
)
from perf_benchmark.application.dataset_assembly import (
    resolve_dataset_assembly_plan,
    resolve_dataset_assembly_source,
)
from perf_benchmark.datasets.pipeline.composition import build_dataset_components
from perf_benchmark.datasets.pipeline import (
    DatasetPipeline,
    DatasetPrepareConfig,
    dataset_manifest_dict,
)
from perf_benchmark.datasets.pipeline.store import connect as connect_dataset_store
from perf_benchmark.datasets.pipeline.selection_artifacts import selection_manifest_dict
from perf_benchmark.application.components import (
    ComponentGraph,
    build_component_graph,
    freeze_plugin_registries,
)
from perf_benchmark.application.scheduling import resolve_scheduling_resolution
from perf_benchmark.application.async_runtime import run_blocking
from perf_benchmark.protocols.discovery import preflight_model
from perf_benchmark.protocols.server_diagnostics import (
    DiagnosticReport,
    ServerDiagnosticFactory,
)
from perf_benchmark.protocols.plugins import (
    build_protocol_client,
)
from perf_benchmark.application.tokenization import resolve_dataset_tokenizer
from perf_benchmark.application.trial_assembly import (
    prepare_trial_run,
)
from perf_benchmark.application.tuner import CapacitySearchSnapshot, TrialObservation
from perf_benchmark.application.phase_execution import (
    TrialApplicationResult,
    TrialPhaseExecutor,
)
from perf_benchmark.results.ingestion import (
    PersistedFactIngestion,
)
from perf_benchmark.results.schema import ResultDatabase
from perf_benchmark.results.post_run import result_sink_binding
from perf_benchmark.results.post_process import PostProcessExecutions, ResolvedResultSink
from perf_benchmark.results.export_execution import execute_export
from perf_benchmark.results.run_projection import complete_run_projection
from perf_benchmark.results.models import MYSQL_POST_PROCESS_KIND, TrialSummary, trial_metric_values
from perf_benchmark.engine.trial import SCHEDULING_CONTRACT_VERSION


@dataclass(frozen=True, slots=True)
class ApplicationResult:
    run_id: str
    trials: tuple[TrialApplicationResult, ...]
    result_db: Path
    capacity_search: CapacitySearchSnapshot | None = None

    @property
    def trial_id(self) -> str:
        return self._single().trial_id

    @property
    def summary(self) -> TrialSummary:
        return self._single().summary

    def _single(self) -> TrialApplicationResult:
        if len(self.trials) != 1:
            raise ValueError("run contains multiple trials; use result.trials")
        return self.trials[0]


async def run_benchmark(config: EffectiveConfig) -> ApplicationResult:
    freeze_plugin_registries()
    component_graph = build_component_graph(config)
    deferred_tokenizer = (
        isinstance(config.dataset.tokenizer, AutoTokenizerConfig)
        and not config.target.model
    )
    requested_dataset = config.dataset
    prepared_dataset = (
        config.dataset.model_copy(update={"tokenizer": None})
        if deferred_tokenizer
        else await run_blocking(
            resolve_dataset_tokenizer,
            config.dataset,
            config.target.model,
        )
    )
    config = config.model_copy(
        update={
            "dataset": prepared_dataset,
        }
    )
    component_graph = build_component_graph(config)
    run_id = uuid.uuid4().hex
    pipeline, prepare_config, prepared = await run_blocking(
        prepare_dataset,
        config.dataset,
        config.workload,
        component_graph=component_graph,
    )
    try:
        if (
            deferred_tokenizer
            and _eligibility_requires_tokenizer(config)
            and not await run_blocking(_prepared_input_tokens_are_complete, prepared)
        ):
            raise ValueError(
                "exact preparation cannot resolve token eligibility from prepared facts while "
                "dataset.tokenizer.kind='auto' and target.model is empty; configure an explicit "
                "target model or exact local tokenizer"
            )
        trial_run = await run_blocking(
            prepare_trial_run,
            prepared,
            run_id=run_id,
            work_dir=config.results.database.parent / "selections",
            selection=config.selection,
            workload=config.workload,
            trials=config.trials,
            warmup=config.warmup,
            capacity_criteria=config.quality.capacity,
            capacity_logic=config.quality.capacity_logic,
            component_graph=component_graph,
        )
        model = await preflight_model(
            config.target.base_url,
            config.target.model,
            config.target.api_key.get_secret_value(),
            config.target.extra_headers,
            config.target.protocol.timeout_s,
        )
        resolved_dataset = (
            await run_blocking(resolve_dataset_tokenizer, requested_dataset, model)
            if deferred_tokenizer
            else config.dataset
        )
        config = config.model_copy(
            update={
                "target": config.target.model_copy(update={"model": model}),
                "dataset": resolved_dataset,
            }
        )
        component_graph = build_component_graph(
            config.model_copy(update={"dataset": prepared_dataset})
        )
        preparation = trial_run.snapshot
        diagnostics_probe, diagnostic_factories = await _probe_server_diagnostics(
            component_graph
        )
        if config.results.remote_enabled:
            await asyncio.to_thread(
                _check_mysql_connection,
                config.results.configured_mysql_sink,
                component_graph.plugin("result-sink"),
            )
        return await _run_prepared_benchmark(
            config,
            run_id,
            prepared,
            component_graph,
            trial_run,
            diagnostics_probe,
            diagnostic_factories,
            preparation.selection_component_graphs,
        )
    finally:
        await run_blocking(pipeline.release, prepared, prepare_config)


def _eligibility_requires_tokenizer(config: EffectiveConfig) -> bool:
    return any(
        isinstance(selector, InputTokenRangeSelectorPluginConfig)
        for selector in config.selection.selectors
    ) or (
        isinstance(config.trials, SweepTrialPlannerPluginConfig)
        and bool(config.trials.length_pairs)
    )


def _prepared_input_tokens_are_complete(prepared) -> bool:
    with connect_dataset_store(prepared.store_uri, read_only=True) as connection:
        return bool(
            connection.execute(
                "SELECT NOT EXISTS(SELECT 1 FROM workload_units WHERE input_tokens IS NULL)"
            ).fetchone()[0]
        )


def prepare_dataset(dataset, workload, *, cache_policy: str | None = None, component_graph=None):
    plan = (
        resolve_dataset_assembly_plan(dataset, workload)
        if component_graph is None
        else component_graph.dataset_plan()
    )
    source = resolve_dataset_assembly_source(dataset)
    components = build_dataset_components(plan)
    freeze_plugin_registries()
    pipeline = DatasetPipeline(
        components.reader,
        components.normalizer,
        components.builder,
        components.transforms,
        plugin_bindings=components.bindings,
    )
    prepare_config = DatasetPrepareConfig(
        work_dir=dataset.work_dir,
        memory_budget_mb=dataset.memory_budget_mb,
        ingest_batch_rows=dataset.ingest_batch_rows,
        ingest_batch_bytes=dataset.ingest_batch_bytes,
        cache_policy=cache_policy or dataset.cache_policy,
        cache_ttl_hours=dataset.cache_ttl_hours,
        max_work_db_bytes=dataset.max_work_db_bytes,
    )
    return pipeline, prepare_config, pipeline.prepare(source, prepare_config)


async def _run_prepared_benchmark(
    config: EffectiveConfig,
    run_id: str,
    prepared,
    component_graph: ComponentGraph,
    trial_run,
    diagnostics_probe: dict[str, object] | None = None,
    diagnostic_factories: tuple[ServerDiagnosticFactory, ...] = (),
    selection_component_graphs: tuple[tuple[str, ComponentGraph], ...] = (),
) -> ApplicationResult:
    ingestion = PersistedFactIngestion(
        ResultDatabase(config.results.database),
        batch_size=config.results.batch_size,
        flush_interval_s=config.results.flush_interval_s,
        queue_size=config.results.queue_size,
        secret_values=tuple(
            value
            for value in (
                config.target.api_key.get_secret_value(),
                *config.target.extra_headers.values(),
                (
                    config.results.configured_mysql_sink.password.get_secret_value()
                    if config.results.configured_mysql_sink is not None
                    else None
                ),
            )
            if value
        ),
    )
    post_process = PostProcessExecutions(ingestion.database)
    preparation = trial_run.snapshot
    plans = preparation.initial_plans
    scheduling_resolutions = {
        plan.trial_id: resolve_scheduling_resolution(plan.workload) for plan in plans
    }
    selections = {
        selection.selection_id: selection_manifest_dict(selection.manifest)
        for selection in preparation.selections
    }
    trial_bindings = preparation.plugin_bindings
    await run_blocking(
        ingestion.begin_run,
        run_id,
        effective_config=(redacted := config.redacted_dict()),
        manifest={
            "metadata": config.metadata.model_dump(mode="json"),
            "effective_config": redacted,
            "effective_config_hash": hashlib.sha256(
                json.dumps(redacted, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest(),
            "target_model": config.target.model,
            "server_diagnostics_probe": diagnostics_probe or {"status": "not-run"},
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
            "memory_bounds": _runtime_memory_bounds(config.dataset, config.workload),
            "scheduling_contract_version": SCHEDULING_CONTRACT_VERSION,
            "scheduling": {},
            "components": {
                "protocol": component_graph.plugin("protocol-client").as_dict(),
                "workload": {
                    trial_id: [item.as_dict() for item in resolution.bindings]
                    for trial_id, resolution in scheduling_resolutions.items()
                },
                "request_middleware": [
                    {
                        "name": item.name,
                        "version": item.version,
                        "config": dict(item.config),
                    }
                    for item in component_graph.plugins("request-middleware")
                ],
            },
            "component_graph": component_graph.manifest(),
            "component_graph_hash": component_graph.manifest_hash(),
            "phase_order": ["warmup", "steady", "drain"],
            "snapshot_id": prepared.snapshot_id,
            "dataset": dataset_manifest_dict(prepared.manifest),
            "selection": selections,
            "trial_preparation": _trial_preparation_manifest(
                prepared.snapshot_id, preparation, selection_component_graphs
            ),
            "trial_plugins": [item.as_dict() for item in trial_bindings],
            "result_store": {
                "queue_size": config.results.queue_size,
                "batch_size": config.results.batch_size,
                "flush_interval_s": config.results.flush_interval_s,
            },
        },
    )
    trials, capacity_search, client = [], None, None
    try:
        client = build_protocol_client(
            config.target,
            timeout_s=config.target.protocol.timeout_s,
            max_connections=preparation.max_in_flight_requests
            or max(
                getattr(workload, "max_in_flight_requests", None)
                or getattr(workload, "concurrency", 1)
                for workload in (tuple(plan.workload for plan in plans) or (config.workload,))
            ),
            protocol=component_graph.plugin("protocol-client"),
            middlewares=tuple(
                item.factory for item in component_graph.plugins("request-middleware")
            ),
        )
        phase_executor = TrialPhaseExecutor(
            run_id=run_id,
            config=config,
            ingestion=ingestion,
            client=client,
            component_graph=component_graph,
            scheduling_resolutions=scheduling_resolutions,
            server_diagnostics=diagnostic_factories,
        )

        while (entry := await run_blocking(trial_run.next_entry)) is not None:
            trial = await phase_executor.execute(entry.plan, entry.selection)
            trials.append(trial)
            if trial.summary is not None:
                trial_run.record(
                    entry,
                    TrialObservation(
                        trial.summary.capacity.passed,
                        trial.summary.sweep_guard.passed,
                        trial_metric_values(trial.summary),
                    ),
                )
        capacity_search = trial_run.snapshot.capacity_search
        await run_blocking(
            complete_run_projection,
            ingestion.database,
            run_id,
            (MYSQL_POST_PROCESS_KIND,) if config.results.remote_enabled else (),
        )
    except BaseException as error:
        await run_blocking(ingestion.fail_run, run_id, error)
        raise
    finally:
        if client is not None:
            await client.close()
    result = ApplicationResult(
        run_id,
        tuple(trials),
        config.results.database,
        capacity_search,
    )
    for reporter in component_graph.plugins("reporter"):
        await run_blocking(reporter.factory, result, config)
    for exporter in component_graph.plugins("exporter"):
        await run_blocking(
            execute_export,
            ingestion.database.path,
            exporter,
            exporter.config["output"],
            run_ids=(run_id,),
        )
    if config.results.remote_enabled:
        await _sync_mysql_outbox(
            post_process,
            run_id,
            config.results.configured_mysql_sink,
            component_graph.plugin("result-sink"),
        )
    return result


def _trial_preparation_manifest(
    snapshot_id: str,
    preparation,
    selection_component_graphs: tuple[tuple[str, ComponentGraph], ...],
) -> dict[str, object]:
    selection_by_trial = dict(preparation.trial_selection_ids)
    return {
        "prepared_snapshot_id": snapshot_id,
        "selection_component_graphs": {
            selection_id: {
                "component_graph": graph.manifest(),
                "component_graph_hash": graph.manifest_hash(),
            }
            for selection_id, graph in selection_component_graphs
        },
        "trials": [
            {
                "trial_id": plan.trial_id,
                "selection_id": selection_by_trial[plan.trial_id],
                "workload_kind": plan.workload.kind,
                "configured_target": _configured_fixed_target(plan.workload),
                "point_id": plan.point_id,
                "repetition_index": plan.repetition_index,
                "input_condition": plan.input_condition,
                "output_tokens": plan.output_tokens,
                "allocation_hash": plan.allocation_hash,
                "warmup": {
                    "start": plan.allocation.warmup.start,
                    "count": plan.allocation.warmup.count,
                    "ids_hash": plan.allocation.warmup_ids_hash,
                },
                "measured": {
                    "start": plan.allocation.measured.start,
                    "count": plan.allocation.measured.count,
                    "ids_hash": plan.allocation.measured_ids_hash,
                },
            }
            for plan in preparation.initial_plans
        ],
    }


def _configured_fixed_target(workload) -> int | None:
    if isinstance(workload, FixedConcurrencyConfig):
        return workload.concurrency
    if isinstance(workload, FixedActiveSessionsConfig):
        return workload.active_sessions
    return None


def _runtime_memory_bounds(dataset, workload) -> dict[str, int | float]:
    active_sessions, context_mb = (
        getattr(workload, "active_sessions", getattr(workload, "max_active_sessions", 0)),
        getattr(getattr(workload, "context", None), "max_mb", 0),
    )
    return {
        "data_plane_budget_mb": dataset.memory_budget_mb,
        "prefetch_mb": dataset.prefetch_mb,
        "active_sessions": active_sessions,
        "per_session_context_mb": context_mb,
        "active_context_mb": active_sessions * context_mb,
    }


async def _probe_server_diagnostics(
    component_graph: ComponentGraph,
) -> tuple[DiagnosticReport, tuple[ServerDiagnosticFactory, ...]]:
    probes: DiagnosticReport = {}
    enabled: list[ServerDiagnosticFactory] = []
    for binding in component_graph.plugins("server-diagnostics"):
        collector = binding.factory()
        result = await collector.probe()
        probes[collector.binding_id] = {"plugin": collector.name, **result}
        if result.get("reason") is None:
            enabled.append(binding.factory)
    report = {"status": "disabled"} if not probes else {"plugins": probes}
    return report, tuple(enabled)


async def _sync_mysql_outbox(
    executions: PostProcessExecutions,
    run_id: str,
    config: RemoteSyncConfig,
    plugin=None,
) -> bool:
    try:
        return (
            await asyncio.to_thread(_deliver_mysql_outbox, executions, run_id, config, plugin)
        ).failed == 0
    except Exception:
        return False


def _check_mysql_connection(config: RemoteSyncConfig, plugin=None) -> None:
    (plugin or result_sink_binding(MYSQL_POST_PROCESS_KIND, config)).factory(
        config
    ).check_connection()


def _deliver_mysql_outbox(
    executions: PostProcessExecutions,
    run_id: str,
    config: RemoteSyncConfig,
    plugin=None,
):
    binding = plugin or result_sink_binding(MYSQL_POST_PROCESS_KIND, config)
    try:
        deliver = binding.factory(config).deliver
    except Exception as error:
        executions.fail(executions.start(run_id, MYSQL_POST_PROCESS_KIND, binding), error)
        raise
    return executions.sync_pending({MYSQL_POST_PROCESS_KIND: ResolvedResultSink(binding, deliver)})
