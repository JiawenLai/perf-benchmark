from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from pathlib import Path
from perf_benchmark.config import (
    AutoTokenizerConfig,
    EffectiveConfig,
    InputTokenRangeSelectorPluginConfig,
    RemoteSyncConfig,
    SweepTrialPlannerPluginConfig,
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
from perf_benchmark.results.repetitions import aggregate_repetitions
from perf_benchmark.results.metric_points import load_trial_summary_from_metric_points
from perf_benchmark.application.dataset_lifecycle import (
    PreparedDatasetScope,
)
from perf_benchmark.application.provenance import RunProvenance, RunProvenanceInputs


_COMPLETED_STATUS = "completed"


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


async def run_benchmark(
    config: EffectiveConfig, *, resume_run_id: str | None = None
) -> ApplicationResult:
    freeze_plugin_registries()
    requested_dataset = config.dataset
    deferred_tokenizer = isinstance(config.dataset.tokenizer, AutoTokenizerConfig) and not config.target.model
    prepared_dataset = (
        config.dataset.model_copy(update={"tokenizer": None})
        if deferred_tokenizer
        else await run_blocking(resolve_dataset_tokenizer, config.dataset, config.target.model)
    )
    config = config.model_copy(update={"dataset": prepared_dataset})
    component_graph = build_component_graph(config)
    run_id = resume_run_id or uuid.uuid4().hex
    scope = await run_blocking(
        PreparedDatasetScope.acquire,
        config.dataset,
        config.workload,
        component_graph=component_graph,
    )
    prepared = scope.prepared
    primary_error: BaseException | None = None
    try:
        if deferred_tokenizer and _eligibility_requires_tokenizer(config) and not await run_blocking(
            _prepared_input_tokens_are_complete, prepared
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
            if deferred_tokenizer else config.dataset
        )
        config = config.model_copy(update={
            "target": config.target.model_copy(update={"model": model}),
            "dataset": resolved_dataset,
        })
        component_graph = build_component_graph(config.model_copy(update={"dataset": prepared_dataset}))
        diagnostics_probe = await _probe_server_diagnostics(component_graph)
        if config.results.remote_enabled:
            await asyncio.to_thread(
                _check_mysql_connection,
                config.results.configured_mysql_sink,
                component_graph.plugin("result-sink"),
            )
        return await _run_prepared_benchmark(
            config, run_id, prepared, component_graph, trial_run, diagnostics_probe,
            resume=resume_run_id is not None,
        )
    except BaseException as error:
        primary_error = error
        raise
    finally:
        await run_blocking(scope.release, primary_error)


def _eligibility_requires_tokenizer(config: EffectiveConfig) -> bool:
    return any(
        isinstance(selector, InputTokenRangeSelectorPluginConfig)
        for selector in config.selection.selectors
    ) or isinstance(config.trials, SweepTrialPlannerPluginConfig) and bool(config.trials.length_pairs)


def _prepared_input_tokens_are_complete(prepared) -> bool:
    with connect_dataset_store(prepared.store_uri, read_only=True) as connection:
        return bool(connection.execute(
            "SELECT NOT EXISTS(SELECT 1 FROM workload_units WHERE input_tokens IS NULL)"
        ).fetchone()[0])


async def _run_prepared_benchmark(
    config: EffectiveConfig,
    run_id: str,
    prepared,
    component_graph: ComponentGraph,
    trial_run,
    diagnostics_probe: dict[str, object] | None = None,
    *,
    resume: bool = False,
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
    provenance = RunProvenance.build(
        RunProvenanceInputs(
            config=config,
            prepared=prepared,
            component_graph=component_graph,
            scheduling_resolutions=scheduling_resolutions,
            selections=selections,
            trial_bindings=trial_bindings,
            diagnostics_probe=diagnostics_probe,
        )
    )
    await run_blocking(
        ingestion.begin_run,
        run_id,
        effective_config=config.redacted_dict(),
        manifest=provenance.persistence_facts(),
        resume=resume,
    )
    resumed_statuses = await run_blocking(ingestion.trial_statuses, run_id) if resume else {}
    planned_workloads, executed_trials, capacity_search, client = {}, {}, None, None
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
            server_diagnostics=tuple(
                item.factory for item in component_graph.plugins("server-diagnostics")
            ),
        )

        while (entry := await run_blocking(trial_run.next_entry)) is not None:
            planned_workloads[entry.plan.trial_id] = entry.plan.workload
            resumed_status = resumed_statuses.get(entry.plan.trial_id)
            if resumed_status == _COMPLETED_STATUS:
                trial_run.record(
                    entry,
                    await run_blocking(
                        _resume_observation, ingestion.database, entry.plan.trial_id
                    ),
                )
                continue
            if resumed_status is not None:
                raise ValueError(
                    "resume refuses to overwrite an existing incomplete Trial: "
                    f"trial={entry.plan.trial_id!r}, status={resumed_status!r}"
                )
            trial = await phase_executor.execute(entry.plan, entry.selection)
            executed_trials[trial.trial_id] = trial
            if trial.summary is not None:
                trial_run.record(
                    entry,
                    TrialObservation(
                        trial.summary.capacity.passed,
                        trial.summary.sweep_guard.passed,
                        trial_metric_values(trial.summary),
                        trial.summary.capacity_qualified
                        and trial.summary.sweep_qualified,
                    ),
                )
        capacity_search = trial_run.snapshot.capacity_search
        if isinstance(config.trials, SweepTrialPlannerPluginConfig):
            await run_blocking(
                aggregate_repetitions,
                ingestion.database,
                run_id,
                min_valid_repetitions=config.trials.min_valid_repetitions,
                expected_repetitions=config.trials.repetitions,
                seed=getattr(config.workload, "seed", 2024),
            )
        await run_blocking(
            complete_run_projection,
            ingestion.database,
            run_id,
            (MYSQL_POST_PROCESS_KIND,) if config.results.remote_enabled else (),
        )
        trials = await run_blocking(
            _load_persisted_trials, ingestion.database, planned_workloads, executed_trials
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


async def _probe_server_diagnostics(component_graph: ComponentGraph) -> dict[str, object]:
    probes = {}
    for binding in component_graph.plugins("server-diagnostics"):
        probes[binding.name] = await binding.factory.probe()
    return {"status": "disabled"} if not probes else {"plugins": probes}


def _resume_observation(database: ResultDatabase, trial_id: str) -> TrialObservation:
    with database.connect() as connection:
        summary = load_trial_summary_from_metric_points(connection, trial_id)
    return TrialObservation(
        summary.capacity.passed,
        summary.sweep_guard.passed,
        trial_metric_values(summary),
        summary.capacity_qualified and summary.sweep_qualified,
    )


def _load_persisted_trials(database, planned_workloads, executed_trials):
    with database.connect() as connection:
        return [
            executed_trials.get(trial_id)
            or TrialApplicationResult(
                trial_id, load_trial_summary_from_metric_points(connection, trial_id), workload
            )
            for trial_id, workload in planned_workloads.items()
        ]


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
