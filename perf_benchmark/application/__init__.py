from __future__ import annotations

import asyncio
import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from perf_benchmark.config import (
    EffectiveConfig,
    RemoteSyncConfig,
    SweepTrialPlannerPluginConfig,
)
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
from perf_benchmark.application.tokenization import (
    derive_tokenizer_requirement,
    resolve_dataset_tokenizer,
)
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
from perf_benchmark.application.preparation_execution import (
    PreparationArtifactKind,
    PreparationArtifactIdentity,
    PreparationExecutionStatus,
    PreparationExecutionStore,
    PreparationSuccessRef,
)




@dataclass(frozen=True, slots=True)
class ApplicationResult:
    run_id: str
    trials: tuple[TrialApplicationResult, ...]
    result_db: Path
    preparation_execution: PreparationSuccessRef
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
    executions = PreparationExecutionStore(
        config.dataset.work_dir / "preparation-executions.db"
    )
    running = await run_blocking(executions.begin)
    scope = None
    primary_error: BaseException | None = None
    pending_preparation_error: BaseException | None = None
    try:
        target_api_key = os.getenv("PERF_TARGET_API_KEY", "")
        mysql_runtime = (
            RemoteSyncConfig.from_environment(
                connect_timeout_s=config.results.configured_mysql_sink.connect_timeout_s
            )
            if config.results.remote_enabled
            else None
        )
        tokenizer_requirement = derive_tokenizer_requirement(
            config.dataset,
            config.workload,
            config.selection,
            config.trials,
        )
        prepared_dataset = await run_blocking(
            resolve_dataset_tokenizer,
            config.dataset,
            config.target.model,
            required=tokenizer_requirement.required,
        )
        config = config.model_copy(update={"dataset": prepared_dataset})
        component_graph = build_component_graph(config, target_api_key=target_api_key)
        run_id = uuid.uuid4().hex
        scope = await run_blocking(
            PreparedDatasetScope.acquire,
            config.dataset,
            config.workload,
            component_graph=component_graph,
        )
        prepared = scope.prepared
        trial_run = await run_blocking(
            prepare_trial_run,
            prepared,
            run_id=run_id,
            work_dir=config.results.database.parent / "selections",
            selection=config.selection,
            workload=config.workload,
            capacity_criteria=config.quality.capacity,
            capacity_logic=config.quality.capacity_logic,
            component_graph=component_graph,
        )
        model = await preflight_model(
            config.target.base_url,
            config.target.model,
            target_api_key,
            config.target.extra_headers,
            config.target.protocol.timeout_s,
        )
        config = config.model_copy(update={
            "target": config.target.model_copy(update={"model": model}),
        })
        component_graph = build_component_graph(
            config,
            target_api_key=target_api_key,
        )
        diagnostics_probe = await _probe_server_diagnostics(component_graph)
        preparation_success = await run_blocking(
            executions.succeed,
            running.execution_id,
            artifacts=_preparation_artifact_identities(prepared, trial_run),
        )
        return await _run_prepared_benchmark(
            config,
            run_id,
            prepared,
            component_graph,
            trial_run,
            diagnostics_probe,
            preparation_execution=preparation_success,
            target_api_key=target_api_key,
            mysql_runtime=mysql_runtime,
        )
    except BaseException as error:
        persisted = await run_blocking(executions.get, running.execution_id)
        if persisted.status is not PreparationExecutionStatus.RUNNING:
            primary_error = error
            raise
        terminal_error = await run_blocking(executions.fail, running.execution_id, error)
        primary_error = terminal_error
        pending_preparation_error = terminal_error
    finally:
        if scope is not None:
            await _release_prepared_scope(
                scope,
                executions,
                running.execution_id,
                primary_error,
            )
    if pending_preparation_error is not None:
        pending_preparation_error.__context__ = None
        raise pending_preparation_error from None
    raise AssertionError("benchmark orchestration reached an invalid state")


def _preparation_artifact_identities(prepared, trial_run) -> tuple[PreparationArtifactIdentity, ...]:
    artifacts = [
        PreparationArtifactIdentity(
            PreparationArtifactKind.PREPARED_DATASET,
            prepared.snapshot_id,
        )
    ]
    artifacts.extend(
        PreparationArtifactIdentity(PreparationArtifactKind.SELECTION, selection.selection_id)
        for selection in trial_run.snapshot.selections
    )
    return tuple(artifacts)


async def _release_prepared_scope(
    scope,
    executions: PreparationExecutionStore,
    execution_id: str,
    primary_error: BaseException | None,
) -> None:
    raised_cleanup_error: BaseException | None = None
    try:
        await run_blocking(scope.release, primary_error)
    except BaseException as cleanup_error:
        raised_cleanup_error = cleanup_error
    if raised_cleanup_error is not None:
        await _record_cleanup_failure(
            executions,
            execution_id,
            raised_cleanup_error,
            primary_error=(
                primary_error if primary_error is not None else raised_cleanup_error
            ),
        )
        if primary_error is not None:
            return
        raised_cleanup_error.__cause__ = None
        raised_cleanup_error.__context__ = None
        raise raised_cleanup_error from None
    if scope.cleanup_error is not None:
        await _record_cleanup_failure(
            executions,
            execution_id,
            scope.cleanup_error,
            primary_error=primary_error,
        )


async def _record_cleanup_failure(
    executions: PreparationExecutionStore,
    execution_id: str,
    cleanup_error: BaseException,
    *,
    primary_error: BaseException | None,
) -> None:
    try:
        await run_blocking(
            executions.record_cleanup_failure,
            execution_id,
            cleanup_error,
            primary_error=primary_error,
        )
    except BaseException:
        if primary_error is None:
            raise
        if add_note := getattr(primary_error, "add_note", None):
            add_note(
                "failed to persist preparation cleanup diagnostics; "
                f"diagnostics=preparation-execution:{execution_id}"
            )


async def _run_prepared_benchmark(
    config: EffectiveConfig,
    run_id: str,
    prepared,
    component_graph: ComponentGraph,
    trial_run,
    diagnostics_probe: dict[str, object] | None = None,
    *,
    preparation_execution: PreparationSuccessRef,
    target_api_key: str = "",
    mysql_runtime: RemoteSyncConfig | None = None,
) -> ApplicationResult:
    ingestion = PersistedFactIngestion(
        ResultDatabase(config.results.database),
        batch_size=config.results.batch_size,
        flush_interval_s=config.results.flush_interval_s,
        queue_size=config.results.queue_size,
    )
    post_process = PostProcessExecutions(ingestion.database)
    preparation = trial_run.snapshot
    plans = preparation.initial_plans
    scheduling_resolutions = {
        plan.trial_id: resolve_scheduling_resolution(plan.workload) for plan in plans
    }
    provenance = RunProvenance.build(
        RunProvenanceInputs(
            config,
            prepared,
            component_graph,
            preparation,
            scheduling_resolutions,
            diagnostics_probe,
        )
    )
    await run_blocking(
        ingestion.begin_run,
        run_id,
        effective_config=config.model_dump(mode="json"),
        manifest=provenance.persistence_facts(),
    )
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
            api_key=target_api_key,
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
        await run_blocking(
            ingestion.interrupt_run,
            run_id,
            _redacted_runtime_error(error, target_api_key, mysql_runtime),
        )
        raise
    finally:
        if client is not None:
            await client.close()
    result = ApplicationResult(
        run_id=run_id,
        trials=tuple(trials),
        result_db=config.results.database,
        preparation_execution=preparation_execution,
        capacity_search=capacity_search,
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
            mysql_runtime,
            component_graph.plugin("result-sink"),
        )
    return result


def _redacted_runtime_error(
    error: BaseException,
    target_api_key: str,
    mysql_runtime: RemoteSyncConfig | None,
) -> RuntimeError:
    message = str(error)
    values = [target_api_key]
    if mysql_runtime is not None:
        values.extend(
            (
                mysql_runtime.host,
                str(mysql_runtime.port),
                mysql_runtime.user,
                mysql_runtime.password,
                mysql_runtime.database,
            )
        )
    for value in filter(None, values):
        message = message.replace(value, "[redacted]")
    return RuntimeError(message)


async def _probe_server_diagnostics(component_graph: ComponentGraph) -> dict[str, object]:
    probes = {}
    for binding in component_graph.plugins("server-diagnostics"):
        probes[binding.name] = await binding.factory.probe()
    return {"status": "disabled"} if not probes else {"plugins": probes}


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
